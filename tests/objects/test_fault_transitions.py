"""Transitions into and out of FAULT: immediate whatever Time_Delay is, with
the event algorithm held while Reliability is faulted."""
from __future__ import annotations

import asyncio

import pytest
from bacpypes3.basetypes import EventState
from bacpypes3.primitivedata import ObjectIdentifier

from bacpack import bacpypes3_compat
from bacpack.models import BacnetObject, Device
from bacpack.object_builder import build_application
from bacpack.objects.command_failure import set_feedback_mode

pytestmark = pytest.mark.asyncio

DELAY = 1  # seconds; Time_Delay is a whole number


async def _settle():
    await asyncio.sleep(0.05)


async def _wait_out_the_delay():
    await asyncio.sleep(DELAY + 0.3)


async def _point(object_type: str, delay: int = DELAY, **fields):
    """One alarming point in a built application, with every notification its
    algorithm sends recorded as (fromState, toState)."""
    rows = [
        BacnetObject(object_type="notification-class", instance_number=1, name="NC-1"),
        BacnetObject(
            object_type=object_type, instance_number=1, name="P-1", alarming_enabled=True,
            notification_class_instance=1, alarm_time_delay=delay, **fields,
        ),
    ]
    app = build_application(Device(id=599001, name="Test Device"), rows)
    obj = app.get_object_id(ObjectIdentifier((object_type, 1)))
    await _settle()
    sent: list = []

    async def record(parameters):
        sent.append((parameters["fromState"], parameters["toState"]))

    bacpypes3_compat.event_algorithm(obj).send_notifications = record
    return obj, sent


async def _analog(delay: int = DELAY):
    return await _point("analog-input", delay, units="percent", alarm_high_limit=100.0, alarm_low_limit=0.0)


@pytest.mark.parametrize("delay", [0, DELAY])
async def test_value_updates_after_a_fault_clears_leave_the_point_normal(delay):
    obj, sent = await _analog(delay)
    obj.presentValue = 50.0
    await _settle()
    obj.reliability = "over-range"
    await _settle()
    assert obj.eventState == EventState.fault
    obj.reliability = "no-fault-detected"
    await _settle()
    assert obj.eventState == EventState.normal
    for value in (51.0, 52.0):
        obj.presentValue = value
        await _settle()
    assert obj.eventState == EventState.normal
    assert sent == [(EventState.normal, EventState.fault), (EventState.fault, EventState.normal)]


async def test_a_value_change_right_after_a_fault_keeps_the_fault():
    obj, sent = await _analog()
    obj.presentValue = 50.0
    await _settle()
    obj.reliability = "over-range"
    await _settle()
    obj.presentValue = 60.0
    await _wait_out_the_delay()
    assert obj.eventState == EventState.fault
    assert sent == [(EventState.normal, EventState.fault)]


async def test_a_value_above_the_high_limit_raises_no_alarm_while_faulted():
    obj, sent = await _analog()
    obj.reliability = "over-range"
    await _settle()
    obj.presentValue = 500.0
    await _wait_out_the_delay()
    assert obj.eventState == EventState.fault
    assert sent == [(EventState.normal, EventState.fault)]


async def test_a_high_limit_alarm_follows_recovery_after_time_delay():
    obj, sent = await _analog()
    obj.reliability = "over-range"
    await _settle()
    obj.presentValue = 500.0
    obj.reliability = "no-fault-detected"
    await _settle()
    assert obj.eventState == EventState.normal  # the alarm still waits out Time_Delay
    await _wait_out_the_delay()
    assert obj.eventState == EventState.highLimit
    assert sent[-1] == (EventState.normal, EventState.highLimit)


@pytest.mark.parametrize("delay", [0, DELAY])
async def test_a_value_that_went_over_the_limit_while_faulted_alarms_on_recovery(delay):
    obj, sent = await _analog(delay)
    obj.presentValue = 50.0
    await _settle()
    obj.reliability = "over-range"
    await _settle()
    obj.presentValue = 500.0
    await _settle()
    obj.reliability = "no-fault-detected"  # no further value write
    await _settle()
    if delay:
        assert obj.eventState == EventState.normal
        await _wait_out_the_delay()
    assert obj.eventState == EventState.highLimit
    assert sent == [
        (EventState.normal, EventState.fault),
        (EventState.fault, EventState.normal),
        (EventState.normal, EventState.highLimit),
    ]


async def test_a_fault_cancels_a_pending_alarm():
    obj, sent = await _analog()
    obj.presentValue = 500.0
    await _settle()
    assert obj.eventState == EventState.normal  # pending
    obj.reliability = "over-range"
    await _wait_out_the_delay()
    assert obj.eventState == EventState.fault
    assert sent == [(EventState.normal, EventState.fault)]


async def test_a_change_of_fault_reason_is_notified_once():
    obj, sent = await _analog()
    obj.reliability = "over-range"
    await _settle()
    obj.reliability = "under-range"
    await _settle()
    assert obj.eventState == EventState.fault
    assert sent == [(EventState.normal, EventState.fault), (EventState.fault, EventState.fault)]


async def test_change_of_state_recovers_and_alarms_again():
    obj, sent = await _point("binary-value", alarm_value=1, relinquish_default="inactive")
    obj.reliability = "no-sensor"
    await _settle()
    obj.presentValue = "active"
    await _wait_out_the_delay()
    assert obj.eventState == EventState.fault
    obj.reliability = "no-fault-detected"
    await _settle()
    obj.presentValue = "inactive"
    await _settle()
    obj.presentValue = "active"
    await _wait_out_the_delay()
    assert obj.eventState == EventState.offnormal
    assert sent == [
        (EventState.normal, EventState.fault),
        (EventState.fault, EventState.normal),
        (EventState.normal, EventState.offnormal),
    ]


async def test_command_failure_recovers_from_a_fault():
    obj, sent = await _point("binary-output", relinquish_default="inactive")
    obj.reliability = "no-sensor"
    await _settle()
    set_feedback_mode(obj, "mismatch")
    await _wait_out_the_delay()
    assert obj.eventState == EventState.fault
    set_feedback_mode(obj, "follow")
    obj.reliability = "no-fault-detected"
    await _settle()
    assert obj.eventState == EventState.normal
    assert sent == [(EventState.normal, EventState.fault), (EventState.fault, EventState.normal)]
