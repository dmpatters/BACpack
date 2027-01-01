"""FaultSequenceRunner against a real in-process Application, with a fake
clock: the same testing shape as SimulationRunner."""
from __future__ import annotations

import asyncio
import logging

import pytest
from bacpypes3.basetypes import Reliability
from bacpypes3.primitivedata import ObjectIdentifier

from bacpack import bacpypes3_compat, fault_cover, fault_sequence_runner, fault_sequence_state, timeutil
from bacpack.fault_sequence_runner import FaultSequenceRunner
from bacpack.models import BacnetObject, Device, ObjectRuntime
from bacpack.object_builder import build_application

pytestmark = pytest.mark.asyncio


class _Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def _add(session_factory, **fields):
    with session_factory() as session:
        if session.get(Device, 1) is None:
            session.add(Device(id=1, name="D"))
            session.add(BacnetObject(device_id=1, object_type="notification-class", instance_number=1, name="NC-1"))
            session.commit()
        obj = BacnetObject(device_id=1, **fields)
        session.add(obj)
        session.commit()
        return obj.id


def _av(session_factory, sequence, **fields):
    defaults = dict(
        object_type="analog-value", instance_number=1, name="AV-1", relinquish_default="0",
        alarming_enabled=True, notification_class_instance=1, alarm_high_limit=100.0, alarm_low_limit=0.0,
    )
    return _add(session_factory, fault_sequence=sequence, **{**defaults, **fields})


async def _app(session_factory):
    with session_factory() as session:
        device = session.get(Device, 1)
        app = build_application(device, list(device.objects))
    await asyncio.sleep(0)  # each object links its notification class
    return app


def _live(app, object_type="analog-value", instance=1):
    return app.get_object_id(ObjectIdentifier((object_type, instance)))


def _runner(session_factory, app, clock):
    return FaultSequenceRunner(session_factory, app, 1, clock=clock)


def _do(session_factory, object_id, action, *args):
    with session_factory() as session:
        action(session.get(BacnetObject, object_id), *args)
        session.commit()


def _start(session_factory, runner, object_id):
    _do(session_factory, object_id, fault_sequence_state.start)
    runner.mark_changed()


def _runtime(session_factory, object_id) -> ObjectRuntime:
    with session_factory() as session:
        return session.get(ObjectRuntime, object_id)


def _slot_10(live):
    pv = live.priorityArray[9]
    return None if pv.null is not None else pv.real


async def _settle():
    for _ in range(4):
        await asyncio.sleep(0)


def _steps(*steps, **top):
    return {"steps": [{"state": s, "seconds": n, **extra} for s, n, *rest in steps for extra in [rest[0] if rest else {}]], **top}


_PLAY = _steps(("normal", 60), ("high-alarm", 30), ("normal", 30), loop=True)


async def test_a_looping_sequence_plays_normal_high_normal(session_factory):
    object_id = _av(session_factory, _PLAY)
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)

    seen = []
    for t, value, state in ((1000.0, 50.0, "normal"), (1060.0, 105.0, "highLimit"), (1090.0, 50.0, "normal"), (1130.0, 50.0, "normal")):
        clock.t = t
        await runner.tick()
        await _settle()
        seen.append((_slot_10(live), live.eventState.attr))
        assert (_slot_10(live), live.eventState.attr) == (value, state), t
    # The next cycle's alarm.
    clock.t = 1000.0 + 120 + 60
    await runner.tick()
    await _settle()
    assert (_slot_10(live), live.eventState.attr) == (105.0, "highLimit")


async def test_start_offset_delays_step_1(session_factory):
    object_id = _av(session_factory, _steps(("normal", 60), start_offset_s=10))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)

    await runner.tick()
    assert _slot_10(live) is None
    clock.t = 1009.0
    await runner.tick()
    assert _slot_10(live) is None
    clock.t = 1010.0
    await runner.tick()
    assert _slot_10(live) == 50.0


