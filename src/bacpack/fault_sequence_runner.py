"""Plays each point's fault sequence: one runner per device process.

A sequence is saved on the object (`fault_sequence`); whether it runs is the
run flag on its ObjectRuntime row. Each tick the runner reads those rows
(again only after a change), starts what was started, applies every step
boundary crossed since the last tick, and stops what ended or was stopped.
While a sequence runs it covers its point (fault_cover): the point's
simulator and feeds are paused, and the sequence writes where a feed would.

Step durations use a monotonic clock, so a Time Synchronization that moves
the device clock neither skips nor stalls a step; the times shown go
through device_clock.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Literal, NamedTuple, Optional

from bacpypes3.apdu import ErrorRejectAbortNack
from bacpypes3.primitivedata import ObjectIdentifier
from sqlalchemy import func, or_, select

from . import device_clock, fault_cover, fault_sequence, fault_sequence_state, held_tasks, log_names, timeutil
from .bacnet import (
    apply_feed_value,
    apply_sequence_value,
    feed_slot_content,
    restore_feed_slot,
)
from .bacnet_client import error_text
from .bacnet_connector_types import ProxyTarget, remote_key
from .bacnet_proxy import clear_mirror, set_reliability
from .fault_sequence_remote import RemoteFaultInjector
from .models import BacnetObject, ObjectRuntime
from .object_config import row_from_object
from .objects.command_failure import FeedbackTracksCommand, set_feedback_mode

logger = logging.getLogger("bacpack.fault_sequence")

RUNNER_TICK_SECONDS = 0.5

# How long a tick waits for the points that talk to a controller before it
# moves on; a slow controller then holds up only its own point.
TICK_JOIN_SECONDS = 0.25

# Whole cycles' worth of step boundaries applied after a stall, in order; a
# longer one jumps to where the sequence is now.
_CATCH_UP_CYCLES = 2


class _Loaded(NamedTuple):
    object_id: int
    object_type: str
    instance: int
    name: str
    row: dict
    run: bool
    token: int
    status: Optional[dict]
    cleanup: list


@dataclass
class _Tracked:
    """What the runner remembers about one point that has a sequence running."""

    object_id: int
    object_type: str
    instance: int
    name: str
    row: dict
    sequence: dict
    token: int
    started_at: float
    # What slot 10 (or Present_Value, on an input) held before the first
    # step wrote it, to put back at the end if no driver asked for anything.
    saved: Any
    start_value: Any
    status: dict
    applied: int = -1  # the latest absolute step number entered
    owed: Optional[int] = None  # a step entered while out of service, to apply once back in service
    written: Optional[dict] = None  # the status last saved
    was_out_of_service: bool = False
    current_step: Optional[int] = None
    step_started_at: Optional[str] = None
    step_started_host: Optional[float] = None
    # "controller": each step is written to the real point behind a proxy.
    mode: str = "local"
    # The proxy a controller-mode sequence last wrote through: its connector
    # and mapped point say whether the target moved, and the first cleanup
    # attempt after a move goes through it.
    remote_target: Optional[ProxyTarget] = None
    # A run that waits for its controller before its first step retakes
    # start_value then: the copy didn't hold the controller's value before.
    # A later wait keeps it, as the copy may hold what a step wrote.
    waited: bool = False
    controller_seen: bool = False
    extra: dict = field(default_factory=dict)


def _device_iso(offset_seconds: float = 0.0) -> str:
    return timeutil.iso_utc(device_clock.device_utc_now() - dt.timedelta(seconds=offset_seconds))


def _set_reliability(live, name: str) -> None:
    """Clearing a Reliability never adds the property to a point that has none."""
    set_reliability(live, name, add_property=False)


def _set_feedback(live, mode: Literal["follow", "mismatch"]) -> None:
    """An alarming output's Feedback_Value mode; other points have none."""
    if isinstance(live, FeedbackTracksCommand):
        set_feedback_mode(live, mode)


