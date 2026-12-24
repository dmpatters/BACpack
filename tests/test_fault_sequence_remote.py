"""Send to controller: a sequence's steps written to the real point behind a
proxy, refusals, and the cleanup that undoes them. The remote is the connector
tests' FakeClient; the local objects are real."""
from __future__ import annotations

import asyncio
import gc
import logging

import pytest
from bacpypes3.basetypes import BinaryPV, PriorityValue, Reliability
from bacpypes3.primitivedata import ObjectIdentifier, Real

from bacpack import config_save, fault_cover, fault_sequence, fault_sequence_state
from bacpack.bacnet_client import ClientError, Point
from bacpack.bacnet_connectors import BacnetConnectorRunner
from bacpack.fault_sequence_runner import FaultSequenceRunner
from bacpack.models import BacnetObject, Connector, ConnectorMapping, Device, ObjectRuntime
from bacpack.objects.command_failure import feedback_mode
from bacpack.object_builder import build_application
from tests.test_bacnet_connectors import NO_ARRAY, REMOTE_AV, REMOTE_AV_ARRAY, FakeClient, _remote_array, _slot

pytestmark = pytest.mark.asyncio

REMOTE_BO = Point("binary-output", 3)
REMOTE_BO_ARRAY = Point("binary-output", 3, "priority-array")
REMOTE_RELIABILITY = Point("analog-value", 5, "reliability")
REMOTE_FEEDBACK = Point("binary-output", 3, "feedback-value")

DENIED = ClientError(
    "analog-value,5: property: write-access-denied",
    kind="error", error_class="property", error_code="write-access-denied", reply="error",
)
DOWN = ClientError("no answer", kind="transport")


class _Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def _stage_rows(session_factory, sequence, object_type, with_proxy, alarming, second=False):
    with session_factory() as session:
        device = Device(id=1, name="D")
        session.add(device)
        session.add(BacnetObject(device=device, object_type="notification-class", instance_number=1, name="NC"))
        local = BacnetObject(
            device=device, object_type=object_type, instance_number=1, name="SP", fault_sequence=sequence,
            alarming_enabled=alarming, notification_class_instance=1 if alarming else None,
        )
        connector = Connector(
            name="Remote", type="bacnet", url="", device=device, remote_device_instance=2,
            poll_interval_seconds=60, timeout_seconds=1, remote_address="10.0.0.2",
        )
        session.add_all([local, connector])
        session.flush()
        mapping_id = None
        if with_proxy:
            remote = ("binary-output", 3) if object_type == "binary-output" else ("analog-value", 5)
            mapping = ConnectorMapping(
                connector=connector, object=local, remote_object_type=remote[0], remote_object_instance=remote[1],
                remote_property="present-value", direction="proxy",
            )
            session.add(mapping)
            session.flush()
            mapping_id = mapping.id
        other = None
        if second:
            other = BacnetObject(
                device=device, object_type="analog-value", instance_number=2, name="SP2",
                fault_sequence={**sequence, "target": "local"},
            )
            session.add(other)
            session.flush()
        session.commit()
        return {
            "object": local.id, "connector": connector.id, "mapping": mapping_id,
            "second": None if other is None else other.id,
        }


def _saved(kind, value, priority, point, ids):
    """One saved cleanup entry: the remote point, connector, mapping and device are recorded."""
    return {
        "kind": kind, "value": value, "priority": priority,
        "point": {"object_type": point.object_type, "instance": point.instance, "prop": point.prop},
        "connector": ids["connector"], "mapping": ids["mapping"], "device": 2,
    }


def _remote_av(client, value=68.0, *, commandable=True):
    client.values = {
        REMOTE_AV: Real(value),
        REMOTE_AV_ARRAY: _remote_array(p8=value) if commandable else NO_ARRAY,
    }


def _app(session_factory):
    with session_factory() as session:
        device = session.get(Device, 1)
        return build_application(device, list(device.objects))


class _Stage:
    def __init__(self, session_factory, ids, app, client, connector, faults, clock):
        self.session_factory = session_factory
        self.ids = ids
        self.object_id = ids["object"]
        self.app = app
        self.client = client
        self.connector = connector
        self.faults = faults
        self.clock = clock

    @property
    def live(self):
        return self.app.get_object_id(ObjectIdentifier(("analog-value", 1)))

    @property
    def live2(self):
        return self.app.get_object_id(ObjectIdentifier(("analog-value", 2)))

    def saved(self, kind, value, priority, point):
        return _saved(kind, value, priority, point, self.ids)

    async def poll(self):
        self.connector._due.clear()
        await self.connector.tick()
        await self.connector.idle()

    def start(self):
        with self.session_factory() as session:
            fault_sequence_state.start(session.get(BacnetObject, self.object_id))
            session.commit()
        self.faults.mark_changed()

    def stop(self):
        with self.session_factory() as session:
            fault_sequence_state.stop(session.get(BacnetObject, self.object_id))
            session.commit()
        self.faults.mark_changed()

    async def tick(self, t):
        self.clock.t = t
        await self.faults.tick()
        await asyncio.sleep(0)

    def runtime(self):
        with self.session_factory() as session:
            runtime = session.get(ObjectRuntime, self.object_id)
            session.expunge(runtime)
            return runtime

    def column(self):
        return self.runtime().fault_cleanup or []

    def status(self):
        return fault_sequence_state.status_view(self.runtime())


async def _stage(
    session_factory, steps, *, target="controller", commandable=True, object_type="analog-value",
    with_proxy=True, alarming=False, loop=False, started=True, synced=True, second=False,
):
    sequence = {"steps": steps, "target": target, "loop": loop}
    ids = _stage_rows(session_factory, sequence, object_type, with_proxy, alarming, second)
    app = _app(session_factory)
    client = FakeClient()
    if object_type == "binary-output":
        client.values = {REMOTE_BO: BinaryPV("inactive"), REMOTE_BO_ARRAY: [PriorityValue(null=())] * 16}
    else:
        _remote_av(client, commandable=commandable)
    connector = BacnetConnectorRunner(session_factory, app, 1, client=client)
    clock = _Clock()
    faults = FaultSequenceRunner(session_factory, app, 1, clock=clock, connector_runner=connector)
    stage = _Stage(session_factory, ids, app, client, connector, faults, clock)
    if synced:
        await connector.tick()
        await connector.idle()
    if started:
        stage.start()
        if second:
            with session_factory() as session:
                fault_sequence_state.start(session.get(BacnetObject, ids["second"]))
                session.commit()
    return stage


_VALUE = {"state": "value", "value": 5.0, "seconds": 10}
_FAULT = {"state": "fault", "reliability": "no-sensor", "seconds": 10}


@pytest.fixture(autouse=True)
def _no_unreachable_hold(monkeypatch):
    monkeypatch.setattr("bacpack.bacnet_connector_proxy.FORWARD_UNREACHABLE_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def _tick_waits_for_its_points(monkeypatch):
    """A tick waits long enough for a point's saves on a busy machine; a test
    about a slow controller sets its own."""
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 10.0)


async def test_controller_value_step_writes_priority_10_on_a_commandable_remote(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, 10)]
    assert fault_cover.get(stage.object_id).mode == "controller"
    assert _slot(stage.live, 10) is None  # the copy gets it through the mirror, not from the sequence