async def test_a_sequence_that_does_not_loop_ends_and_clears_its_run_flag(session_factory):
    object_id = _av(session_factory, _steps(("normal", 5), ("value", 3, {"value": 7.0})))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)

    await runner.tick()
    clock.t = 1005.0
    await runner.tick()
    assert _slot_10(live) == 7.0
    clock.t = 1008.0
    await runner.tick()

    runtime = _runtime(session_factory, object_id)
    assert runtime.fault_sequence_run is False
    assert runtime.fault_sequence_status["stopped_reason"] == "ended"
    assert fault_cover.get(object_id) is None
    assert _slot_10(live) is None  # slot 10 was empty at Start


async def test_an_ended_sequence_does_not_start_again_on_the_next_tick(session_factory, caplog):
    object_id = _av(session_factory, _steps(("normal", 5)))
    app = await _app(session_factory)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1006.0
    with caplog.at_level(logging.INFO, logger="bacpack.fault_sequence"):
        await runner.tick()
        # Nothing calls mark_changed here: in a device the watcher takes up
        # to a second to, and the runner ticks twice in that time.
        await runner.tick()
        await runner.tick()

    assert fault_cover.get(object_id) is None
    assert not [r for r in caplog.records if "started" in r.message]
    runtime = _runtime(session_factory, object_id)
    assert runtime.fault_sequence_status["stopped_reason"] == "ended"
    assert runtime.fault_sequence_run is False


async def test_load_reads_only_the_objects_with_a_sequence_a_run_flag_or_a_pending_cleanup(session_factory, monkeypatch):
    plain = _av(session_factory, None, instance_number=1, name="Plain")
    sequenced = _av(session_factory, _steps(("normal", 5)), instance_number=2, name="Sequenced")
    running = _av(session_factory, None, instance_number=3, name="Running")
    owing = _av(session_factory, None, instance_number=4, name="Owing")
    json_null = _av(session_factory, None, instance_number=5, name="JsonNull")
    with session_factory() as session:
        session.get(ObjectRuntime, running).fault_sequence_run = True
        session.get(ObjectRuntime, owing).fault_cleanup = [{"kind": "reliability", "value": "no-fault-detected", "priority": None}]
        session.get(BacnetObject, json_null).fault_sequence = None  # JSON null once saved through the ORM
        session.commit()
    built = []
    real = fault_sequence_runner.row_from_object
    monkeypatch.setattr(fault_sequence_runner, "row_from_object", lambda obj: built.append(obj.id) or real(obj))

    loaded = _runner(session_factory, None, _Clock())._load()

    assert [row.object_id for row in loaded] == [sequenced, running, owing]
    assert sorted(built) == [sequenced, running, owing]
    assert plain not in built and json_null not in built
    assert loaded[2].cleanup == [{"kind": "reliability", "value": "no-fault-detected", "priority": None}]


async def test_a_fault_step_sets_reliability_and_keeps_the_value(session_factory):
    object_id = _av(session_factory, _steps(("normal", 5), ("fault", 5, {"reliability": "communication-failure"})))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1005.0
    await runner.tick()
    await _settle()

    assert live.reliability == Reliability.communicationFailure
    assert _slot_10(live) == 50.0
    assert live.eventState.attr == "fault"


async def test_leaving_a_fault_step_clears_reliability_before_the_next_value(session_factory):
    object_id = _av(session_factory, _steps(("fault", 5, {"reliability": "no-sensor"}), ("high-alarm", 5)))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    await _settle()
    assert live.eventState.attr == "fault"

    clock.t = 1005.0
    await runner.tick()
    await _settle()

    assert live.reliability == Reliability.noFaultDetected
    assert live.eventState.attr == "highLimit"


async def test_fault_to_fault_changes_the_reliability(session_factory):
    object_id = _av(
        session_factory,
        _steps(("fault", 5, {"reliability": "no-sensor"}), ("fault", 5, {"reliability": "over-range"})),
    )
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    await _settle()
    clock.t = 1005.0
    await runner.tick()
    await _settle()

    assert live.reliability == Reliability.overRange
    assert live.eventState.attr == "fault"


async def test_fault_to_fault_leaves_to_fault_unacknowledged_again(session_factory):
    object_id = _av(
        session_factory,
        _steps(("fault", 5, {"reliability": "no-sensor"}), ("fault", 5, {"reliability": "over-range"})),
    )
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    await _settle()
    assert list(live.ackedTransitions) == [1, 0, 1]
    live.ackedTransitions = [True, True, True]  # an operator acknowledged the first fault
    clock.t = 1005.0
    await runner.tick()
    await _settle()

    assert live.reliability == Reliability.overRange
    assert list(live.ackedTransitions) == [1, 0, 1]


