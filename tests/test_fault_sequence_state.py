"""The run flag and status of a fault sequence on ObjectRuntime."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from bacpack import fault_sequence_state as state
from bacpack.models import BacnetObject, Device, DeviceRuntime, ObjectRuntime

SEQUENCE = {"steps": [{"state": "normal", "seconds": 5}]}


def _make(session_factory) -> int:
    with session_factory() as session:
        session.add(Device(id=1, name="A"))
        session.flush()
        obj = BacnetObject(
            device_id=1, object_type="analog-value", instance_number=1, name="AV-1", fault_sequence=SEQUENCE
        )
        session.add(obj)
        session.commit()
        return obj.id


def _seqs(session_factory) -> tuple:
    with session_factory() as session:
        runtime = session.get(DeviceRuntime, 1)
        return runtime.change_seq, runtime.config_seq


def _runtime(session_factory, object_id) -> dict:
    with session_factory() as session:
        row = session.get(ObjectRuntime, object_id)
        return {
            "run": row.fault_sequence_run,
            "token": row.fault_sequence_start_token,
            "status": row.fault_sequence_status,
        }


def _do(session_factory, object_id, action, *args):
    with session_factory() as session:
        action(session.get(BacnetObject, object_id), *args)
        session.commit()


def test_a_new_object_is_not_running(session_factory):
    object_id = _make(session_factory)
    assert _runtime(session_factory, object_id) == {"run": False, "token": 0, "status": None}


def test_starting_bumps_config_seq(session_factory):
    object_id = _make(session_factory)
    before = _seqs(session_factory)
    _do(session_factory, object_id, state.start)
    after = _seqs(session_factory)
    assert after == (before[0] + 1, before[1] + 1)
    assert _runtime(session_factory, object_id)["run"] is True


def test_starting_again_bumps_it_again_though_the_flag_is_unchanged(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    before = _seqs(session_factory)
    _do(session_factory, object_id, state.start)
    assert _seqs(session_factory) == (before[0] + 1, before[1] + 1)
    assert _runtime(session_factory, object_id)["token"] == 2


def test_stopping_bumps_config_seq(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    before = _seqs(session_factory)
    _do(session_factory, object_id, state.stop, "stopped")
    assert _seqs(session_factory) == (before[0] + 1, before[1] + 1)
    runtime = _runtime(session_factory, object_id)
    assert runtime["run"] is False
    assert runtime["status"]["stopped_reason"] == "stopped"


async def test_a_status_write_bumps_nothing(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    before = _seqs(session_factory)
    await state.save_status(session_factory, object_id, {**state.fresh_status(), "step": 2})
    assert _seqs(session_factory) == before
    assert _runtime(session_factory, object_id)["status"]["step"] == 2


async def test_a_token_compare_and_clear_that_loses_leaves_the_run_flag(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    _do(session_factory, object_id, state.start)

    await state.clear_run_if_token(session_factory, object_id, 1, "ended")

    runtime = _runtime(session_factory, object_id)
    assert runtime["run"] is True
    assert runtime["token"] == 2


async def test_a_token_compare_and_clear_that_wins_stops_it_with_the_reason(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    await state.save_status(session_factory, object_id, {**state.fresh_status(), "step": 3})

    await state.clear_run_if_token(session_factory, object_id, 1, "ended")

    runtime = _runtime(session_factory, object_id)
    assert runtime["run"] is False
    assert runtime["status"]["stopped_reason"] == "ended"
    assert runtime["status"]["step"] == 3


async def test_clearing_with_no_status_yet_still_records_the_reason(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    with session_factory() as session:
        session.get(ObjectRuntime, object_id).fault_sequence_status = None
        session.commit()

    await state.clear_run_if_token(session_factory, object_id, 1, "ended")

    assert _runtime(session_factory, object_id)["status"] == {"stopped_reason": "ended"}


def test_start_resets_status(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    _do(session_factory, object_id, state.stop, "ended")
    _do(session_factory, object_id, state.start)
    assert _runtime(session_factory, object_id)["status"] == {
        "step": None, "step_started_at": None, "stopped_reason": None, "waiting": None,
        "last_refused": None, "cleanup_pending": False,
    }


def test_start_stop_and_clear_keep_pending_cleanups(session_factory):
    object_id = _make(session_factory)
    cleanup = [{"kind": "reliability", "value": "no-fault-detected", "priority": None}]
    with session_factory() as session:
        session.get(ObjectRuntime, object_id).fault_cleanup = cleanup
        session.commit()
    for action, args in ((state.start, ()), (state.stop, ("stopped",)), (state.clear, ())):
        _do(session_factory, object_id, action, *args)
        with session_factory() as session:
            assert session.get(ObjectRuntime, object_id).fault_cleanup == cleanup
        assert _runtime(session_factory, object_id)["status"]["cleanup_pending"] is True


async def test_a_web_write_that_read_before_a_cleanup_landed_does_not_bring_it_back(session_factory):
    """The web process reads the object, the runner then removes the cleanup
    that landed, and the web commit follows: the cleanup stays gone."""
    object_id = _make(session_factory)
    cleanup = [{"kind": "reliability", "value": "no-fault-detected", "priority": None}]
    await state.save_cleanup(session_factory, object_id, cleanup)

    web = session_factory()
    obj = web.get(BacnetObject, object_id)
    assert obj.runtime.fault_sequence_status is None  # the read the web request made
    assert obj.runtime.fault_cleanup == cleanup

    await state.save_cleanup(session_factory, object_id, [])
    state.start(obj)
    web.commit()
    web.close()

    with session_factory() as session:
        assert not session.get(ObjectRuntime, object_id).fault_cleanup


def test_clearing_with_nothing_pending_leaves_no_status(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    _do(session_factory, object_id, state.clear)
    assert _runtime(session_factory, object_id) == {"run": False, "token": 1, "status": None}


def test_deleting_the_object_removes_its_run_state(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    with session_factory() as session:
        session.delete(session.get(BacnetObject, object_id))
        session.commit()
    with session_factory() as session:
        assert session.scalars(select(ObjectRuntime)).all() == []


def test_is_running_reads_the_flag(session_factory):
    object_id = _make(session_factory)
    with session_factory() as session:
        obj = session.get(BacnetObject, object_id)
        assert state.is_running(obj) is False
        state.start(obj)
        assert state.is_running(obj) is True


def test_a_started_flag_survives_a_second_session(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    with session_factory() as session:
        assert state.is_running(session.get(BacnetObject, object_id))


def test_the_status_view_derives_cleanup_pending_from_the_column(session_factory):
    object_id = _make(session_factory)
    cleanup = [{"kind": "reliability", "value": "no-fault-detected", "priority": None}]
    with session_factory() as session:
        runtime = session.get(ObjectRuntime, object_id)
        runtime.fault_sequence_status = {**state.fresh_status(False), "step": 2}
        runtime.fault_cleanup = cleanup
        session.commit()
    with session_factory() as session:
        runtime = session.get(ObjectRuntime, object_id)
        view = state.status_view(runtime)
        assert view["cleanup_pending"] is True and view["step"] == 2

        runtime.fault_sequence_status = state.fresh_status(True)
        runtime.fault_cleanup = None
        assert state.status_view(runtime)["cleanup_pending"] is False
        runtime.fault_sequence_status = None
        assert state.status_view(runtime) == state.fresh_status(False)


def test_a_running_sequences_saved_cleanups_are_armed_not_pending(session_factory):
    object_id = _make(session_factory)
    cleanup = [{"kind": "value", "value": None, "priority": 10}]
    with session_factory() as session:
        runtime = session.get(ObjectRuntime, object_id)
        runtime.fault_sequence_run = True
        runtime.fault_sequence_status = state.fresh_status(False)
        runtime.fault_cleanup = cleanup
        assert state.status_view(runtime)["cleanup_pending"] is False

        runtime.fault_sequence_status = {**state.fresh_status(True), "step": 1}  # the runner reports one owed
        assert state.status_view(runtime)["cleanup_pending"] is True

        runtime.fault_sequence_run = False
        runtime.fault_sequence_status = state.fresh_status(False)
        assert state.status_view(runtime)["cleanup_pending"] is True


def test_starting_a_running_sequence_again_does_not_call_its_armed_cleanups_pending(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    with session_factory() as session:
        session.get(ObjectRuntime, object_id).fault_cleanup = [{"kind": "value", "value": None, "priority": 10}]
        session.commit()
    _do(session_factory, object_id, state.start)
    assert _runtime(session_factory, object_id)["status"]["cleanup_pending"] is False


def test_a_start_that_races_the_runners_clear_still_leaves_the_flag_set(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    token = _runtime(session_factory, object_id)["token"]
    with session_factory() as web:
        obj = web.get(BacnetObject, object_id)
        assert obj.runtime.fault_sequence_run is True  # the web read, before the runner's clear
        with session_factory() as runner:
            state._clear_if_token(runner, object_id, token, "ended")
            runner.commit()
        state.start(obj)
        web.commit()
    after = _runtime(session_factory, object_id)
    assert after["run"] is True and after["token"] == token + 1


REFUSAL = {"at": "2026-01-01T00:00:00", "reason": "the controller said no"}


def _runner_refuses(session_factory, object_id) -> None:
    import asyncio

    asyncio.run(state.update_status_or_raise(session_factory, object_id, last_refused=REFUSAL))


def _owed_cleanup(session_factory, object_id) -> None:
    with session_factory() as session:
        session.get(ObjectRuntime, object_id).fault_cleanup = [{"kind": "value"}]
        session.commit()


def test_a_clear_keeps_a_refusal_the_runner_wrote_after_the_web_read(session_factory):
    object_id = _make(session_factory)
    _owed_cleanup(session_factory, object_id)
    with session_factory() as web:
        obj = web.get(BacnetObject, object_id)
        assert obj.runtime.fault_sequence_status is None
        _runner_refuses(session_factory, object_id)
        state.clear(obj)
        web.commit()
    status = _runtime(session_factory, object_id)["status"]
    assert status["last_refused"] == REFUSAL
    assert status["cleanup_pending"] is True


def test_a_stop_keeps_a_refusal_the_runner_wrote_after_the_web_read(session_factory):
    object_id = _make(session_factory)
    _do(session_factory, object_id, state.start)
    with session_factory() as web:
        obj = web.get(BacnetObject, object_id)
        assert obj.runtime.fault_sequence_status["last_refused"] is None
        _runner_refuses(session_factory, object_id)
        state.stop(obj, "stopped")
        web.commit()
    after = _runtime(session_factory, object_id)
    assert after["run"] is False
    assert after["status"]["last_refused"] == REFUSAL
    assert after["status"]["stopped_reason"] == "stopped"


def test_two_starts_from_stale_reads_reach_token_two(session_factory):
    object_id = _make(session_factory)
    with session_factory() as a, session_factory() as b:
        first = a.get(BacnetObject, object_id)
        second = b.get(BacnetObject, object_id)
        assert (first.runtime.fault_sequence_start_token, second.runtime.fault_sequence_start_token) == (0, 0)
        state.start(first)
        a.commit()
        state.start(second)
        b.commit()
    assert _runtime(session_factory, object_id)["token"] == 2