async def test_controller_value_step_writes_plain_present_value_on_a_non_commandable_remote(session_factory):
    stage = await _stage(session_factory, [_VALUE], commandable=False)
    await stage.tick(1000.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, None)]


async def test_controller_fault_step_writes_the_remote_reliability_and_the_copy_shows_it(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    assert stage.client.writes == [(REMOTE_RELIABILITY, "no-sensor", None)]
    assert stage.live.reliability == Reliability("no-sensor")

    await stage.poll()  # a good poll must not clear what the sequence holds
    assert stage.live.reliability == Reliability("no-sensor")


async def test_controller_output_alarm_writes_remote_feedback_value(session_factory):
    stage = await _stage(
        session_factory, [{"state": "alarm", "seconds": 10}, {"state": "normal", "seconds": 10}],
        object_type="binary-output", alarming=True,
    )
    live = stage.app.get_object_id(ObjectIdentifier(("binary-output", 1)))
    await stage.tick(1000.0)
    assert stage.client.writes == [(REMOTE_FEEDBACK, "active", None)]  # the mirrored command is inactive
    assert feedback_mode(live) == "mismatch"

    await stage.tick(1010.0)
    assert stage.client.writes[-1] == (REMOTE_FEEDBACK, "inactive", None)
    assert feedback_mode(live) == "follow"


async def test_a_refused_write_shows_class_and_code_and_the_sequence_carries_on(session_factory):
    stage = await _stage(session_factory, [_FAULT, {"state": "value", "value": 7.0, "seconds": 10}])
    stage.client.write_fail = DENIED
    await stage.tick(1000.0)
    assert stage.live.reliability == Reliability("no-fault-detected")  # not accepted: the copy shows nothing
    refused = stage.status()["last_refused"]
    assert refused["step"] == 1 and refused["what"] == "reliability"
    assert "property" in refused["error"] and "write-access-denied" in refused["error"]

    stage.client.write_fail = None
    await stage.tick(1010.0)
    assert stage.client.writes == [(REMOTE_AV, 7.0, 10)]


async def test_refused_write_logs_are_rate_limited(session_factory, caplog):
    stage = await _stage(session_factory, [{**_FAULT, "seconds": 1}] * 3)
    stage.client.write_fail = DENIED
    with caplog.at_level(logging.WARNING, logger="bacpack.fault_sequence"):
        for t in (1000.0, 1001.0, 1002.0):
            await stage.tick(t)
    lines = [r.getMessage() for r in caplog.records if "refused" in r.getMessage()]
    assert len(lines) == 1 and 'analog-value:1 "SP"' in lines[0]


async def test_stop_writes_back_reliability_and_relinquishes_on_a_commandable_remote(session_factory):
    stage = await _stage(session_factory, [_VALUE, _FAULT])
    await stage.tick(1000.0)
    await stage.tick(1010.0)
    del stage.client.writes[:]

    stage.stop()
    await stage.tick(1011.0)

    assert stage.client.writes == [(REMOTE_RELIABILITY, "no-fault-detected", None), (REMOTE_AV, None, 10)]
    assert stage.live.reliability == Reliability("no-fault-detected")
    assert fault_cover.get(stage.object_id) is None
    assert stage.column() == [] and stage.status()["cleanup_pending"] is False


async def test_stop_restores_the_value_a_non_commandable_remote_held(session_factory):
    stage = await _stage(session_factory, [_VALUE], commandable=False)
    await stage.tick(1000.0)
    del stage.client.writes[:]

    stage.stop()
    await stage.tick(1001.0)

    assert stage.client.writes == [(REMOTE_AV, 68.0, None)]


async def test_cleanup_is_retried_until_it_lands(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    del stage.client.writes[:]
    stage.client.write_fail = DOWN

    stage.stop()
    await stage.tick(1001.0)
    assert stage.status()["cleanup_pending"] is True
    assert stage.column() == [stage.saved("reliability", "no-fault-detected", None, REMOTE_RELIABILITY)]
    assert stage.client.write_attempts == 2

    await stage.tick(1003.0)  # not due yet
    assert stage.client.write_attempts == 2
    await stage.tick(1006.0)
    await stage.tick(1011.0)
    assert stage.client.write_attempts == 4 and stage.status()["cleanup_pending"] is True

    stage.client.write_fail = None
    await stage.tick(1016.0)
    assert stage.client.writes == [(REMOTE_RELIABILITY, "no-fault-detected", None)]
    assert stage.status()["cleanup_pending"] is False and stage.column() == []


async def test_a_cleanup_that_lands_clears_its_earlier_failure(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    assert stage.status()["last_refused"]["what"] == "cleanup reliability"

    stage.client.write_fail = None
    await stage.tick(1006.0)
    assert stage.status()["cleanup_pending"] is False
    assert stage.status()["last_refused"] is None


async def test_cleanup_is_dropped_when_the_mapping_is_removed(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    assert stage.column()

    with session_factory() as session:
        session.delete(session.get(ConnectorMapping, stage.ids["mapping"]))
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()
    await stage.tick(1010.0)

    assert stage.column() == [] and stage.status()["cleanup_pending"] is False


@pytest.mark.parametrize("stopped_first", [False, True])
async def test_pending_cleanup_survives_a_device_restart(session_factory, stopped_first):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    saved = stage.column()
    assert saved
    if not stopped_first:
        stage.start()  # a new run owes nothing new but the old cleanup is still saved
        stage.stop()
    stage.faults.stop()

    # A new device process: new runners over the same database, the remote answering again.
    app = _app(session_factory)
    client = FakeClient()
    _remote_av(client)
    connector = BacnetConnectorRunner(session_factory, app, 1, client=client)
    faults = FaultSequenceRunner(session_factory, app, 1, clock=_Clock(2000.0), connector_runner=connector)
    await faults.tick()  # before the connector runner has read its mappings: nothing can be written yet
    assert client.writes == []
    await connector.tick()
    await connector.idle()
    await faults.tick()

    assert client.writes == [(REMOTE_RELIABILITY, "no-fault-detected", None)]
    assert stage.column() == []


async def test_clean_device_stop_tries_cleanups_once(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    del stage.client.writes[:]

    await stage.faults.shutdown(3.0)

    assert stage.client.writes == [(REMOTE_AV, None, 10)]
    assert fault_cover.get(stage.object_id) is None
    assert stage.runtime().fault_sequence_run is True  # a restarted device plays it again


async def test_a_hanging_remote_is_abandoned_at_the_stop_budget_and_its_cleanup_stays_saved(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.client.write_delay = 30.0

    started = asyncio.get_running_loop().time()
    await stage.faults.shutdown(0.3)

    assert asyncio.get_running_loop().time() - started < 2.0
    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]


async def test_a_controller_sequence_waits_until_the_connector_runner_knows_its_proxies(session_factory):
    stage = await _stage(session_factory, [_VALUE], synced=False)
    await stage.tick(1000.0)
    assert fault_cover.get(stage.object_id) is None and stage.client.writes == []

    await stage.connector.tick()
    await stage.connector.idle()
    await stage.tick(1001.0)
    assert fault_cover.get(stage.object_id).mode == "controller"
    assert stage.client.writes == [(REMOTE_AV, 5.0, 10)]


async def test_stopping_a_controller_sequence_leaves_the_copys_own_slot_to_the_mirror(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.live.priorityArray[9] = PriorityValue(Real(44.0))  # what the mirror put there

    stage.stop()
    await stage.tick(1001.0)

    assert _slot(stage.live, 10) == 44.0


async def test_removing_the_proxy_mapping_stops_a_controller_sequence(session_factory):
    stage = await _stage(session_factory, [_FAULT], loop=True)
    await stage.tick(1000.0)
    assert fault_cover.get(stage.object_id) is not None

    with session_factory() as session:
        session.delete(session.get(ConnectorMapping, stage.ids["mapping"]))
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()
    stage.faults.mark_changed()
    await stage.tick(1001.0)

    assert fault_cover.get(stage.object_id) is None
    runtime = stage.runtime()
    assert runtime.fault_sequence_run is False and runtime.fault_sequence_status["stopped_reason"] == "proxy-removed"
    assert stage.live.reliability == Reliability("no-fault-detected")


async def test_a_controller_sequence_without_a_proxy_runs_as_local_and_says_so(session_factory):
    stage = await _stage(session_factory, [_VALUE], with_proxy=False)
    await stage.tick(1000.0)

    assert _slot(stage.live, 10) == 5.0 and stage.client.writes == []
    assert fault_cover.get(stage.object_id).mode == "local"
    with session_factory() as session:
        row = session.get(BacnetObject, stage.object_id)
        sequence = fault_sequence.normalize(row.fault_sequence)
    assert "send to controller needs a proxy mapping; running as local only" in fault_sequence.misfits(
        "analog-value", {}, sequence, has_proxy=False
    )
    assert fault_sequence.misfits("analog-value", {}, sequence, has_proxy=True) == []


async def test_nothing_is_written_to_the_controller_in_local_mode(session_factory):
    stage = await _stage(session_factory, [_VALUE, _FAULT], target="local")
    for t in (1000.0, 1010.0, 1020.0):
        await stage.tick(t)
    assert stage.client.writes == [] and stage.client.write_attempts == 0


BUSY = ClientError(
    "analog-value,5: device: busy",
    kind="error", error_class="device", error_code="busy", reply="error",
)
OTHER_AV = Point("analog-value", 9)


def _new_process(session_factory, *, t=2000.0):
    """A new device process over the same database, the remote answering."""
    app = _app(session_factory)
    client = FakeClient()
    _remote_av(client)
    connector = BacnetConnectorRunner(session_factory, app, 1, client=client)
    faults = FaultSequenceRunner(session_factory, app, 1, clock=_Clock(t), connector_runner=connector)
    return client, connector, faults


def _retarget(session_factory, mapping_id, instance):
    with session_factory() as session:
        session.get(ConnectorMapping, mapping_id).remote_object_instance = instance
        session.commit()


async def test_a_controller_sequence_waits_for_the_first_good_read(session_factory):
    stage = await _stage(session_factory, [_VALUE], synced=False)
    stage.client.fail = DOWN
    await stage.poll()  # the proxy is attached; its remote hasn't answered
    await stage.tick(1000.0)
    assert stage.client.write_attempts == 0
    assert stage.status()["waiting"] == "controller"
    assert fault_cover.get(stage.object_id).mode == "controller"

    stage.client.fail = None
    await stage.poll()
    await stage.tick(1001.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, 10)]
    assert stage.status()["waiting"] is None


async def test_the_restore_value_is_never_taken_from_an_unmirrored_copy(session_factory):
    stage = await _stage(session_factory, [_VALUE], commandable=False, synced=False)
    stage.client.fail = DOWN
    await stage.poll()
    await stage.tick(1000.0)
    stage.client.fail = None
    await stage.poll()  # the copy now shows the controller's 68
    await stage.tick(1001.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, None)]

    stage.stop()
    await stage.tick(1002.0)
    assert stage.client.writes[-1] == (REMOTE_AV, 68.0, None)


async def test_a_stale_cleanup_does_not_undo_a_new_run(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    assert stage.column()
    stage.client.write_fail = None
    del stage.client.writes[:]

    stage.start()
    await stage.tick(1002.0)
    await stage.tick(1008.0)  # the old cleanup's retry would be due

    assert stage.client.writes == [(REMOTE_AV, 5.0, 10)]
    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]


async def test_a_new_run_keeps_the_true_original_a_pending_cleanup_carries(session_factory):
    stage = await _stage(session_factory, [_VALUE], commandable=False)
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    _remote_av(stage.client, 5.0, commandable=False)  # the controller now holds the step's 5.0
    await stage.poll()
    stage.client.write_fail = None
    del stage.client.writes[:]

    stage.start()
    await stage.tick(1002.0)
    stage.stop()
    await stage.tick(1003.0)

    assert stage.client.writes == [(REMOTE_AV, 5.0, None), (REMOTE_AV, 68.0, None)]


async def test_a_cleanup_is_saved_when_the_write_is_accepted_and_is_not_pending_while_running(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]
    assert stage.status()["cleanup_pending"] is False


async def test_a_killed_device_leaves_its_saved_cleanup_and_the_restart_lands_it_before_the_sequence(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.faults.stop()  # no clean shutdown: the process was killed

    client, connector, faults = _new_process(session_factory)
    await connector.tick()
    await connector.idle()
    await faults.tick()

    assert client.writes == [(REMOTE_AV, None, 10), (REMOTE_AV, 5.0, 10)]
    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]


async def test_a_cleanup_follows_the_recorded_point_when_the_mapping_is_retargeted(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    stage.client.write_fail = None
    _retarget(session_factory, stage.ids["mapping"], 9)
    stage.connector.mark_changed()
    await stage.poll()
    del stage.client.writes[:]

    await stage.tick(1010.0)

    assert stage.client.writes == [(REMOTE_AV, None, 10)]
    assert stage.column() == []


async def test_a_target_changed_mid_run_is_cleaned_up_before_the_new_one_starts(session_factory):
    stage = await _stage(session_factory, [_VALUE], loop=True)
    await stage.tick(1000.0)
    stage.client.values[OTHER_AV] = Real(1.0)
    stage.client.values[Point("analog-value", 9, "priority-array")] = _remote_array(p8=1.0)
    _retarget(session_factory, stage.ids["mapping"], 9)
    stage.connector.mark_changed()
    await stage.poll()
    del stage.client.writes[:]

    await stage.tick(1001.0)

    assert stage.client.writes == [(REMOTE_AV, None, 10), (OTHER_AV, 5.0, 10)]
    assert stage.column() == [stage.saved("value", None, 10, OTHER_AV)]


async def test_a_cleanup_is_dropped_when_its_connector_no_longer_serves_the_point(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    with session_factory() as session:
        session.delete(session.get(Connector, stage.ids["connector"]))
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()
    await stage.tick(1010.0)
    assert stage.column() == []


async def test_a_mapping_removed_under_a_local_sequence_leaves_no_mirror_behind_at_stop(session_factory):
    stage = await _stage(session_factory, [_VALUE], target="local", loop=True)
    assert _slot(stage.live, 8) == 68.0
    await stage.tick(1000.0)
    with session_factory() as session:
        session.delete(session.get(ConnectorMapping, stage.ids["mapping"]))
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()
    assert _slot(stage.live, 8) == 68.0  # the sequence keeps playing on the point as it is

    stage.stop()
    await stage.tick(1001.0)
    assert _slot(stage.live, 8) is None


async def test_a_clean_stop_lands_a_cleanup_adopted_before_the_connector_runner_was_ready(session_factory):
    stage = await _stage(session_factory, [_VALUE], started=False)
    await fault_sequence_state.save_cleanup(
        session_factory, stage.object_id, [stage.saved("value", None, 10, REMOTE_AV)]
    )
    client, connector, faults = _new_process(session_factory)
    await faults.tick()
    assert client.writes == []
    await connector.tick()
    await connector.idle()

    await faults.shutdown(3.0)

    assert client.writes == [(REMOTE_AV, None, 10)]
    assert stage.column() == []


async def test_a_clean_stop_saves_the_cleanups_as_they_now_are_before_trying_any(session_factory):
    stage = await _stage(
        session_factory, [{"state": "alarm", "seconds": 10}], object_type="binary-output", alarming=True,
    )
    live = stage.app.get_object_id(ObjectIdentifier(("binary-output", 1)))
    await stage.tick(1000.0)
    assert [entry["value"] for entry in stage.column() if entry["kind"] == "feedback"] == ["inactive"]
    live.presentValue = BinaryPV("active")  # the command changed after the write was accepted
    stage.client.write_delay = 30.0
    saved_at_attempt = []
    original = stage.client.write

    async def watching(binding, point, value, *, priority, timeout):
        saved_at_attempt.append(stage.column())
        await original(binding, point, value, priority=priority, timeout=timeout)

    stage.client.write = watching
    await stage.faults.shutdown(0.3)

    assert saved_at_attempt
    for column in saved_at_attempt:
        assert [entry["value"] for entry in column if entry["kind"] == "feedback"] == ["active"]


async def test_a_hanging_controller_stalls_only_its_own_point(session_factory, monkeypatch):
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 0.05)
    stage = await _stage(session_factory, [_VALUE, {**_VALUE, "value": 6.0}], second=True)
    stage.client.write_delay = 30.0

    started = asyncio.get_running_loop().time()
    await stage.tick(1000.0)
    assert asyncio.get_running_loop().time() - started < 2.0
    assert _slot(stage.live2, 10) == 5.0

    await stage.tick(1010.0)  # the next step, while the first write still hangs
    assert _slot(stage.live2, 10) == 6.0
    assert stage.client.write_attempts == 1  # never two writes for one point in flight
    stage.faults.stop()


async def test_a_new_run_does_not_show_the_last_runs_refusal(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    stage.client.write_fail = DENIED
    await stage.tick(1000.0)
    assert stage.status()["last_refused"] is not None
    stage.stop()
    await stage.tick(1001.0)

    stage.client.write_fail = None
    stage.start()
    await stage.tick(1002.0)

    assert stage.status()["last_refused"] is None


async def test_a_refused_cleanup_write_shows_its_reason(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DENIED
    stage.stop()
    await stage.tick(1001.0)
    refused = stage.status()["last_refused"]
    assert refused["what"] == "cleanup reliability" and "write-access-denied" in refused["error"]

    stage.client.write_fail = BUSY
    await stage.tick(1006.0)  # a retry, with no sequence playing
    assert "busy" in stage.status()["last_refused"]["error"]


async def test_the_copy_keeps_showing_the_fault_until_its_cleanup_lands(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    assert stage.live.reliability == Reliability("no-sensor")
    await stage.poll()
    assert stage.live.reliability == Reliability("no-sensor")

    stage.client.write_fail = None
    await stage.tick(1006.0)
    assert stage.live.reliability == Reliability("no-fault-detected")
    await stage.poll()  # the mirror no longer holds the fault on the copy
    assert stage.live.reliability == Reliability("no-fault-detected")


async def _retype(stage, monkeypatch, object_type, live):
    """The point is retyped as a real device sees it: both runners are told."""
    monkeypatch.setattr(stage.faults, "_live", lambda _type, _instance: live)
    with stage.session_factory() as session:
        session.get(BacnetObject, stage.object_id).object_type = object_type
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()
    stage.faults.mark_changed()
    del stage.client.writes[:]


@pytest.mark.parametrize("remote_up", [True, False])
async def test_a_point_retyped_to_a_dormant_type_mid_run_still_puts_the_controller_back(
    session_factory, monkeypatch, remote_up
):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    await _retype(stage, monkeypatch, "schedule", None)
    if not remote_up:
        stage.client.write_fail = DOWN

    await stage.tick(1001.0)

    if remote_up:
        assert stage.client.writes == [(REMOTE_AV, None, 10)] and stage.column() == []
    else:
        assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]
        stage.client.write_fail = None
        await stage.tick(1010.0)
        assert stage.client.writes == [(REMOTE_AV, None, 10)] and stage.column() == []


async def test_a_point_retyped_while_the_remote_is_down_is_cleaned_up_once_the_connector_resyncs(
    session_factory, monkeypatch
):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    monkeypatch.setattr(stage.faults, "_live", lambda object_type, instance: None)
    with session_factory() as session:
        session.get(BacnetObject, stage.object_id).object_type = "schedule"
        session.commit()
    stage.faults.mark_changed()
    stage.client.write_fail = DOWN
    await stage.tick(1001.0)
    assert stage.column()

    stage.client.write_fail = None
    stage.connector.mark_changed()
    await stage.poll()
    del stage.client.writes[:]
    await stage.tick(1010.0)

    assert stage.client.writes == [(REMOTE_AV, None, 10)] and stage.column() == []


async def test_a_point_retyped_to_another_sequence_type_is_cleaned_up_before_it_starts_again(
    session_factory, monkeypatch
):
    stage = await _stage(session_factory, [_VALUE], loop=True)
    await stage.tick(1000.0)
    await _retype(stage, monkeypatch, "analog-output", stage.live)  # _must_rebuild: the type changed

    await stage.tick(1001.0)

    assert stage.client.writes[0] == (REMOTE_AV, None, 10)


async def test_a_proxy_added_under_a_sequence_that_fell_back_to_local_switches_to_the_controller(session_factory):
    stage = await _stage(session_factory, [_VALUE], with_proxy=False, loop=True)
    await stage.tick(1000.0)
    assert fault_cover.get(stage.object_id).mode == "local"
    with session_factory() as session:
        session.add(
            ConnectorMapping(
                connector_id=stage.ids["connector"], object_id=stage.object_id, remote_object_type="analog-value",
                remote_object_instance=5, remote_property="present-value", direction="proxy",
            )
        )
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()

    await stage.tick(1001.0)
    assert fault_cover.get(stage.object_id).mode == "controller"
    await stage.poll()  # the mirror runs again now that the point is no longer paused
    await stage.tick(1002.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, 10)]


def _move_to_another_connector(session_factory, ids):
    """The proxy mapping now belongs to a second connector to the same device."""
    with session_factory() as session:
        first = session.get(Connector, ids["connector"])
        second = Connector(
            name="Remote 2", type="bacnet", url="", device_id=first.device_id, remote_device_instance=2,
            poll_interval_seconds=60, timeout_seconds=1, remote_address="10.0.0.2",
        )
        session.add(second)
        session.flush()
        session.get(ConnectorMapping, ids["mapping"]).connector_id = second.id
        session.commit()


async def test_a_cleanup_lands_through_its_old_connector_when_the_mapping_moved_to_another(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    stage.client.write_fail = None
    _move_to_another_connector(session_factory, stage.ids)
    stage.connector.mark_changed()
    await stage.poll()
    del stage.client.writes[:]

    await stage.tick(1010.0)

    assert stage.client.writes == [(REMOTE_AV, None, 10)] and stage.column() == []
    with session_factory() as session:
        new_id = session.get(ConnectorMapping, stage.ids["mapping"]).connector_id
    assert new_id != stage.ids["connector"]
    # It went out through the connector it was armed on, not the mapping's new one.
    assert stage.connector._status[stage.ids["connector"]]["last_forward"]
    assert not stage.connector._status[new_id].get("last_forward")


async def test_a_cleanup_is_dropped_when_its_connector_now_serves_another_device(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    stage.client.write_fail = None
    with session_factory() as session:
        session.get(Connector, stage.ids["connector"]).remote_device_instance = 77
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()
    del stage.client.writes[:]

    await stage.tick(1010.0)

    assert stage.client.writes == [] and stage.column() == []


async def _owing_with_the_remote_down(session_factory):
    """A value cleanup owed, the controller not taking it."""
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    assert stage.column()
    stage.client.write_fail = None
    del stage.client.writes[:]
    return stage


async def _edit_and_resync(stage, edit):
    with stage.session_factory() as session:
        edit(session)
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()


async def _owed_cleanup_waits_then_lands(stage, unusable, usable, t):
    """The cleanup stays saved and shown, sends nothing while the route is
    unusable, and lands once it is usable again."""
    await _edit_and_resync(stage, unusable)
    attempts = stage.client.write_attempts
    await stage.tick(t)
    assert stage.client.write_attempts == attempts
    assert stage.column() and stage.status()["cleanup_pending"] is True

    await _edit_and_resync(stage, usable)
    await stage.tick(t + 10.0)
    assert stage.client.writes == [(REMOTE_AV, None, 10)] and stage.column() == []
    assert stage.status()["cleanup_pending"] is False


async def test_an_owed_cleanup_waits_out_a_disabled_connector(session_factory):
    stage = await _owing_with_the_remote_down(session_factory)
    connector = stage.ids["connector"]
    await _owed_cleanup_waits_then_lands(
        stage,
        lambda s: setattr(s.get(Connector, connector), "enabled", False),
        lambda s: setattr(s.get(Connector, connector), "enabled", True),
        1010.0,
    )


async def test_an_owed_cleanup_waits_out_a_mapping_switched_to_read(session_factory):
    stage = await _owing_with_the_remote_down(session_factory)
    mapping = stage.ids["mapping"]
    await _owed_cleanup_waits_then_lands(
        stage,
        lambda s: setattr(s.get(ConnectorMapping, mapping), "direction", "read"),
        lambda s: setattr(s.get(ConnectorMapping, mapping), "direction", "proxy"),
        1010.0,
    )


async def test_an_owed_cleanup_waits_out_a_mapping_that_lost_its_remote_type(session_factory):
    stage = await _owing_with_the_remote_down(session_factory)
    mapping = stage.ids["mapping"]
    await _owed_cleanup_waits_then_lands(
        stage,
        lambda s: setattr(s.get(ConnectorMapping, mapping), "remote_object_type", None),
        lambda s: setattr(s.get(ConnectorMapping, mapping), "remote_object_type", "analog-value"),
        1010.0,
    )


async def test_an_owed_cleanup_on_a_disabled_connector_is_dropped_once_it_serves_another_device(session_factory):
    stage = await _owing_with_the_remote_down(session_factory)
    connector = stage.ids["connector"]

    def elsewhere(session):
        row = session.get(Connector, connector)
        row.enabled = False
        row.remote_device_instance = 77

    await _edit_and_resync(stage, elsewhere)
    await stage.tick(1010.0)

    assert stage.column() == [] and stage.status()["cleanup_pending"] is False
    assert stage.client.writes == []


async def test_an_owed_cleanup_on_a_disabled_connector_is_dropped_when_the_mapping_is_deleted(session_factory):
    stage = await _owing_with_the_remote_down(session_factory)
    connector, mapping = stage.ids["connector"], stage.ids["mapping"]

    def gone(session):
        session.get(Connector, connector).enabled = False
        session.delete(session.get(ConnectorMapping, mapping))

    await _edit_and_resync(stage, gone)
    await stage.tick(1010.0)

    assert stage.column() == [] and stage.client.writes == []


async def test_a_mapping_moved_to_another_connector_mid_run_is_undone_through_the_old_one(session_factory):
    stage = await _stage(session_factory, [_VALUE], loop=True)
    await stage.tick(1000.0)
    _move_to_another_connector(session_factory, stage.ids)
    stage.connector.mark_changed()
    await stage.poll()
    del stage.client.writes[:]

    await stage.tick(1001.0)

    assert stage.client.writes[0] == (REMOTE_AV, None, 10)
    assert stage.column() and stage.column()[0]["connector"] != stage.ids["connector"]


async def _drained():
    await config_save.run_in_order(lambda: None)


async def test_an_unclean_stop_while_a_cleanup_save_waits_still_saves_it(session_factory, monkeypatch):
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 0.05)
    stage = await _stage(session_factory, [_VALUE])
    lock = config_save._lock()
    await lock.acquire()
    await stage.tick(1000.0)
    stage.faults.stop()  # ReinitializeDevice: the point's task is cancelled while its save waits
    lock.release()
    await _drained()

    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]
    assert stage.client.writes in ([], [(REMOTE_AV, 5.0, 10)])


async def test_a_write_cancelled_in_flight_has_its_cleanup_saved(session_factory, monkeypatch):
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 0.05)
    stage = await _stage(session_factory, [_VALUE])
    stage.client.write_delay = 0.2
    await stage.tick(1000.0)  # the write is on the wire
    stage.faults.stop()
    await _drained()

    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]


async def test_a_clean_stop_with_the_remote_down_keeps_the_cleanup_of_a_save_that_was_waiting(
    session_factory, monkeypatch
):
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 0.05)
    stage = await _stage(session_factory, [_VALUE])
    lock = config_save._lock()
    await lock.acquire()
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    shutdown = asyncio.ensure_future(stage.faults.shutdown(3.0))
    for _ in range(5):
        await asyncio.sleep(0)
    lock.release()
    await shutdown
    await _drained()

    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]


async def test_a_clean_stop_waits_for_a_write_in_flight_and_then_puts_it_back(session_factory, monkeypatch):
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 0.05)
    stage = await _stage(session_factory, [_VALUE])
    stage.client.write_delay = 0.2
    await stage.tick(1000.0)  # the write is on the wire
    stage.client.write_delay = 0.0

    await stage.faults.shutdown(3.0)
    await _drained()

    assert stage.client.writes == [(REMOTE_AV, 5.0, 10), (REMOTE_AV, None, 10)]
    assert stage.column() == []


async def test_a_failed_cleanup_save_sends_nothing_and_the_next_step_saves_it_again(session_factory, monkeypatch):
    stage = await _stage(session_factory, [_VALUE, {**_VALUE, "value": 6.0}])
    real = fault_sequence_state.save_cleanup
    failures = []

    async def flaky(factory, object_id, cleanup):
        if not failures:
            failures.append(cleanup)
            raise RuntimeError("database is locked")
        await real(factory, object_id, cleanup)

    monkeypatch.setattr(fault_sequence_state, "save_cleanup", flaky)
    await stage.tick(1000.0)
    assert stage.client.write_attempts == 0 and stage.column() == []
    assert stage.status()["last_refused"]["step"] == 1

    await stage.tick(1010.0)

    assert stage.client.writes == [(REMOTE_AV, 6.0, 10)]
    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]