async def test_an_input_point_gets_present_value_written(session_factory):
    object_id = _add(
        session_factory,
        object_type="analog-input", instance_number=1, name="AI-1", units="percent",
        alarming_enabled=True, notification_class_instance=1, alarm_high_limit=100.0, alarm_low_limit=0.0,
        fault_sequence=_steps(("normal", 5), ("high-alarm", 5)),
    )
    app = await _app(session_factory)
    live = _live(app, "analog-input")
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert live.presentValue == 50.0
    clock.t = 1005.0
    await runner.tick()
    await _settle()
    assert live.presentValue == 105.0
    assert live.eventState.attr == "highLimit"


async def test_output_alarm_step_sets_feedback_mismatch_and_command_failure(session_factory):
    object_id = _add(
        session_factory,
        object_type="binary-output", instance_number=1, name="BO-1", relinquish_default="inactive",
        alarming_enabled=True, notification_class_instance=1,
        fault_sequence=_steps(("alarm", 5), ("normal", 5)),
    )
    app = await _app(session_factory)
    live = _live(app, "binary-output")
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    await _settle()
    assert live.eventState.attr == "offnormal"
    assert str(live.feedbackValue) != str(live.presentValue)
    clock.t = 1005.0
    await runner.tick()
    await _settle()
    assert live.eventState.attr == "normal"
    assert str(live.feedbackValue) == str(live.presentValue)


async def test_the_picked_value_follows_a_limit_changed_mid_sequence(session_factory):
    object_id = _av(session_factory, _steps(("normal", 5), ("high-alarm", 5)))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    _do(session_factory, object_id, lambda obj: setattr(obj, "alarm_high_limit", 200.0))
    runner.mark_changed()
    clock.t = 1005.0
    await runner.tick()
    assert _slot_10(live) == 210.0


async def test_back_in_service_mid_step_applies_the_step_that_is_playing(session_factory):
    object_id = _av(session_factory, _steps(("fault", 60, {"reliability": "communication-failure"})))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert str(live.reliability) == "communication-failure"

    live.outOfService = True
    clock.t = 1010.0
    await runner.tick()
    live.reliability = Reliability("no-fault-detected")  # what a client did while the point was out of service
    live.outOfService = False
    clock.t = 1020.0  # still inside the same step: no boundary crossed
    await runner.tick()

    assert str(live.reliability) == "communication-failure"


async def test_out_of_service_writes_nothing_and_resumes(session_factory):
    object_id = _av(session_factory, _steps(("normal", 5), ("high-alarm", 5), ("normal", 5)))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert _slot_10(live) == 50.0

    live.outOfService = True
    clock.t = 1005.0
    await runner.tick()
    assert _slot_10(live) == 50.0
    assert runner._tracked[object_id].status["waiting"] == "out-of-service"
    assert _runtime(session_factory, object_id).fault_sequence_status["waiting"] == "out-of-service"

    live.outOfService = False
    clock.t = 1006.0  # the clock kept running: still the alarm step
    await runner.tick()
    await _settle()
    assert _slot_10(live) == 105.0
    assert runner._tracked[object_id].status["waiting"] is None


async def test_status_is_written_once_per_step_change(session_factory, monkeypatch):
    object_id = _av(session_factory, _steps(("normal", 60), ("high-alarm", 60)))
    app = await _app(session_factory)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    saved = []
    real = fault_sequence_state.save_status

    async def counting(session_factory, object_id, status):
        saved.append(status["step"])
        await real(session_factory, object_id, status)

    monkeypatch.setattr(fault_sequence_runner.fault_sequence_state, "save_status", counting)
    _start(session_factory, runner, object_id)
    for t in (1000.0, 1001.0, 1002.0, 1003.0, 1004.0):
        clock.t = t
        await runner.tick()
    assert saved == [1]
    clock.t = 1060.0
    await runner.tick()
    assert saved == [1, 2]
    status = _runtime(session_factory, object_id).fault_sequence_status
    assert status["step"] == 2 and status["step_started_at"].endswith("+00:00")
    assert 0 <= timeutil.host_seconds() - status["step_started_host"] < 30