def _absolute_position(steps: list, elapsed: float, loop: bool) -> Optional[tuple]:
    """(absolute step number, seconds into it) `elapsed` seconds in, counting
    on through the loops; None when a sequence that doesn't loop has ended."""
    found = fault_sequence.position(steps, elapsed, loop=loop)
    if found is None or not loop:
        return found
    cycle = int(elapsed // sum(step["seconds"] for step in steps))
    return cycle * len(steps) + found[0], found[1]


class FaultSequenceRunner:
    def __init__(
        self,
        session_factory,
        app,
        device_id: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        connector_runner=None,
    ) -> None:
        self.session_factory = session_factory
        self.app = app
        self.device_id = device_id
        self.clock = clock
        self.connector_runner = connector_runner
        self._task: Optional[asyncio.Task] = None
        self._tracked: Dict[int, _Tracked] = {}
        # object id -> the last problem logged for it, so one that repeats every
        # tick is logged once.
        self._logged: Dict[int, str] = {}
        self._rows: List[_Loaded] = []
        self._stale = True
        self._injector = (
            RemoteFaultInjector(connector_runner, device_id, clock=clock, save=self._save_cleanups_of)
            if connector_runner
            else None
        )
        # The cleanups last saved (or loaded) per object id, and the objects
        # whose saved ones the injector has taken over.
        self._saved_cleanup: Dict[int, list] = {}
        self._adopted: set = set()
        # Each point's work for the tick in flight: a point has at most one,
        # so its steps stay in order and a slow controller blocks only it.
        self._point_tasks: Dict[int, asyncio.Future] = {}
        # Per point with no sequence playing: (cleanups owed, refusal) as last
        # written to its saved status.
        self._shown: Dict[int, tuple] = {}
        # A clean stop has begun: a step in flight finishes, no further one
        # is written.
        self._stopping = False

    def start(self) -> None:
        self._task = asyncio.ensure_future(self._loop())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._cancel_point_tasks()
        self._uncover_tracked()

    def _cancel_point_tasks(self) -> List[asyncio.Future]:
        tasks = list(self._point_tasks.values())
        for task in tasks:
            task.cancel()
        self._point_tasks.clear()
        return tasks

    def _uncover_tracked(self) -> None:
        # Only this runner's points: the registry is per process.
        for object_id in list(self._tracked):
            fault_cover.uncover(object_id)
        self._tracked.clear()

    async def shutdown(self, timeout: float) -> None:
        """A clean device stop: give every covered point back, then stop. The
        run flags stay as they are, so a restarted device plays its running
        sequences again from step 1."""
        if self._task is not None:
            self._task.cancel()
            self._task = None
        try:
            await asyncio.wait_for(self._give_all_back(), timeout)
        except asyncio.TimeoutError:
            logger.warning("device %d: gave up returning fault sequence points after %g s", self.device_id, timeout)
        finally:
            # Whatever is still in flight has its cleanup saved already.
            self._cancel_point_tasks()
            self._uncover_tracked()

    async def _give_all_back(self) -> None:
        """Each point is given back on its own, side by side: it waits only
        for its own write in flight (its cleanup is saved before it is sent),
        then queues, saves and tries its cleanups, so a controller that
        hangs can't cost another point's."""
        self._stopping = True
        injector = self._injector
        object_ids = list(self._tracked)
        if injector is not None:
            self._adopt(self._rows)
            object_ids += [i for i in injector.owed_ids() if i not in self._tracked]
        await asyncio.gather(*(self._give_back_point(object_id) for object_id in object_ids))
        await self._save_cleanups()

    async def _give_back_point(self, object_id: int) -> None:
        task = self._point_tasks.get(object_id)
        if task is not None and not task.done():
            await asyncio.wait([task])
        try:
            tracked = self._tracked.get(object_id)
            if tracked is not None:
                await self._teardown(tracked)
            elif self._injector is not None:
                await self._injector.attempt(object_id)
        except Exception:
            logger.exception("device %d: returning a fault sequence point failed", self.device_id)

    def mark_changed(self) -> None:
        self._stale = True

    def _current_rows(self) -> List[_Loaded]:
        if self._stale:
            # Cleared before loading, so a mark during the load isn't lost;
            # set again if the load fails, so the next tick retries.
            self._stale = False
            try:
                self._rows = self._load()
            except Exception:
                self._stale = True
                raise
        return self._rows

    def _load(self) -> List[_Loaded]:
        with self.session_factory() as session:
            # Only the rows that matter, as ORM objects: a device can hold
            # thousands of objects and a full load would stall the event loop.
            # A JSON column can hold JSON null rather than SQL NULL, so the
            # sequence test looks at its JSON type.
            objects = session.scalars(
                select(BacnetObject)
                .join(ObjectRuntime, ObjectRuntime.object_id == BacnetObject.id)
                .where(
                    BacnetObject.device_id == self.device_id,
                    or_(
                        func.coalesce(func.json_type(BacnetObject.fault_sequence), "null") != "null",
                        ObjectRuntime.fault_sequence_run,
                        func.json_array_length(ObjectRuntime.fault_cleanup) > 0,
                        # A point being played stays loaded after its sequence
                        # and flag are gone, so the runner sees it end.
                        BacnetObject.id.in_(list(self._tracked)),
                    ),
                )
                .order_by(BacnetObject.id)
            ).all()
            loaded = []
            for obj in objects:
                runtime = obj.runtime
                loaded.append(
                    _Loaded(
                        obj.id, obj.object_type, obj.instance_number, obj.name, row_from_object(obj),
                        bool(runtime.fault_sequence_run), runtime.fault_sequence_start_token or 0,
                        runtime.fault_sequence_status, list(runtime.fault_cleanup or []),
                    )
                )
        return loaded

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(RUNNER_TICK_SECONDS)
            try:
                await self.tick()
            except Exception:
                # One bad tick must not stop this device's sequences for good.
                logger.exception("fault sequence tick failed for device %d", self.device_id)

    async def tick(self) -> None:
        rows = self._current_rows()
        now = self.clock()
        self._adopt(rows)
        by_id = {loaded.object_id: loaded for loaded in rows}
        owed = self._injector.owed_ids() if self._injector is not None else []
        for object_id in [i for i in self._shown if i not in by_id and i not in owed]:
            del self._shown[object_id]
        work = []
        for object_id in [*by_id, *(i for i in owed if i not in by_id)]:
            if not self._busy(object_id):
                work.append((object_id, self._spawn(object_id, self._point_tick(object_id, by_id.get(object_id), now))))
        for object_id in [i for i in self._tracked if i not in by_id]:
            if not self._busy(object_id):
                work.append((object_id, self._spawn(object_id, self._remove_point(object_id))))
        # A local point's work always finishes inside its tick; one that
        # talks to a controller is given a moment, then left to finish alone.
        local = [task for object_id, task in work if not self._talks_to_controller(object_id)]
        remote = [task for object_id, task in work if self._talks_to_controller(object_id)]
        if local:
            await asyncio.gather(*local)
        if remote:
            await asyncio.wait(remote, timeout=TICK_JOIN_SECONDS)

    def _busy(self, object_id: int) -> bool:
        task = self._point_tasks.get(object_id)
        return task is not None and not task.done()

    def _spawn(self, object_id: int, coro) -> asyncio.Future:
        task = held_tasks.start(coro)
        self._point_tasks[object_id] = task

        def done(finished: asyncio.Future) -> None:
            if self._point_tasks.get(object_id) is finished:
                del self._point_tasks[object_id]

        task.add_done_callback(done)
        return task

    def _talks_to_controller(self, object_id: int) -> bool:
        injector = self._injector
        if injector is None:
            return False
        tracked = self._tracked.get(object_id)
        if tracked is not None and tracked.mode == "controller":
            return True
        if injector.owes(object_id):
            return True
        return any(
            loaded.object_id == object_id and (loaded.row.get("fault_sequence") or {}).get("target") == "controller"
            for loaded in self._rows
        )

    async def _remove_point(self, object_id: int) -> None:
        tracked = self._tracked.get(object_id)
        self._logged.pop(object_id, None)
        if tracked is None:
            return
        try:
            await self._stop_one(tracked, "removed", clear_flag=False)
        except Exception:
            logger.exception("device %d: stopping a removed fault sequence point failed", self.device_id)

    async def _point_tick(self, object_id: int, loaded: Optional[_Loaded], now: float) -> None:
        """One point's tick: what an earlier run left owing on a controller is
        undone first, even when its sequence is no longer running."""
        injector = self._injector
        try:
            if injector is not None:
                if injector.owes(object_id):
                    await injector.attempt(object_id, now, only_due=True)
                    await self._after_attempt(object_id, loaded)
                await self._show_idle_state(object_id)
            if loaded is not None:
                await self._run_one(loaded, now)
        except Exception:
            ref = f"id {object_id}" if loaded is None else log_names.object_ref(
                loaded.object_type, loaded.instance, loaded.name
            )
            logger.exception("device %d: fault sequence on %s failed", self.device_id, ref)

    async def _show_idle_state(self, object_id: int) -> None:
        """With no sequence playing, whether cleanups are owed and the last
        refusal go into the saved status, the only place the person sees them
        (after a kill, whatever the sequence can do on restart)."""
        injector = self._injector
        if injector is None:
            return
        if object_id in self._tracked:
            self._shown.pop(object_id, None)  # the playing sequence writes its own status
            return
        state = (injector.owes(object_id), injector.last_refused(object_id))
        if state == self._shown.get(object_id, (False, None)):
            return
        try:
            await fault_sequence_state.update_status_or_raise(
                self.session_factory, object_id, cleanup_pending=state[0], last_refused=state[1]
            )
        except Exception:
            # Not remembered as shown, so the next tick saves it again.
            logger.exception("device %d: could not save the fault sequence status of object id %d", self.device_id, object_id)
            return
        self._shown[object_id] = state

    def _adopt(self, rows: List[_Loaded]) -> None:
        """Cleanups an earlier run saved are taken over by the injector."""
        injector = self._injector
        if injector is None:
            return
        for loaded in rows:
            if loaded.cleanup and loaded.object_id not in self._adopted:
                self._adopted.add(loaded.object_id)
                self._saved_cleanup[loaded.object_id] = loaded.cleanup
                ref = log_names.object_ref(loaded.object_type, loaded.instance, loaded.name)
                injector.adopt(loaded.object_id, loaded.object_type, loaded.instance, ref, loaded.cleanup)

    async def _save_cleanups_of(self, object_id: int) -> bool:
        """Write a point's cleanups if they differ from what is saved; whether
        they are saved. The write is a held task the caller only waits on, so
        a caller cancelled meanwhile (a stop) doesn't drop it, and the list
        counts as saved only once the write is done: a failed one is logged
        and tried again next time."""
        if self._injector is None:
            return True
        saved = self._injector.snapshot_of(object_id)
        if saved == self._saved_cleanup.get(object_id, []):
            return True
        return await asyncio.shield(held_tasks.start(self._write_cleanups(object_id, saved)))

    async def _write_cleanups(self, object_id: int, saved: list) -> bool:
        """Whether the write went through. A failure is logged here, whether
        or not a caller still waits: a task nobody awaits would leave it
        unretrieved."""
        try:
            await fault_sequence_state.save_cleanup(self.session_factory, object_id, saved)
        except Exception:
            logger.exception(
                "device %d: could not save the fault sequence cleanups of object id %d", self.device_id, object_id
            )
            return False
        self._saved_cleanup[object_id] = saved
        return True

    async def _save_cleanups(self) -> None:
        injector = self._injector
        if injector is None:
            return
        for object_id in injector.known_ids() | set(self._saved_cleanup):
            await injector.persist(object_id)

    async def _after_attempt(self, object_id: int, loaded: Optional[_Loaded]) -> None:
        """A cleanup attempt ran. Once the Reliability cleanup has landed (or
        is gone) the copy stops showing the fault the controller held."""
        injector = self._injector
        if injector is None or injector.holds(object_id, "reliability"):
            return
        if fault_cover.held_reliability(object_id) is None:
            return
        fault_cover.hold_reliability(object_id, None)
        tracked = self._tracked.get(object_id)
        if tracked is not None and tracked.mode == "local":
            return  # the copy is the local sequence's to set
        source = tracked or loaded
        if source is None:
            return
        live = self._live(source.object_type, source.instance)
        if live is not None:
            _set_reliability(live, "no-fault-detected")
        if self.connector_runner is not None:
            self.connector_runner.poll_soon(source.object_type, source.instance)

    def _note_cleanup_pending(self, tracked: _Tracked) -> None:
        injector = self._injector
        tracked.status["cleanup_pending"] = injector is not None and injector.owes(tracked.object_id)

    def _live(self, object_type: str, instance: int):
        return self.app.get_object_id(ObjectIdentifier((object_type, instance)))

    def _log_once(self, object_id: int, message: str) -> None:
        if self._logged.get(object_id) != message:
            self._logged[object_id] = message
            logger.warning(message)

    async def _run_one(self, loaded: _Loaded, now: float) -> None:
        tracked = self._tracked.get(loaded.object_id)
        sequence = loaded.row.get("fault_sequence")
        ref = log_names.object_ref(loaded.object_type, loaded.instance, loaded.name)

        if not loaded.run:
            if tracked is not None:
                await self._stop_one(tracked, "stopped" if sequence else "removed", clear_flag=False)
            return
        if not sequence:
            # A run flag with no sequence behind it.
            if tracked is not None:
                await self._stop_one(tracked, "removed", clear_flag=True)
            else:
                await self._clear_run(loaded.object_id, loaded.token, "removed")
            return
        if loaded.object_type not in fault_sequence.SEQUENCE_TYPES:
            # Saved but dormant: it can't run, and typing the point back revives it.
            if tracked is not None:
                await self._stop_one(tracked, "dormant", clear_flag=True)
            else:
                await self._clear_run(loaded.object_id, loaded.token, "dormant")
            return

        live = self._live(loaded.object_type, loaded.instance)
        if live is None:
            self._log_once(
                loaded.object_id,
                f"device {self.device_id}: {ref} isn't in the running device -- a fault sequence can't play on it",
            )
            return
        try:
            fault_sequence.check_shape(sequence)
        except ValueError as exc:
            self._log_once(loaded.object_id, f"device {self.device_id}: the fault sequence on {ref} is malformed: {exc}")
            return
        self._logged.pop(loaded.object_id, None)
        normalized = fault_sequence.normalize(sequence)
        if (
            normalized["target"] == "controller"
            and self.connector_runner is not None
            and not self.connector_runner.proxies_synced
            and tracked is None
        ):
            return  # whether the point is a proxy isn't known until the connector runner has looked
        if tracked is not None and self._must_rebuild(tracked, loaded, normalized):
            # Another object, or another place to play: not what the cover and
            # the saved state belong to.
            await self._teardown(tracked)
            self._tracked.pop(loaded.object_id, None)
            tracked = None

        if tracked is None:
            tracked = self._begin(loaded, normalized, live, now)
            logger.info("device %d: fault sequence started on %s", self.device_id, ref)
        elif tracked.token != loaded.token:
            # Start pressed again: back to step 1, keeping what the point held
            # before the first Start (the sequence's own writes aren't it).
            await self._restart(tracked, live, now, normalized["start_offset_s"])
            tracked.token = loaded.token
            tracked.status = fault_sequence_state.fresh_status(self._owes(loaded.object_id))
            tracked.written = None
            if self._injector is not None:
                self._injector.begin_run(loaded.object_id)
            logger.info("device %d: fault sequence started on %s", self.device_id, ref)
        elif tracked.sequence != normalized:
            await self._restart(tracked, live, now, normalized["start_offset_s"])
        tracked.row = loaded.row
        tracked.name = loaded.name
        tracked.sequence = normalized
        if tracked.mode == "controller" and self._proxy_gone(tracked):
            await self._stop_one(tracked, "proxy-removed", clear_flag=True)
            return
        await self._advance(tracked, live, now)

    def _owes(self, object_id: int) -> bool:
        return self._injector is not None and self._injector.owes(object_id)

    def _must_rebuild(self, tracked: _Tracked, loaded: _Loaded, normalized: dict) -> bool:
        """The cover and saved state belong to one object, one place to play
        and, for a controller, one remote point."""
        if (tracked.object_type, tracked.instance) != (loaded.object_type, loaded.instance):
            return True
        if tracked.sequence["target"] != normalized["target"]:
            return True
        target = self._proxy_target(tracked)
        if tracked.mode == "local":
            # A proxy added after the sequence fell back to local.
            return normalized["target"] == "controller" and (target is not None or self._has_proxy_mapping(tracked))
        if target is None or tracked.remote_target is None:
            return False  # gone, or still waiting for its first one
        return remote_key(target.config, target.mapping) != self._remote_key(tracked)

    @staticmethod
    def _remote_key(tracked: _Tracked) -> Optional[tuple]:
        remote = tracked.remote_target
        return None if remote is None else remote_key(remote.config, remote.mapping)

    def _has_proxy_mapping(self, tracked: _Tracked) -> bool:
        runner = self.connector_runner
        return runner is not None and runner.has_proxy_mapping(tracked.object_type, tracked.instance)

    def _proxy_gone(self, tracked: _Tracked) -> bool:
        """The proxy this run commands has gone: disabled, deleted or changed
        to read. A run still waiting for one ends only with the mapping."""
        runner = self.connector_runner
        return (
            runner is not None
            and runner.proxies_synced
            and runner.proxy_target(tracked.object_type, tracked.instance) is None
            and (tracked.remote_target is not None or not self._has_proxy_mapping(tracked))
        )

    @staticmethod
    def _start_value(object_type: str, live) -> Any:
        """What a normal step goes back to on a point with no limits."""
        try:
            return float(live.presentValue) if object_type.startswith("analog-") else live.presentValue
        except (TypeError, ValueError):
            return None

    def _begin(self, loaded: _Loaded, normalized: dict, live, now: float) -> _Tracked:
        tracked = _Tracked(
            object_id=loaded.object_id,
            object_type=loaded.object_type,
            instance=loaded.instance,
            name=loaded.name,
            row=loaded.row,
            sequence=normalized,
            token=loaded.token,
            started_at=now,
            saved=feed_slot_content(live),
            start_value=self._start_value(loaded.object_type, live),
            status=fault_sequence_state.fresh_status(self._owes(loaded.object_id)),
        )
        target = self._proxy_target(tracked) if normalized["target"] == "controller" else None
        if normalized["target"] == "controller" and (target is not None or self._has_proxy_mapping(tracked)):
            # With no usable target yet it waits: a local copy played in its
            # place would look like the controller being exercised.
            tracked.mode = "controller"
            tracked.remote_target = target
        if self._injector is not None:
            self._injector.begin_run(loaded.object_id)
        fault_cover.cover(loaded.object_id, tracked.mode)
        self._tracked[loaded.object_id] = tracked
        return tracked

    def _proxy_target(self, tracked: _Tracked):
        if self.connector_runner is None:
            return None
        return self.connector_runner.proxy_target(tracked.object_type, tracked.instance)

    async def _restart(self, tracked: _Tracked, live, now: float, start_offset_s: float) -> None:
        if start_offset_s > 0:
            # The point waits out the offset as its driver would have it: it
            # must not keep the old step's fault or value.
            if tracked.mode == "controller":
                await self._undo_on_controller(tracked, live)
            await self._give_back(tracked, live, fault_cover.get(tracked.object_id))
        tracked.was_out_of_service = False
        tracked.started_at = now
        tracked.applied = -1
        tracked.owed = None
        tracked.current_step = None

    async def _advance(self, tracked: _Tracked, live, now: float) -> None:
        sequence = tracked.sequence
        steps = sequence["steps"]
        count = len(steps)
        if tracked.mode == "controller" and not self._controller_known(tracked):
            # Until a good read says whether the remote is commandable (and
            # puts its value on the copy) a step would write at the wrong
            # priority and restore the wrong value: the sequence starts when
            # it is known.
            tracked.started_at = now
            tracked.applied = -1
            tracked.status["waiting"] = "controller"
            tracked.waited = not tracked.controller_seen
            await self._write_status(tracked)
            return
        if tracked.waited:
            tracked.start_value = self._start_value(tracked.object_type, live)
            # The point the steps will go to: a mapping moved before the first
            # write must rebuild, or start_value stays the old point's.
            tracked.remote_target = self._proxy_target(tracked)
            tracked.waited = False
        tracked.controller_seen = True
        elapsed = now - tracked.started_at - sequence["start_offset_s"]
        ended = False
        into = 0.0
        if elapsed < 0:
            target = -1  # still waiting out the start offset
        else:
            current = _absolute_position(steps, elapsed, sequence["loop"])
            ended = current is None
            target = count - 1 if current is None else current[0]
            into = 0.0 if current is None else current[1]
        first = tracked.applied + 1
        if target - first + 1 > _CATCH_UP_CYCLES * count:
            first = target - _CATCH_UP_CYCLES * count + 1
        for number in range(first, target + 1):
            await self._enter(tracked, live, number)
            tracked.applied = number
        if target >= 0 and not ended:
            self._note_step(tracked, target % count, into)
        await self._settle_service(tracked, live)
        if ended:
            await self._stop_one(tracked, "ended", clear_flag=True)
            return
        await self._write_status(tracked)

    def _controller_known(self, tracked: _Tracked) -> bool:
        target = self._proxy_target(tracked)
        return target is not None and target.commandable is not None

    def _note_step(self, tracked: _Tracked, step_number: int, into: float) -> None:
        if tracked.current_step != step_number or tracked.step_started_at is None:
            tracked.current_step = step_number
            tracked.step_started_at = _device_iso(into)
            tracked.step_started_host = timeutil.host_seconds() - into
        tracked.status["step"] = step_number + 1
        tracked.status["step_started_at"] = tracked.step_started_at
        # Host time, which a device clock change doesn't move: the API shows
        # how long the step has run from it.
        tracked.status["step_started_host"] = tracked.step_started_host

    async def _enter(self, tracked: _Tracked, live, number: int) -> None:
        step_number = number % len(tracked.sequence["steps"])
        if live.outOfService:
            tracked.owed = step_number
            return
        tracked.owed = None
        await self._apply_step(tracked, live, step_number)
        # A turn on the loop, so each step's alarm evaluation runs before the
        # next step's write when several boundaries are caught up at once.
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    async def _settle_service(self, tracked: _Tracked, live) -> None:
        """Out of service the sequence writes nothing and its clock runs on;
        back in service the step then playing applies."""
        if live.outOfService:
            tracked.status["waiting"] = "out-of-service"
            tracked.was_out_of_service = True
            return
        tracked.status["waiting"] = None
        returned, tracked.was_out_of_service = tracked.was_out_of_service, False
        step_number = tracked.owed if tracked.owed is not None else (tracked.current_step if returned else None)
        tracked.owed = None
        if step_number is not None:
            await self._apply_step(tracked, live, step_number)

    async def _apply_step(self, tracked: _Tracked, live, step_number: int) -> None:
        if self._stopping:
            return  # every step, caught up or owed, goes through here
        step = tracked.sequence["steps"][step_number]
        effect = fault_sequence.plan_step(tracked.object_type, tracked.row, step, start_value=tracked.start_value)
        if tracked.mode == "controller":
            await self._apply_on_controller(tracked, live, effect, step_number)
            return
        # Reliability first: leaving a fault must clear it before the value
        # that follows is judged for an alarm.
        if effect.reliability is not None:
            _set_reliability(live, effect.reliability)
        if effect.feedback is not None:
            _set_feedback(live, effect.feedback)
        if effect.set_value:
            apply_sequence_value(live, effect.value)

    async def _apply_on_controller(self, tracked: _Tracked, live, effect, step_number: int) -> None:
        """Write the step to the real point; BACpack's copy shows what the
        controller took. A mapping that has just gone is for the next tick to
        stop the sequence over."""
        target = self._proxy_target(tracked)
        injector = self._injector
        if target is None or injector is None:
            return
        ref = log_names.object_ref(tracked.object_type, tracked.instance, tracked.name)
        tracked.remote_target = target
        accepted = await injector.apply(tracked.object_id, ref, effect, target, live, step_number + 1)
        if accepted.reliability is not None:
            _set_reliability(live, accepted.reliability)
            fault_cover.hold_reliability(
                tracked.object_id, None if accepted.reliability == "no-fault-detected" else accepted.reliability
            )
        if accepted.feedback is not None:
            _set_feedback(live, accepted.feedback)
        tracked.status["last_refused"] = injector.last_refused(tracked.object_id)

    async def _undo_on_controller(self, tracked: _Tracked, live, *, attempt: bool = True) -> None:
        """What the controller accepted becomes owed and is saved before the
        first attempt (a hanging controller must not lose it); then, unless
        the caller will try them all together, once. `live` is None when the
        point is no longer in the device."""
        injector = self._injector
        if injector is None:
            return
        injector.queue_cleanups(tracked.object_id, live)
        await injector.persist(tracked.object_id)
        if attempt:
            await injector.attempt(tracked.object_id)
        tracked.status["last_refused"] = injector.last_refused(tracked.object_id)
        await self._after_attempt(tracked.object_id, None)

    async def _write_status(self, tracked: _Tracked) -> None:
        self._note_cleanup_pending(tracked)
        if tracked.status == tracked.written:
            return
        tracked.written = dict(tracked.status)
        await fault_sequence_state.save_status(self.session_factory, tracked.object_id, dict(tracked.status))
        if tracked.object_id not in self._tracked:
            # A stopped point's idle display starts from what its stop saved,
            # so a refusal cleared later is saved away too.
            self._shown[tracked.object_id] = (tracked.status["cleanup_pending"], tracked.status.get("last_refused"))

    async def _teardown(self, tracked: _Tracked, *, attempt: bool = True) -> None:
        """Give the point back: clear what the sequence set, lift the cover,
        then hand it the value its driver last asked for (or what it held at
        the start)."""
        live: Any = self._live(tracked.object_type, tracked.instance)
        if tracked.mode == "controller":
            await self._undo_on_controller(tracked, live, attempt=attempt)
        cover = fault_cover.uncover(tracked.object_id)
        self._tracked.pop(tracked.object_id, None)
        if live is not None:
            if cover is not None and cover.owes_mirror_clear:
                clear_mirror(live)
            await self._give_back(tracked, live, cover)
        if cover is not None and self.connector_runner is not None:
            # A proxy's mirror, paused all along, catches up on its next poll.
            self.connector_runner.poll_soon(tracked.object_type, tracked.instance)

    async def _give_back(self, tracked: _Tracked, live, cover: Optional[fault_cover.Cover]) -> None:
        """Clear what the sequence set; an in-service point also gets the
        value its driver last asked for, or what it held at the start."""
        if tracked.mode == "controller" and tracked.remote_target is None:
            return  # it waited for a controller and wrote nothing
        injector = self._injector
        if not (tracked.mode == "controller" and injector is not None and injector.holds(tracked.object_id, "reliability")):
            # A controller still holding the fault keeps the copy showing it.
            _set_reliability(live, "no-fault-detected")
        _set_feedback(live, "follow")
        if live.outOfService or tracked.mode == "controller":
            return  # a proxy's value is the controller's, mirrored
        if cover is not None and cover.last_driver[0]:
            try:
                await apply_feed_value(live, cover.last_driver[1], forward=False)
                return
            # A driver's value the point refuses (the cover swallowed it
            # unchecked) mustn't stop the teardown or restart half done.
            # bacpypes3's ErrorRejectAbortNack is a BaseException.
            except (Exception, ErrorRejectAbortNack) as exc:
                ref = log_names.object_ref(tracked.object_type, tracked.instance, tracked.name)
                logger.warning(
                    "device %d: %s refused the value its driver last asked for (%s); "
                    "put back what it held before the sequence",
                    self.device_id, ref, error_text(exc),
                )
        restore_feed_slot(live, tracked.saved)

    async def _clear_run(self, object_id: int, token: int, reason: str) -> None:
        await fault_sequence_state.clear_run_if_token(self.session_factory, object_id, token, reason)
        # The cached rows still say "running" until the change watcher marks
        # the load stale, a second away: without this a tick in between would
        # begin the sequence again.
        self._stale = True

    async def _stop_one(self, tracked: _Tracked, reason: str, *, clear_flag: bool) -> None:
        await self._teardown(tracked)
        ref = log_names.object_ref(tracked.object_type, tracked.instance, tracked.name)
        logger.info("device %d: fault sequence stopped on %s (%s)", self.device_id, ref, reason)
        if clear_flag:
            await self._clear_run(tracked.object_id, tracked.token, reason)
        tracked.status.update(step=None, step_started_at=None, waiting=None, stopped_reason=reason)
        await self._write_status(tracked)