async def test_a_failed_cleanup_save_is_logged_once(session_factory, monkeypatch, caplog):
    stage = await _stage(session_factory, [_VALUE])

    async def failing(factory, object_id, cleanup):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(fault_sequence_state, "save_cleanup", failing)
    with caplog.at_level(logging.ERROR, logger="bacpack.fault_sequence"):
        await stage.tick(1000.0)

    lines = [r for r in caplog.records if "could not save the fault sequence cleanups" in r.getMessage()]
    assert len(lines) == 1


async def test_a_write_that_got_no_answer_keeps_its_cleanup_since_it_may_have_landed(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    stage.client.write_fail = DOWN
    await stage.tick(1000.0)
    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]

    stage.client.write_fail = None
    stage.stop()
    await stage.tick(1001.0)
    assert stage.client.writes == [(REMOTE_AV, None, 10)] and stage.column() == []


async def test_a_refused_write_leaves_no_cleanup_behind(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    stage.client.write_fail = DENIED
    await stage.tick(1000.0)
    assert stage.column() == []


async def test_a_retargeted_mapping_waits_for_a_read_of_the_new_point(session_factory):
    stage = await _stage(session_factory, [_VALUE], commandable=False, loop=True)
    await stage.tick(1000.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, None)]
    await stage.poll()
    stage.client.values[OTHER_AV] = Real(1.0)
    stage.client.values[Point("analog-value", 9, "priority-array")] = _remote_array(p8=1.0)  # commandable
    _retarget(session_factory, stage.ids["mapping"], 9)
    stage.connector.mark_changed()
    await stage.connector.tick()  # the re-sync makes the connector poll at once
    await stage.connector.idle()
    del stage.client.writes[:]

    await stage.tick(1001.0)

    assert (OTHER_AV, 5.0, 10) in stage.client.writes