async def test_start_logs_one_line_and_stop_logs_one_line(session_factory, caplog):
    object_id = _av(session_factory, _steps(("normal", 60)))
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    caplog.set_level(logging.INFO, logger="bacpack.fault_sequence")
    _start(session_factory, runner, object_id)
    await runner.tick()
    await runner.tick()
    _do(session_factory, object_id, fault_sequence_state.stop, "stopped")
    runner.mark_changed()
    await runner.tick()

    lines = [r.getMessage() for r in caplog.records if r.name == "bacpack.fault_sequence"]
    assert len(lines) == 2
    assert 'started on analog-value:1 "AV-1"' in lines[0]
    assert 'stopped on analog-value:1 "AV-1" (stopped)' in lines[1]


async def test_a_second_start_restarts_at_step_1(session_factory):
    object_id = _av(session_factory, _steps(("normal", 5), ("high-alarm", 5), loop=True))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1005.0
    await runner.tick()
    assert _slot_10(live) == 105.0

    _start(session_factory, runner, object_id)
    clock.t = 1006.0
    await runner.tick()
    assert _slot_10(live) == 50.0
    assert _runtime(session_factory, object_id).fault_sequence_start_token == 2


async def test_a_second_start_with_an_offset_clears_the_old_fault_while_it_waits(session_factory):
    object_id = _av(session_factory, _steps(("fault", 60, {"reliability": "no-sensor"}), start_offset_s=10))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1010.0
    await runner.tick()
    assert str(live.reliability) == "no-sensor"

    _start(session_factory, runner, object_id)
    clock.t = 1020.0
    await runner.tick()
    assert str(live.reliability) == "no-fault-detected"
    clock.t = 1030.0
    await runner.tick()
    assert str(live.reliability) == "no-sensor"


async def test_stop_then_start_inside_one_tick_restarts(session_factory):
    object_id = _av(session_factory, _steps(("normal", 5), ("high-alarm", 5), loop=True))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1005.0
    await runner.tick()
    assert _slot_10(live) == 105.0

    _do(session_factory, object_id, fault_sequence_state.stop)
    _start(session_factory, runner, object_id)  # the flag reads True again, with a new token
    clock.t = 1006.0
    await runner.tick()
    assert _slot_10(live) == 50.0


async def test_a_stalled_clock_applies_every_crossed_short_step_in_order(session_factory):
    object_id = _av(session_factory, _steps(("normal", 1), ("high-alarm", 1), ("normal", 1), ("high-alarm", 1), loop=True))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    await _settle()

    states = []
    bacpypes3_compat.property_monitors(live, "eventState").append(lambda old, new: states.append(new.attr))
    clock.t = 1003.2  # a stall: steps 2, 3 and 4 were crossed since the last tick
    await runner.tick()
    await _settle()

    assert states == ["highLimit", "normal", "highLimit"]
    assert _slot_10(live) == 105.0


async def test_a_stall_longer_than_two_cycles_jumps_to_the_current_position(session_factory, monkeypatch):
    object_id = _av(session_factory, _steps(("normal", 1), ("high-alarm", 1), ("normal", 1), loop=True))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()

    entered = []
    real = runner._enter

    async def counting(tracked, live, number):
        entered.append(number)
        await real(tracked, live, number)

    monkeypatch.setattr(runner, "_enter", counting)
    clock.t = 1000.0 + 1_000_000.5  # step 1 of its cycle 333333
    await runner.tick()

    assert len(entered) <= 6
    assert entered[-1] % 3 == (1_000_000 % 3)
    assert _slot_10(live) == (105.0 if (1_000_000 % 3) == 1 else 50.0)


async def test_a_runner_exception_is_logged_and_does_not_stop_the_loop(session_factory, caplog, monkeypatch):
    object_id = _av(session_factory, _steps(("normal", 60)))
    app = await _app(session_factory)
    live = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    real = runner._apply_step
    calls = []

    async def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        await real(*args)

    monkeypatch.setattr(runner, "_apply_step", flaky)
    _start(session_factory, runner, object_id)

    await runner.tick()
    assert "boom" in caplog.text
    assert _slot_10(live) is None
    await runner.tick()
    assert _slot_10(live) == 50.0


