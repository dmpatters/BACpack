"""A fault sequence's run flag and status, on the point's ObjectRuntime row.

The web process starts and stops a sequence (session-level helpers, one
commit by the caller); the device's runner reads the flag through the
change trigger and writes the status. Each Start bumps a token, and the
runner's own clear compares it, so a clear that raced a newer Start leaves
that Start running.

The status JSON holds the runner's view (`step`, `step_started_at`,
`stopped_reason`, `waiting`, `last_refused`, `cleanup_pending`). The pending
controller cleanups are a column of their own (`fault_cleanup`, each entry
with the remote point and connector it undoes) that only the runner writes,
so a Start, Stop or clear from the web process, which rewrites the status
whole, can't bring a landed one back.
"""
from __future__ import annotations

import json
from typing import Optional

from sqlalchemy import case, func, inspect, update
from sqlalchemy.orm.attributes import flag_modified

from . import config_save, fault_sequence, timeutil
from .models import BacnetObject, ObjectRuntime


def fresh_status(cleanup_pending: bool = False) -> dict:
    return {
        "step": None,
        "step_started_at": None,
        "stopped_reason": None,
        "waiting": None,
        "last_refused": None,
        "cleanup_pending": cleanup_pending,
    }


def start(obj: BacnetObject) -> None:
    runtime = obj.runtime
    # A running sequence's saved cleanups are armed, not owed.
    owed = bool(runtime.fault_cleanup) and not runtime.fault_sequence_run
    # The token is bumped in SQL, and the flag is marked changed even when it
    # reads True: a runner's clear between this read and the commit must not
    # leave the Start with an UPDATE that omits the flag.
    runtime.fault_sequence_run = True
    if inspect(runtime).persistent:
        flag_modified(runtime, "fault_sequence_run")
        runtime.fault_sequence_start_token = func.coalesce(ObjectRuntime.fault_sequence_start_token, 0) + 1
    else:
        runtime.fault_sequence_start_token = (runtime.fault_sequence_start_token or 0) + 1
    runtime.fault_sequence_status = fresh_status(owed)


def status_view(runtime: ObjectRuntime) -> dict:
    """The saved status as shown. The cleanup column is the one place a
    cleanup is recorded, and it holds the armed cleanups of a running
    sequence, which are saved as each write is accepted and owe nothing yet.
    `cleanup_pending` is true when the column is non-empty and either no
    sequence runs or the runner's status says it has cleanups owed."""
    status = runtime.fault_sequence_status or fresh_status()
    saved = bool(runtime.fault_cleanup)
    owed = saved and (not runtime.fault_sequence_run or bool(status.get("cleanup_pending")))
    return {**status, "cleanup_pending": owed}


SCHEDULE_WARNING = "a Schedule writes this point at priority 10 and a step overwrites it"


def _step_elapsed(status: dict, *, running: bool) -> Optional[float]:
    """Seconds the current step has run, from the host-time stamp the runner
    saved with it: the step's device-clock stamp moves with a clock change,
    this doesn't. None when no step plays."""
    started = status.get("step_started_host")
    if not running or status.get("step") is None or started is None:
        return None
    return round(max(0.0, timeutil.host_seconds() - started), 3)


def status_dict(obj: BacnetObject, row: dict, *, schedules_writing_at_10: bool, has_proxy: bool) -> Optional[dict]:
    """What the API shows of a sequence: the saved status plus what the run
    flag, the point's config and its proxy say. `row` is the object as
    object_config.row_from_object reads it. None when there is no sequence
    and nothing owed: cleanups outlive the sequence, and their state shows."""
    saved = obj.fault_sequence
    if saved is None and not obj.runtime.fault_cleanup:
        return None
    dormant = saved is not None and obj.object_type not in fault_sequence.SEQUENCE_TYPES
    status = status_view(obj.runtime)
    mapping = obj.connector_mapping if has_proxy else None
    return {
        # The flag stays set while a stopped device waits to resume from step 1.
        "running": bool(obj.runtime.fault_sequence_run) and not dormant,
        "dormant": dormant,
        "step": status.get("step"),
        "step_started_at": status.get("step_started_at"),
        "step_elapsed_s": _step_elapsed(status, running=bool(obj.runtime.fault_sequence_run) and not dormant),
        "stopped_reason": status.get("stopped_reason"),
        "waiting": status.get("waiting"),
        "last_refused": status.get("last_refused"),
        "cleanup_pending": status["cleanup_pending"],
        "misfits": (
            fault_sequence.misfits(obj.object_type, row, fault_sequence.normalize(saved), has_proxy=has_proxy)
            if saved is not None
            else []
        ),
        "warnings": [SCHEDULE_WARNING] if schedules_writing_at_10 and saved is not None and not dormant else [],
        "proxy": mapping is not None,
        "proxy_address": mapping.connector.remote_address if mapping is not None else None,
        "proxy_point": (
            f"{mapping.remote_object_type}:{mapping.remote_object_instance}"
            if mapping is not None and mapping.remote_object_type and mapping.remote_object_instance is not None
            else None
        ),
    }