async def test_a_landing_cleanup_does_not_wipe_a_local_runs_fault_on_the_copy(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)
    with session_factory() as session:
        obj = session.get(BacnetObject, stage.object_id)
        obj.fault_sequence = {**obj.fault_sequence, "target": "local"}
        fault_sequence_state.start(obj)
        session.commit()
    stage.faults.mark_changed()
    del stage.client.writes[:]
    await stage.tick(1006.0)  # the local run begins; the retry still fails
    assert stage.live.reliability == Reliability("no-sensor")

    stage.client.write_fail = None
    await stage.tick(1011.0)

    assert stage.client.writes == [(REMOTE_RELIABILITY, "no-fault-detected", None)]
    assert stage.live.reliability == Reliability("no-sensor")


async def test_an_owed_cleanups_refusal_is_added_to_the_status_as_it_stands(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DENIED
    stage.stop()
    await stage.tick(1001.0)
    with session_factory() as session:  # another process rewrites the status between two retries
        runtime = session.get(ObjectRuntime, stage.object_id)
        runtime.fault_sequence_status = {**runtime.fault_sequence_status, "stopped_reason": "marker"}
        session.commit()

    stage.client.write_fail = BUSY
    await stage.tick(1006.0)

    status = stage.status()
    assert "busy" in status["last_refused"]["error"] and status["stopped_reason"] == "marker"


async def test_a_points_idle_state_is_forgotten_once_it_has_nothing_left(session_factory):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DENIED
    stage.stop()
    await stage.tick(1001.0)
    await stage.tick(1002.0)
    assert stage.object_id in stage.faults._shown
    with session_factory() as session:
        session.get(BacnetObject, stage.object_id).fault_sequence = None
        session.commit()
    stage.client.write_fail = None
    stage.faults.mark_changed()
    await stage.tick(1006.0)  # the cleanup lands
    assert stage.column() == []
    stage.faults.mark_changed()
    await stage.tick(1007.0)

    assert stage.faults._shown == {}


async def test_a_killed_devices_restart_shows_its_cleanups_owed_even_when_the_sequence_cannot_run(
    session_factory, monkeypatch
):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    stage.faults.stop()
    assert stage.status()["cleanup_pending"] is False  # armed while the sequence ran

    client, connector, faults = _new_process(session_factory)
    monkeypatch.setattr(faults, "_live", lambda object_type, instance: None)  # the point isn't in the device
    await faults.tick()

    assert stage.status()["cleanup_pending"] is True


async def test_a_mapping_that_comes_back_no_longer_owes_a_mirror_clear(session_factory):
    stage = await _stage(session_factory, [_VALUE], target="local", loop=True)
    await stage.tick(1000.0)
    with session_factory() as session:
        session.delete(session.get(ConnectorMapping, stage.ids["mapping"]))
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()

    with session_factory() as session:
        session.add(
            ConnectorMapping(
                connector_id=stage.ids["connector"], object_id=stage.object_id, remote_object_type="analog-value",
                remote_object_instance=5, remote_property="present-value", direction="proxy",
            )
        )
        session.commit()
    stage.connector.mark_changed()
    await stage.poll()

    stage.stop()
    await stage.tick(1001.0)
    assert _slot(stage.live, 8) == 68.0  # the mirror stays as the remote's value, not cleared


async def test_a_poll_of_the_old_point_in_flight_across_a_retarget_is_not_taken_for_the_new_one(session_factory):
    stage = await _stage(session_factory, [_VALUE], commandable=False, loop=True)
    await stage.tick(1000.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, None)]
    gate = asyncio.Event()
    stage.client.read_gate = gate
    stage.connector._due.clear()
    await stage.connector.tick()
    for _ in range(3):
        await asyncio.sleep(0)  # the poll of the old point is on the wire
    stage.client.values[OTHER_AV] = Real(1.0)
    stage.client.values[Point("analog-value", 9, "priority-array")] = _remote_array(p8=1.0)
    _retarget(session_factory, stage.ids["mapping"], 9)
    stage.connector.mark_changed()
    await stage.connector.tick()  # re-synced onto the new point; the old poll still runs
    gate.set()
    stage.client.read_gate = None
    await stage.connector.idle()  # the old poll lands

    assert stage.connector.proxy_target("analog-value", 1).commandable is None
    assert stage.connector._due.get(stage.ids["connector"]) is None  # read again at once
    del stage.client.writes[:]
    await stage.tick(1001.0)
    assert [w for w in stage.client.writes if w[0] == OTHER_AV] == []  # not yet read: nothing written to it

    await stage.poll()
    await stage.tick(1010.0)
    assert (OTHER_AV, 5.0, 10) in stage.client.writes  # read first: the new point is commandable