async def test_a_run_flag_with_no_sequence_is_cleared(session_factory):
    object_id = _av(session_factory, None)
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)

    await runner.tick()

    runtime = _runtime(session_factory, object_id)
    assert runtime.fault_sequence_run is False
    assert runtime.fault_sequence_status["stopped_reason"] == "removed"


async def test_a_sequence_on_a_point_not_in_the_running_device_does_nothing_and_logs_once(session_factory, caplog):
    object_id = _av(session_factory, _steps(("normal", 60)))
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _add(session_factory, object_type="analog-value", instance_number=2, name="AV-2", relinquish_default="0",
         fault_sequence=_steps(("normal", 60)))  # saved after the app was built
    _start(session_factory, runner, object_id + 1)
    caplog.set_level(logging.WARNING, logger="bacpack.fault_sequence")

    await runner.tick()
    await runner.tick()

    assert caplog.text.count("isn't in the running device") == 1


async def test_a_malformed_saved_sequence_is_logged_not_played(session_factory, caplog):
    object_id = _av(session_factory, _steps(("normal", 5)))
    # Hand-edited in SQLite before the device builds: it still builds and starts.
    _do(session_factory, object_id, lambda obj: setattr(obj, "fault_sequence", {"steps": [{"state": "normal", "seconds": 0}]}))
    app = await _app(session_factory)
    live = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    caplog.set_level(logging.WARNING, logger="bacpack.fault_sequence")

    await runner.tick()
    await runner.tick()

    assert caplog.text.count("malformed") == 1
    assert _slot_10(live) is None


# --- Stopping, restoring, live edits ----------------------------------------------

_SQUARE = {"kind": "square", "low": 10, "high": 20, "period_s": 100, "interval_s": 1}


def _stop(session_factory, runner, object_id, reason="stopped"):
    _do(session_factory, object_id, fault_sequence_state.stop, reason)
    runner.mark_changed()


async def test_stop_restores_the_last_value_a_paused_simulator_asked_for(session_factory):
    from bacpack.simulation_runner import SimulationRunner

    object_id = _av(session_factory, _steps(("normal", 600)), simulation=_SQUARE)
    app = await _app(session_factory)
    live = _live(app)
    sim_clock = _Clock(1000.0)
    simulator = SimulationRunner(session_factory, app, 1, clock=sim_clock)
    await simulator.tick()  # high: 20
    assert _slot_10(live) == 20.0
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert _slot_10(live) == 50.0

    sim_clock.t = 1060.0  # the simulator now asks for low: 10, and is paused
    await simulator.tick()
    assert _slot_10(live) == 50.0
    _stop(session_factory, runner, object_id)
    await runner.tick()

    assert _slot_10(live) == 10.0
    assert fault_cover.get(object_id) is None
    await simulator.tick()  # the simulator carries on from there
    assert _slot_10(live) == 10.0


async def test_stop_restores_what_slot_10_held_at_start_when_no_driver_asked(session_factory):
    from bacpack.bacnet import write_feed_value

    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    live = _live(app)
    await write_feed_value(live, 33.0)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert _slot_10(live) == 50.0

    _stop(session_factory, runner, object_id)
    await runner.tick()

    assert _slot_10(live) == 33.0


