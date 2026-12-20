"""Send to controller: a fault sequence's steps written to the real point
behind a proxy, and the cleanup that gives the controller back.

Writes go through the connector runner (its client, unreachable bookkeeping
and `last_forward` status). A refused write is recorded and the sequence
carries on. A write's cleanup is armed and saved before the write is sent, so
a crash, kill or cancel never leaves the controller held with nothing saved;
a write the controller definitely refused, or that never left (no binding,
held back after an unanswered one), drops it again; one sent that got no
answer keeps it (it may have landed). At Stop the armed cleanups become owed:
each is retried every few seconds until it lands or its mapping or connector
is deleted or the connector serves another device; while either is disabled
or switched away from proxy use it waits, saved and shown, sending nothing. A
cleanup records the remote point, connector, mapping and device it was armed
on, so it goes back to the point the sequence wrote even if the mapping has
been retyped, retargeted or moved since.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Literal, NamedTuple, Optional

from bacpypes3.errors import ExecutionError

from . import device_clock, timeutil
from .bacnet import FEED_PRIORITY
from .bacnet_client import Point, error_text
from .bacnet_connector_types import ProxyTarget
from .bacnet_proxy import NotSentError
from .objects.command_failure import opposite_state

logger = logging.getLogger("bacpack.fault_sequence")

CLEANUP_RETRY_SECONDS = 5.0
REFUSED_LOG_SECONDS = 60.0

_KINDS = ("reliability", "feedback", "value")


class Accepted(NamedTuple):
    """What the controller took from a step: the Reliability name it now holds
    ("no-fault-detected" after a clear) and the Feedback_Value mode, each None
    when no write was sent or it was refused."""

    reliability: Optional[str]
    feedback: Optional[Literal["follow", "mismatch"]]


@dataclass
class Cleanup:
    kind: str  # "reliability", "feedback" or "value"
    point: Point
    connector_id: int
    value: Any
    priority: Optional[int]
    # The proxy mapping and remote device it was armed through; None in an
    # entry that doesn't say.
    mapping_id: Optional[int] = None
    device: Optional[int] = None
    # The sequence still holds what this undoes: saved, but not yet owed.
    armed: bool = False
    last_try: float = float("-inf")

    def saved(self) -> dict:
        return {
            "kind": self.kind,
            "value": self.value,
            "priority": self.priority,
            "point": {"object_type": self.point.object_type, "instance": self.point.instance, "prop": self.point.prop},
            "connector": self.connector_id,
            "mapping": self.mapping_id,
            "device": self.device,
        }

    def same_place(self, other: "Cleanup") -> bool:
        return (self.kind, self.connector_id, self.point) == (other.kind, other.connector_id, other.point)


def _from_saved(item: Any) -> Optional[Cleanup]:
    """A saved entry as an owed cleanup; None for one that can't be read."""
    try:
        raw = item["point"]
        point = Point(str(raw["object_type"]), int(raw["instance"]), str(raw["prop"]))
        connector_id = int(item["connector"])
        kind = item["kind"]
    except (KeyError, TypeError, ValueError):
        return None
    if kind not in _KINDS:
        return None
    mapping_id, device = item.get("mapping"), item.get("device")
    return Cleanup(
        kind, point, connector_id, item.get("value"), item.get("priority"),
        mapping_id if isinstance(mapping_id, int) else None, device if isinstance(device, int) else None,
    )


@dataclass
class _Held:
    """What one point's sequence has said to its controller, and the point
    the cleanups look their proxy up by."""

    object_type: str
    instance: int
    ref: str
    last_refused: Optional[dict] = None
    last_logged: float = float("-inf")


def _plain_value(obj) -> Any:
    """A local Present_Value as a plain JSON value."""
    kind = str(obj.objectIdentifier[0])
    present = obj.presentValue
    if kind.startswith("analog-"):
        return float(present)
    if kind.startswith("binary-"):
        return str(present)
    return int(present)


class _Failed(NamedTuple):
    text: str
    # The write was sent and got no answer, so the controller may have taken it.
    may_have_landed: bool


def _remote_point(target: ProxyTarget, prop: str) -> Point:
    point = target.mapping.point
    return Point(point.object_type, point.instance, prop)