AV7 = Point("analog-value", 7)


async def test_a_poll_of_the_old_device_in_flight_across_a_device_change_does_not_say_the_new_one_is_commandable(
    session_factory,
):
    stage = await _stage(session_factory, [_VALUE], loop=True)
    await stage.tick(1000.0)
    assert stage.client.writes == [(REMOTE_AV, 5.0, 10)]
    gate = asyncio.Event()
    stage.client.read_gate = gate
    stage.connector._due.clear()
    await stage.connector.tick()
    for _ in range(3):
        await asyncio.sleep(0)  # the poll of the old device is on the wire
    with session_factory() as session:
        session.get(Connector, stage.ids["connector"]).remote_device_instance = 200
        session.commit()
    stage.connector.mark_changed()
    await stage.connector.tick()  # re-synced onto the new device; the old poll still runs
    gate.set()
    stage.client.read_gate = None
    await stage.connector.idle()  # the old poll lands, saying the point is commandable

    assert stage.connector.proxy_target("analog-value", 1).commandable is None
    del stage.client.writes[:]
    await stage.tick(1001.0)
    assert [w for w in stage.client.writes if w[0] == REMOTE_AV] == []  # not read yet: nothing written

    _remote_av(stage.client, commandable=False)
    await stage.poll()
    await stage.tick(1010.0)
    assert (REMOTE_AV, 5.0, None) in stage.client.writes  # read first: the new device's point isn't commandable