async def test_stop_relinquishes_an_empty_slot(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    live = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    _stop(session_factory, runner, object_id)
    await runner.tick()
    assert _slot_10(live) is None
    assert live.presentValue == 0.0


async def test_stop_applies_a_recorded_relinquish(session_factory):
    from bacpack.bacnet import write_feed_value

    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    live = _live(app)
    await write_feed_value(live, 33.0)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    await write_feed_value(live, None)  # the driver let go while covered

    _stop(session_factory, runner, object_id)
    await runner.tick()

    assert _slot_10(live) is None


async def test_stop_on_an_input_restores_the_start_value(session_factory):
    object_id = _add(
        session_factory,
        object_type="analog-input", instance_number=1, name="AI-1", units="percent", start_value="8",
        fault_sequence=_steps(("value", 600, {"value": 70.0})),
    )
    app = await _app(session_factory)
    live = _live(app, "analog-input")
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert live.presentValue == 70.0

    _stop(session_factory, runner, object_id)
    await runner.tick()

    assert live.presentValue == 8.0


async def test_stop_clears_reliability_and_output_feedback_even_when_out_of_service(session_factory):
    object_id = _add(
        session_factory,
        object_type="binary-output", instance_number=2, name="BO-2", relinquish_default="inactive",
        alarming_enabled=True, notification_class_instance=1,
        fault_sequence=_steps(("alarm", 600)),
    )
    av_id = _av(session_factory, _steps(("fault", 600, {"reliability": "no-sensor"})))
    app = await _app(session_factory)
    bo, av = _live(app, "binary-output", 2), _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    _start(session_factory, runner, av_id)
    await runner.tick()
    await _settle()
    assert str(bo.feedbackValue) != str(bo.presentValue) and av.reliability == Reliability.noSensor

    bo.outOfService = True
    av.outOfService = True
    _stop(session_factory, runner, object_id)
    _stop(session_factory, runner, av_id)
    await runner.tick()
    await _settle()

    assert str(bo.feedbackValue) == str(bo.presentValue)
    assert av.reliability == Reliability.noFaultDetected


async def test_stop_writes_no_value_when_out_of_service(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    live = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    live.outOfService = True

    _stop(session_factory, runner, object_id)
    await runner.tick()

    assert _slot_10(live) == 50.0  # nothing written to the value while out of service


async def test_editing_the_steps_restarts_at_step_1(session_factory, caplog):
    object_id = _av(session_factory, _steps(("normal", 5), ("high-alarm", 600)))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1005.0
    await runner.tick()
    assert _slot_10(live) == 105.0

    caplog.set_level(logging.INFO, logger="bacpack.fault_sequence")
    caplog.clear()
    new = _steps(("value", 600, {"value": 12.0}))
    _do(session_factory, object_id, lambda obj: setattr(obj, "fault_sequence", new))
    runner.mark_changed()
    clock.t = 1006.0
    await runner.tick()

    assert _slot_10(live) == 12.0
    assert not [r for r in caplog.records if r.name == "bacpack.fault_sequence"]


async def test_editing_another_field_keeps_the_position(session_factory):
    object_id = _av(session_factory, _steps(("normal", 5), ("high-alarm", 600)))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1005.0
    await runner.tick()
    tracked = runner._tracked[object_id]
    assert tracked.current_step == 1

    _do(session_factory, object_id, lambda obj: setattr(obj, "description", "edited"))
    runner.mark_changed()
    clock.t = 1006.0
    await runner.tick()

    assert runner._tracked[object_id] is tracked and tracked.current_step == 1
    assert _slot_10(live) == 105.0


async def test_a_live_swap_in_a_fault_step_keeps_reliability(session_factory):
    from bacpack import live_swap, object_config
    from bacpack.object_builder import build_bacnet_object

    object_id = _av(session_factory, _steps(("fault", 600, {"reliability": "no-sensor"})))
    app = await _app(session_factory)
    old = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert old.reliability == Reliability.noSensor

    with session_factory() as session:
        row = BacnetObject(**{**object_config.row_from_object(session.get(BacnetObject, object_id)), "description": "x"})
    new = build_bacnet_object(row)
    taken = live_swap.retire(app, old)
    live_swap.carry_runtime(old, new, frozenset({"description"}))
    live_swap.attach(app, new, taken)
    await _settle()
    runner.mark_changed()
    await runner.tick()
    await _settle()

    assert _live(app) is new
    assert new.reliability == Reliability.noSensor
    assert fault_cover.is_covered(new)


async def test_retyping_to_a_non_sequence_type_goes_dormant_and_lifts_the_cover(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert fault_cover.get(object_id) is not None

    _do(session_factory, object_id, lambda obj: setattr(obj, "object_type", "calendar"))
    runner.mark_changed()
    await runner.tick()

    assert fault_cover.get(object_id) is None
    runtime = _runtime(session_factory, object_id)
    assert runtime.fault_sequence_run is False
    assert runtime.fault_sequence_status["stopped_reason"] == "dormant"
    with session_factory() as session:
        assert session.get(BacnetObject, object_id).fault_sequence is not None  # saved, not dropped


async def test_retyping_back_to_a_value_type_revives_a_dormant_sequence_when_started_again(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    live = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    _do(session_factory, object_id, lambda obj: setattr(obj, "object_type", "calendar"))
    runner.mark_changed()
    await runner.tick()
    _do(session_factory, object_id, lambda obj: setattr(obj, "object_type", "analog-value"))
    _start(session_factory, runner, object_id)

    await runner.tick()

    assert _slot_10(live) == 50.0
    assert fault_cover.get(object_id) is not None


async def test_deleting_the_object_lifts_the_cover(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert fault_cover.get(object_id) is not None

    with session_factory() as session:
        session.delete(session.get(BacnetObject, object_id))
        session.commit()
    runner.mark_changed()
    await runner.tick()

    assert fault_cover.get(object_id) is None
    assert object_id not in runner._tracked


async def test_clearing_the_sequence_stops_it_with_reason_removed(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    live = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()

    def clear_it(obj):
        obj.fault_sequence = None
        fault_sequence_state.clear(obj)

    _do(session_factory, object_id, clear_it)
    runner.mark_changed()
    await runner.tick()

    assert fault_cover.get(object_id) is None
    assert _slot_10(live) is None
    assert _runtime(session_factory, object_id).fault_sequence_status["stopped_reason"] == "removed"


async def test_runner_stop_clears_every_cover(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    runner.stop()
    assert fault_cover.get(object_id) is None


async def test_stop_and_shutdown_lift_only_this_runners_covers(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    other_runners_point = 987654
    fault_cover.cover(other_runners_point)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()

    runner.stop()
    assert fault_cover.get(object_id) is None
    assert fault_cover.get(other_runners_point) is not None

    # Shutdown with a point still covered gives that one back, not the other's.
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    await runner.shutdown(1.0)
    assert fault_cover.get(object_id) is None
    assert fault_cover.get(other_runners_point) is not None


async def test_shutdown_gives_the_points_back_and_leaves_the_run_flag(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    live = _live(app)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()

    await runner.shutdown(1.0)

    assert fault_cover.get(object_id) is None
    assert _slot_10(live) is None
    assert _runtime(session_factory, object_id).fault_sequence_run is True


async def _run_then_restart_with_offset(session_factory, driver_value=None, out_of_service=False):
    object_id = _av(session_factory, _steps(("normal", 60), start_offset_s=10))
    app = await _app(session_factory)
    live = _live(app)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    clock.t = 1010.0
    await runner.tick()
    assert _slot_10(live) == 50.0
    if driver_value is not None:
        from bacpack.bacnet import write_feed_value

        await write_feed_value(live, driver_value)  # swallowed: the point is covered
    if out_of_service:
        live.outOfService = True
        await runner.tick()
    _start(session_factory, runner, object_id)
    clock.t = 1020.0
    await runner.tick()
    return runner, live, clock, object_id


async def test_a_second_start_with_an_offset_gives_the_held_value_back_while_it_waits(session_factory):
    _, live, _, _ = await _run_then_restart_with_offset(session_factory)
    assert _slot_10(live) is None


async def test_a_second_start_with_an_offset_gives_the_drivers_value_back_while_it_waits(session_factory):
    _, live, _, _ = await _run_then_restart_with_offset(session_factory, driver_value=14.0)
    assert _slot_10(live) == 14.0


async def test_a_second_start_with_an_offset_forgets_the_out_of_service_return(session_factory):
    runner, live, clock, object_id = await _run_then_restart_with_offset(session_factory, out_of_service=True)
    tracked = runner._tracked[object_id]
    assert tracked.current_step is None and tracked.owed is None
    live.outOfService = False
    clock.t = 1021.0
    await runner.tick()
    assert not tracked.was_out_of_service
    assert _runtime(session_factory, object_id).fault_sequence_status["waiting"] is None


async def test_load_also_returns_a_point_the_runner_is_tracking(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    with session_factory() as session:
        session.get(BacnetObject, object_id).fault_sequence = None
        session.get(ObjectRuntime, object_id).fault_sequence_run = False
        session.commit()

    assert [row.object_id for row in runner._load()] == [object_id]
    runner.mark_changed()
    await runner.tick()
    assert fault_cover.get(object_id) is None
    assert object_id not in runner._tracked


async def test_runner_stop_forgets_the_points_it_tracked(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    runner = _runner(session_factory, app, _Clock(1000.0))
    _start(session_factory, runner, object_id)
    await runner.tick()
    runner.stop()
    assert runner._tracked == {}


class _PollSoonRecorder:
    def __init__(self):
        self.asked = []

    def poll_soon(self, object_type, instance):
        self.asked.append((object_type, instance))


async def test_a_local_stop_asks_the_connector_for_a_poll_after_the_cover_is_lifted(session_factory):
    object_id = _av(session_factory, _steps(("normal", 600)))
    app = await _app(session_factory)
    connector = _PollSoonRecorder()
    runner = FaultSequenceRunner(session_factory, app, 1, clock=_Clock(1000.0), connector_runner=connector)
    _start(session_factory, runner, object_id)
    await runner.tick()
    assert connector.asked == []

    _stop(session_factory, runner, object_id)
    await runner.tick()

    assert connector.asked == [("analog-value", 1)]
    assert fault_cover.get(object_id) is None


_MSV = dict(
    object_type="multi-state-value", instance_number=1, name="MSV-1", state_text=["Off", "Low", "High"],
    relinquish_default="1",
)
_ALARM_STATE = ("value", 600, {"value": 3})


async def _msv_under_a_sequence(session_factory, sequence):
    from bacpack.bacnet import write_feed_value

    object_id = _add(session_factory, **_MSV, fault_sequence=sequence)
    app = await _app(session_factory)
    live = _live(app, "multi-state-value")
    await write_feed_value(live, 2)
    clock = _Clock(1000.0)
    runner = _runner(session_factory, app, clock)
    _start(session_factory, runner, object_id)
    await runner.tick()
    await write_feed_value(live, 0)  # no such state: the cover takes it unchecked
    return object_id, live, clock, runner


def _state_of_slot_10(live):
    pv = live.priorityArray[9]
    return None if pv.null is not None else int(pv.unsigned)


async def test_stop_completes_when_the_point_refuses_the_drivers_value(session_factory, caplog):
    object_id, live, _clock, runner = await _msv_under_a_sequence(session_factory, _steps(_ALARM_STATE))
    with caplog.at_level(logging.WARNING, logger="bacpack.fault_sequence"):
        _stop(session_factory, runner, object_id)
        await runner.tick()
        await runner.tick()

    assert _state_of_slot_10(live) == 2  # what it held before Start
    assert fault_cover.get(object_id) is None
    assert len([r for r in caplog.records if "refused" in r.getMessage()]) == 1
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_a_sequence_that_ends_completes_when_the_drivers_value_is_refused(session_factory, caplog):
    object_id, live, clock, runner = await _msv_under_a_sequence(session_factory, _steps(("value", 5, {"value": 3})))
    with caplog.at_level(logging.INFO, logger="bacpack.fault_sequence"):
        clock.t = 1006.0
        await runner.tick()
        await runner.tick()

    assert _state_of_slot_10(live) == 2
    assert _runtime(session_factory, object_id).fault_sequence_run is False
    assert not [r for r in caplog.records if "started" in r.getMessage()]


async def test_a_restart_with_a_start_offset_plays_after_a_refused_value(session_factory, caplog):
    object_id, live, clock, runner = await _msv_under_a_sequence(session_factory, _steps(_ALARM_STATE))
    _do(session_factory, object_id, lambda obj: setattr(
        obj, "fault_sequence", _steps(("value", 600, {"value": 1}), start_offset_s=5)))
    runner.mark_changed()
    with caplog.at_level(logging.ERROR, logger="bacpack.fault_sequence"):
        await runner.tick()
        clock.t = 1006.0
        await runner.tick()

    assert _state_of_slot_10(live) == 1
    assert not caplog.records