def _json_set(**fields):
    """The saved status with these fields set, as one SQL expression."""
    pairs: list = []
    for key, value in fields.items():
        pairs += [f"$.{key}", func.json(json.dumps(value))]
    base = case(
        (func.json_type(ObjectRuntime.fault_sequence_status) == "object", ObjectRuntime.fault_sequence_status),
        else_=json.dumps(fresh_status()),
    )
    return func.json_set(base, *pairs)


def _set_status_fields(runtime: ObjectRuntime, **fields) -> None:
    """Change only these status fields. A saved row gets the SQL expression,
    so a refusal the runner wrote after this process read the row survives."""
    if inspect(runtime).persistent:
        runtime.fault_sequence_status = _json_set(**fields)
    else:
        runtime.fault_sequence_status = {**status_view(runtime), **fields}


def stop(obj: BacnetObject, reason: str = "stopped") -> None:
    runtime = obj.runtime
    runtime.fault_sequence_run = False
    _set_status_fields(runtime, stopped_reason=reason, cleanup_pending=bool(runtime.fault_cleanup))


def clear(obj: BacnetObject) -> None:
    """The sequence is gone (deleted, or a copy arrived stopped). What is owed
    and the last refusal stay: the runner writes a refusal once and won't
    rewrite it."""
    runtime = obj.runtime
    runtime.fault_sequence_run = False
    if not runtime.fault_cleanup:
        runtime.fault_sequence_status = None
        return
    _set_status_fields(
        runtime, step=None, step_started_at=None, stopped_reason=None, waiting=None, cleanup_pending=True
    )


def is_running(obj: BacnetObject) -> bool:
    return bool(obj.runtime.fault_sequence_run)


def _clear_if_token(session, object_id: int, token: int, reason: str) -> None:
    # One UPDATE so the compare and the clear can't be split by another
    # process's write between them.
    session.execute(
        update(ObjectRuntime)
        .where(ObjectRuntime.object_id == object_id, ObjectRuntime.fault_sequence_start_token == token)
        .values(
            fault_sequence_run=False,
            # No status yet: SQL NULL, or the JSON null an ORM assignment of None stores.
            fault_sequence_status=func.json_set(
                case((func.json_type(ObjectRuntime.fault_sequence_status) == "object", ObjectRuntime.fault_sequence_status), else_="{}"),
                "$.stopped_reason",
                reason,
            ),
        )
    )


async def clear_run_if_token(session_factory, object_id: int, token: int, reason: str) -> None:
    await config_save.save(
        session_factory,
        lambda session: _clear_if_token(session, object_id, token, reason),
        f"fault sequence stop for object id {object_id}",
    )


async def save_cleanup(session_factory, object_id: int, cleanup: list) -> None:
    """The runner's pending controller cleanups, replaced whole. A failure
    propagates: the runner trusts a cleanup only once this returned."""

    def change(session) -> None:
        runtime = session.get(ObjectRuntime, object_id)
        if runtime is not None:
            runtime.fault_cleanup = cleanup or None

    await config_save.save_or_raise(session_factory, change)


async def update_status_or_raise(session_factory, object_id: int, **fields) -> None:
    """Set some fields of the saved status in one UPDATE, leaving the rest as
    the web process or the runner last wrote it. A failure propagates, for a
    caller that must know the fields were saved."""

    def change(session) -> None:
        session.execute(
            update(ObjectRuntime)
            .where(ObjectRuntime.object_id == object_id)
            .values(fault_sequence_status=_json_set(**fields))
        )

    await config_save.save_or_raise(session_factory, change)


async def save_status(session_factory, object_id: int, status: dict) -> None:
    await config_save.save_columns(
        session_factory, ObjectRuntime, object_id, {"fault_sequence_status": status},
        f"fault sequence status for object id {object_id}",
    )