async def _two_controller_points(session_factory):
    """AV-1 (remote AV 5) and AV-2 (remote AV 7) both play to a controller."""
    stage = await _stage(session_factory, [_VALUE, {**_VALUE, "value": 6.0}], second=True, started=False)
    with session_factory() as session:
        other = session.get(BacnetObject, stage.ids["second"])
        other.fault_sequence = {**other.fault_sequence, "target": "controller"}
        session.add(
            ConnectorMapping(
                connector_id=stage.ids["connector"], object_id=other.id, remote_object_type="analog-value",
                remote_object_instance=7, remote_property="present-value", direction="proxy",
            )
        )
        session.commit()
    stage.client.values[AV7] = Real(1.0)
    stage.client.values[Point("analog-value", 7, "priority-array")] = _remote_array(p8=1.0)
    stage.connector.mark_changed()
    await stage.poll()
    stage.start()
    with session_factory() as session:
        fault_sequence_state.start(session.get(BacnetObject, stage.ids["second"]))
        session.commit()
    return stage


async def test_a_hung_write_on_one_point_does_not_cost_another_points_cleanup_at_a_clean_stop(
    session_factory, monkeypatch
):
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 0.05)
    stage = await _two_controller_points(session_factory)
    await stage.tick(1000.0)
    assert (AV7, 5.0, 10) in stage.client.writes and (REMOTE_AV, 5.0, 10) in stage.client.writes
    original = stage.client.write

    async def write(binding, point, value, *, priority, timeout):
        if point == REMOTE_AV:
            await asyncio.sleep(30)
        await original(binding, point, value, priority=priority, timeout=timeout)

    stage.client.write = write
    await stage.tick(1010.0)  # AV-1's next step hangs on its controller; AV-2's lands
    del stage.client.writes[:]

    await stage.faults.shutdown(1.0)

    assert (AV7, None, 10) in stage.client.writes
    assert (REMOTE_AV, None, 10) not in stage.client.writes
    saved = {(entry["point"]["instance"]) for entry in stage.column()}
    assert saved == {5}  # the hung point's cleanup stays saved for the restart