class RemoteFaultInjector:
    def __init__(
        self, connector_runner, device_id: int, *, clock: Callable[[], float], save: Callable[[int], Awaitable[bool]]
    ) -> None:
        self.connector_runner = connector_runner
        self.device_id = device_id
        self.clock = clock
        # Awaited with the object id each time its cleanup list changes; True
        # when the list is saved (a failure is logged by the saver).
        self._save = save
        self._held: Dict[int, _Held] = {}
        # Per point: what it will undo, armed or owed.
        self._items: Dict[int, List[Cleanup]] = {}

    def _holding(self, object_id: int, object_type: str, instance: int, ref: str) -> _Held:
        held = self._held.get(object_id)
        if held is None:
            held = self._held[object_id] = _Held(object_type, instance, ref)
        held.object_type, held.instance, held.ref = object_type, instance, ref
        return held

    async def _write(self, target: ProxyTarget, point: Point, value: Any, priority: Optional[int]) -> Optional[_Failed]:
        """How the write failed, or None when it went through."""
        try:
            await self.connector_runner.write_remote(target, point, value, priority)
        except ExecutionError as exc:
            text = error_text(exc)
            return _Failed(text, text == "communication: timeout" and not isinstance(exc, NotSentError))
        return None

    def _refused(self, held: _Held, step_number: Optional[int], what: str, error: str) -> None:
        held.last_refused = {
            "at": timeutil.iso_utc(device_clock.device_utc_now()),
            "step": step_number,
            "what": what,
            "error": error,
        }
        now = self.clock()
        if now - held.last_logged >= REFUSED_LOG_SECONDS:
            held.last_logged = now
            logger.warning(
                "device %d: the controller refused a fault sequence write on %s (%s): %s",
                self.device_id, held.ref, what, error,
            )

    def last_refused(self, object_id: int) -> Optional[dict]:
        held = self._held.get(object_id)
        return None if held is None else held.last_refused

    def begin_run(self, object_id: int) -> None:
        """A run starts: the last run's refusal isn't this one's."""
        held = self._held.get(object_id)
        if held is not None:
            held.last_refused = None

    def _armed(self, object_id: int, kind: str) -> bool:
        return any(item.armed and item.kind == kind for item in self._items.get(object_id, ()))

    def _arm(self, object_id: int, new: Cleanup) -> None:
        """A write is about to go: its cleanup replaces the owed one for the
        same place (whose original value it keeps), unless one is armed."""
        items = self._items.setdefault(object_id, [])
        same = [item for item in items if item.same_place(new)]
        if any(item.armed for item in same):
            return
        for item in same:
            items.remove(item)
            if new.kind == "value" and new.priority is None and item.priority is None:
                new.value = item.value  # what the controller held before any run
        new.armed = True
        items.append(new)

    def _put_back(self, object_id: int, items: List[Cleanup]) -> None:
        if items:
            self._items[object_id] = items
        else:
            self._items.pop(object_id, None)

    async def persist(self, object_id: int) -> bool:
        """Save a point's cleanups; False when that failed (already logged)."""
        try:
            return await self._save(object_id)
        except Exception:
            logger.exception(
                "device %d: could not save the fault sequence cleanups of object id %d", self.device_id, object_id
            )
            return False

    async def _send(
        self, held: _Held, object_id: int, step_number: int, what: str, target: ProxyTarget, cleanup: Cleanup,
        point: Point, value: Any, priority: Optional[int], *, clears: bool = False,
    ) -> bool:
        """Arm the cleanup, save it, then write; True when the controller took
        the write. A write that clears what the sequence set has no new
        cleanup: the old one goes once the controller took it."""
        before = list(self._items.get(object_id, ()))
        if not clears:
            self._arm(object_id, cleanup)
            if not await self.persist(object_id):
                self._put_back(object_id, before)
                self._refused(held, step_number, what, "the cleanup could not be saved, so nothing was sent")
                return False
        failed = await self._write(target, point, value, priority)
        if failed is None:
            if clears:
                self._put_back(
                    object_id, [item for item in self._items.get(object_id, ()) if not item.same_place(cleanup)]
                )
                await self.persist(object_id)
            return True
        if not clears and not failed.may_have_landed:
            self._put_back(object_id, before)
            await self.persist(object_id)
        self._refused(held, step_number, what, failed.text)
        return False

    async def apply(
        self, object_id: int, ref: str, effect, target: ProxyTarget, local_obj, step_number: int
    ) -> Accepted:
        """Write a step to the controller. `step_number` is the 1-based step
        shown to the person. Needs `target.commandable` known: the copy of a
        controller point that hasn't been read holds nothing real."""
        object_type, instance = local_obj.objectIdentifier
        held = self._holding(object_id, str(object_type), instance, ref)
        reliability: Optional[str] = None
        feedback: Optional[Literal["follow", "mismatch"]] = None
        connector_id, mapping_id, device = target.config.id, target.mapping.id, target.config.remote_instance

        if effect.reliability is not None:
            clearing = effect.reliability == "no-fault-detected"
            if not clearing or self._armed(object_id, "reliability"):
                point = _remote_point(target, "reliability")
                cleanup = Cleanup("reliability", point, connector_id, "no-fault-detected", None, mapping_id, device)
                if await self._send(
                    held, object_id, step_number, "reliability", target, cleanup, point, effect.reliability, None,
                    clears=clearing,
                ):
                    reliability = effect.reliability

        if effect.feedback is not None:
            mismatch = effect.feedback == "mismatch"
            if mismatch or self._armed(object_id, "feedback"):
                value = opposite_state(local_obj) if mismatch else _plain_value(local_obj)
                point = _remote_point(target, "feedback-value")
                cleanup = Cleanup("feedback", point, connector_id, _plain_value(local_obj), None, mapping_id, device)
                if await self._send(
                    held, object_id, step_number, "feedback-value", target, cleanup, point, value, None,
                    clears=not mismatch,
                ):
                    feedback = effect.feedback

        if effect.set_value:
            commandable = bool(target.commandable)
            cleanup = Cleanup(
                "value", target.mapping.point, connector_id, None if commandable else _plain_value(local_obj),
                FEED_PRIORITY if commandable else None, mapping_id, device,
            )
            await self._send(
                held, object_id, step_number, "present-value", target, cleanup, target.mapping.point,
                effect.value, FEED_PRIORITY if commandable else None,
            )
        return Accepted(reliability, feedback)

    def queue_cleanups(self, object_id: int, local_obj) -> None:
        """At Stop: what the sequence holds becomes owed. The feedback to put
        back is the copy's command as it is now (None: the copy is gone)."""
        for item in self._items.get(object_id, ()):
            if item.armed:
                item.armed = False
                item.last_try = float("-inf")
                if item.kind == "feedback" and local_obj is not None:
                    item.value = _plain_value(local_obj)

    def adopt(self, object_id: int, object_type: str, instance: int, ref: str, saved: list) -> None:
        """Cleanups saved by an earlier run of the device: all owed now."""
        if object_id in self._items:
            return
        items = [item for item in map(_from_saved, saved) if item is not None]
        if items:
            self._holding(object_id, object_type, instance, ref)
            self._items[object_id] = items

    def snapshot_of(self, object_id: int) -> list:
        return [item.saved() for item in self._items.get(object_id, ())]

    def known_ids(self) -> set:
        return set(self._items)

    def owes(self, object_id: int) -> bool:
        return any(not item.armed for item in self._items.get(object_id, ()))

    def owed_ids(self) -> List[int]:
        return [object_id for object_id in self._items if self.owes(object_id)]

    def holds(self, object_id: int, kind: str) -> bool:
        return any(item.kind == kind for item in self._items.get(object_id, ()))

    def pending(self, object_id: int) -> List[Cleanup]:
        return list(self._items.get(object_id, ()))

    def _target_of(self, held: _Held, item: Cleanup) -> Optional[ProxyTarget]:
        """The recorded connector with the mapping's current definition. None
        when the mapping is gone, or the connector is gone or serves another
        device now: there is nothing to write through."""
        runner = self.connector_runner
        if item.mapping_id is None:
            found = runner.proxy_target(held.object_type, held.instance)
            mapping = None if found is None else found.mapping
        else:
            mapping = runner.proxy_mapping(item.mapping_id)
        config = runner.config_of(item.connector_id)
        if mapping is None or config is None:
            return None
        if item.device is not None and config.remote_instance != item.device:
            return None
        return ProxyTarget(config, mapping, None)

    def _gone(self, item: Cleanup) -> bool:
        """Its mapping or connector row is deleted or the connector serves
        another device. One that exists but can't be used now (disabled,
        switched to read, no remote type) is waited for, with nothing sent."""
        runner = self.connector_runner
        if not runner.proxies_synced:
            return False
        if item.mapping_id is None:
            return True
        return not runner.still_routes(item.connector_id, item.mapping_id, item.device)

    async def attempt(self, object_id: int, now: Optional[float] = None, *, only_due: bool = False) -> None:
        """Try a point's owed cleanups once each; the ones that land go. One
        whose connector or mapping is gone is dropped, one that can't be used
        for now is kept."""
        held = self._held.get(object_id)
        if held is None or not self.owes(object_id):
            return
        items = self._items.get(object_id)
        if items is None:
            return
        now = self.clock() if now is None else now
        # The fault is cleared before a value is put back.
        for item in sorted((i for i in items if not i.armed), key=lambda i: _KINDS.index(i.kind)):
            target = self._target_of(held, item)
            if target is None:
                if self._gone(item) and item in items:
                    items.remove(item)
                continue
            if only_due and now - item.last_try < CLEANUP_RETRY_SECONDS:
                continue
            item.last_try = now
            failed = await self._write(target, item.point, item.value, item.priority)
            if failed is None and item in items:
                items.remove(item)
                # Its earlier failure is over: showing it would say the
                # controller is still held.
                if held.last_refused is not None and held.last_refused["what"] == f"cleanup {item.point.prop}":
                    held.last_refused = None
            elif failed is not None:
                self._refused(held, None, f"cleanup {item.point.prop}", failed.text)
        if not items:
            self._items.pop(object_id, None)
        await self.persist(object_id)