async def test_no_step_is_written_to_a_controller_once_a_clean_stop_has_begun(session_factory, monkeypatch):
    monkeypatch.setattr("bacpack.fault_sequence_runner.TICK_JOIN_SECONDS", 0.05)
    steps = [_VALUE, {**_VALUE, "value": 6.0}, {**_VALUE, "value": 7.0}]
    stage = await _stage(session_factory, steps, loop=True)
    await stage.tick(1000.0)
    gate = asyncio.Event()
    original = stage.client.write

    async def write(binding, point, value, *, priority, timeout):
        await gate.wait()
        await original(binding, point, value, priority=priority, timeout=timeout)

    stage.client.write = write
    await stage.tick(1020.0)  # catching up: step 2's write is in flight, step 3's is next
    del stage.client.writes[:]

    shutdown = asyncio.ensure_future(stage.faults.shutdown(3.0))
    for _ in range(5):
        await asyncio.sleep(0)
    gate.set()
    await shutdown

    assert (REMOTE_AV, 7.0, 10) not in stage.client.writes
    assert stage.client.writes[-1] == (REMOTE_AV, None, 10)


async def test_a_step_owed_while_out_of_service_is_not_written_once_a_clean_stop_has_begun(session_factory):
    stage = await _stage(session_factory, [_VALUE, {**_VALUE, "value": 6.0}], loop=True)
    await stage.tick(1000.0)
    stage.live.outOfService = True
    await stage.tick(1010.0)  # step 2 comes due while out of service: owed
    stage.live.outOfService = False
    stage.faults._stopping = True
    del stage.client.writes[:]

    await stage.tick(1011.0)  # back in service: the owed step would apply now

    assert stage.client.writes == []


async def test_a_write_that_never_left_for_want_of_a_binding_leaves_no_cleanup_behind(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    stage.client.fail = DOWN  # no I-Am: the bind fails before anything is sent
    await stage.tick(1000.0)

    assert stage.client.write_attempts == 0
    assert stage.column() == []
    assert stage.status()["last_refused"]["error"] == "communication: timeout"


async def test_a_write_held_back_after_an_unanswered_one_leaves_no_cleanup_behind(session_factory, monkeypatch):
    monkeypatch.setattr("bacpack.bacnet_connector_proxy.FORWARD_UNREACHABLE_SECONDS", 100.0)
    stage = await _stage(session_factory, [_VALUE, _FAULT])
    stage.client.write_fail = DOWN
    await stage.tick(1000.0)  # sent, no answer: it may have landed
    await stage.tick(1010.0)  # the fault step is held back, never sent

    assert stage.client.write_attempts == 1
    assert stage.column() == [stage.saved("value", None, 10, REMOTE_AV)]


async def test_an_idle_status_that_failed_to_save_is_saved_again_next_tick(session_factory, monkeypatch):
    stage = await _stage(session_factory, [_FAULT])
    await stage.tick(1000.0)
    stage.client.write_fail = DOWN
    stage.stop()
    await stage.tick(1001.0)  # the stop saves the timeout
    assert stage.status()["last_refused"]["error"] == "communication: timeout"

    real = fault_sequence_state.update_status_or_raise
    failures = []

    async def flaky(factory, object_id, **fields):
        if not failures:
            failures.append(fields)
            raise RuntimeError("database is locked")
        await real(factory, object_id, **fields)

    monkeypatch.setattr(fault_sequence_state, "update_status_or_raise", flaky)
    stage.client.write_fail = None
    await stage.tick(1006.0)  # idle now: the cleanup lands, the save of that fails
    assert failures
    assert stage.status()["last_refused"] is not None

    await stage.tick(1007.0)

    assert stage.status()["cleanup_pending"] is False and stage.status()["last_refused"] is None


async def test_a_cleanup_save_that_fails_after_its_caller_was_cancelled_is_logged_not_left_unretrieved(
    session_factory, monkeypatch, caplog
):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    gate = asyncio.Event()

    async def failing(factory, object_id, cleanup):
        await gate.wait()
        raise RuntimeError("database is locked")

    monkeypatch.setattr(fault_sequence_state, "save_cleanup", failing)
    stage.faults._saved_cleanup[stage.object_id] = []  # what is saved no longer matches
    unretrieved = []
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: unretrieved.append(context))

    caller = asyncio.ensure_future(stage.faults._save_cleanups_of(stage.object_id))
    for _ in range(3):
        await asyncio.sleep(0)
    caller.cancel()
    await asyncio.gather(caller, return_exceptions=True)
    with caplog.at_level(logging.ERROR, logger="bacpack.fault_sequence"):
        gate.set()
        await _drained()
        gc.collect()

    assert unretrieved == []
    assert any("could not save the fault sequence cleanups" in record.getMessage() for record in caplog.records)


def _set_usable(stage, *, enabled=True, instance=2):
    with stage.session_factory() as session:
        connector = session.get(Connector, stage.ids["connector"])
        connector.enabled = enabled
        connector.remote_device_instance = instance
        session.commit()
    stage.connector.mark_changed()


@pytest.mark.parametrize("unusable", [dict(enabled=False), dict(instance=None)], ids=["disabled", "no-instance"])
async def test_a_controller_sequence_with_an_unusable_proxy_waits_and_writes_nothing(session_factory, unusable):
    stage = await _stage(session_factory, [_FAULT, _VALUE], synced=False)
    _set_usable(stage, **unusable)
    await stage.poll()
    await stage.tick(1000.0)
    await stage.tick(1100.0)

    assert stage.status()["waiting"] == "controller" and stage.runtime().fault_sequence_run is True
    assert fault_cover.get(stage.object_id).mode == "controller"
    assert stage.client.write_attempts == 0
    assert _slot(stage.live, 10) is None and stage.live.reliability != Reliability("no-sensor")

    _set_usable(stage)
    await stage.poll()
    await stage.tick(1101.0)
    assert stage.client.writes == [(REMOTE_RELIABILITY, "no-sensor", None)]  # from step 1
    assert stage.status()["waiting"] is None


async def test_disabling_the_connector_under_a_controller_sequence_stops_it(session_factory):
    stage = await _stage(session_factory, [_VALUE])
    await stage.tick(1000.0)
    _set_usable(stage, enabled=False)
    await stage.poll()
    await stage.tick(1001.0)

    runtime = stage.runtime()
    assert runtime.fault_sequence_run is False
    assert runtime.fault_sequence_status["stopped_reason"] == "proxy-removed"


async def test_a_local_fallback_waits_once_an_unusable_proxy_appears(session_factory):
    stage = await _stage(session_factory, [_VALUE], with_proxy=False)
    await stage.tick(1000.0)
    assert _slot(stage.live, 10) == 5.0
    with session_factory() as session:
        connector = session.get(Connector, stage.ids["connector"])
        connector.enabled = False
        session.add(ConnectorMapping(
            connector=connector, object=session.get(BacnetObject, stage.object_id),
            remote_object_type="analog-value", remote_object_instance=5,
            remote_property="present-value", direction="proxy",
        ))
        session.commit()
    stage.connector.mark_changed()
    stage.faults.mark_changed()
    await stage.poll()
    await stage.tick(1001.0)

    assert fault_cover.get(stage.object_id).mode == "controller"
    assert stage.status()["waiting"] == "controller" and _slot(stage.live, 10) is None
    assert stage.client.write_attempts == 0


_NORMAL = {"state": "normal", "seconds": 10}


async def test_a_run_that_waited_takes_its_start_value_when_the_wait_ends(session_factory):
    stage = await _stage(session_factory, [_NORMAL], synced=False)
    _set_usable(stage, enabled=False)
    await stage.poll()
    await stage.tick(1000.0)
    assert stage.status()["waiting"] == "controller"

    _remote_av(stage.client, 50.0)
    _set_usable(stage)
    await stage.poll()
    await stage.tick(1001.0)

    assert [(point, value) for point, value, _priority in stage.client.writes] == [(REMOTE_AV, 50.0)]


async def test_a_restart_that_never_waited_keeps_the_start_value(session_factory):
    stage = await _stage(session_factory, [_VALUE, _NORMAL])
    await stage.tick(1000.0)
    _remote_av(stage.client, 5.0)  # the controller now holds what the step wrote
    await stage.poll()
    stage.start()
    await stage.tick(1001.0)
    await stage.tick(1012.0)

    assert [value for point, value, _priority in stage.client.writes if point == REMOTE_AV] == [5.0, 5.0, 68.0]


async def _waited_run_in_its_start_offset(session_factory):
    """Waited for its controller, which is now known; no step entered yet."""
    stage = await _stage(session_factory, [_NORMAL], synced=False)
    with session_factory() as session:
        obj = session.get(BacnetObject, stage.object_id)
        obj.fault_sequence = {**obj.fault_sequence, "start_offset_s": 60}
        session.commit()
    stage.faults.mark_changed()
    _set_usable(stage, enabled=False)
    await stage.poll()
    await stage.tick(1000.0)
    _set_usable(stage)
    await stage.poll()
    await stage.tick(1001.0)
    assert stage.status()["waiting"] is None and stage.client.write_attempts == 0
    return stage


async def test_a_mapping_moved_after_the_wait_rebuilds_before_the_first_write(session_factory):
    stage = await _waited_run_in_its_start_offset(session_factory)
    other = Point("analog-value", 6)
    stage.client.values[other] = Real(12.0)
    stage.client.values[Point("analog-value", 6, "priority-array")] = NO_ARRAY
    with session_factory() as session:
        session.get(ConnectorMapping, stage.ids["mapping"]).remote_object_instance = 6
        session.commit()
    stage.connector.mark_changed()
    stage.faults.mark_changed()
    for t in (1002.0, 1003.0, 1070.0, 1071.0):
        await stage.poll()
        await stage.tick(t)

    assert [(point, value) for point, value, _priority in stage.client.writes] == [(other, 12.0)]


async def test_stopping_a_run_that_waited_and_wrote_nothing_writes_nothing(session_factory):
    stage = await _waited_run_in_its_start_offset(session_factory)
    stage.stop()
    await stage.tick(1002.0)

    assert stage.client.write_attempts == 0
    assert stage.runtime().fault_sequence_run is False


async def test_disabling_the_connector_after_the_wait_stops_the_run(session_factory):
    stage = await _waited_run_in_its_start_offset(session_factory)
    _set_usable(stage, enabled=False)
    await stage.poll()
    await stage.tick(1002.0)

    runtime = stage.runtime()
    assert runtime.fault_sequence_run is False
    assert runtime.fault_sequence_status["stopped_reason"] == "proxy-removed"
    assert stage.client.write_attempts == 0
