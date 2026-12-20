"""Command-failure alarming on Binary Output and Multi-state Output: the
event goes off-normal while Feedback_Value differs from Present_Value."""
from __future__ import annotations

import asyncio

import pytest
from bacpypes3.app import Application
from bacpypes3.basetypes import EventState, PropertyIdentifier
from bacpypes3.errors import PropertyError

from bacpack import bacpypes3_compat
from bacpack.models import Device
from bacpack.objects.command_failure import (
    CommandFailureAlgorithm,
    feedback_mode,
    set_feedback_mode,
)
from bacpack.objects.binary import ValidatedBinaryOutputObjectIR
from bacpack.objects.device import build_device_object
from bacpack.objects.multistate import ValidatedMultiStateOutputObjectIR
from bacpack.objects.notification_class import LocalNotificationClassObject, build_recipient_list


def _alarm_kwargs(time_delay: int) -> dict:
    return dict(
        notificationClass=1,
        timeDelay=time_delay,
        timeDelayNormal=None,
        eventEnable=[True, True, True],
        ackedTransitions=[True, True, True],
        notifyType="alarm",
        eventTimeStamps=[None, None, None],
        eventDetectionEnable=True,
        eventState="normal",
    )


def _application(point) -> Application:
    device_obj = build_device_object(Device(id=599001, name="Test Device", vendor_identifier=999))
    nc = LocalNotificationClassObject(
        objectIdentifier=("notification-class", 1),
        objectName="NC-1",
        notificationClass=1,
        priority=[100, 100, 100],
        ackRequired=[True, True, True],
        recipientList=build_recipient_list(None),
    )
    return Application.from_object_list([device_obj, nc, point])


def _binary_output(time_delay: int = 0):
    point = ValidatedBinaryOutputObjectIR(
        objectIdentifier=("binary-output", 1),
        objectName="BO-1",
        presentValue="inactive",
        polarity="normal",
        relinquishDefault="inactive",
        feedbackValue="inactive",
        **_alarm_kwargs(time_delay),
    )
    _application(point)
    return point


def _multistate_output(time_delay: int = 0):
    point = ValidatedMultiStateOutputObjectIR(
        objectIdentifier=("multi-state-output", 1),
        objectName="MSO-1",
        presentValue=1,
        numberOfStates=3,
        stateText=["One", "Two", "Three"],
        relinquishDefault=1,
        feedbackValue=1,
        **_alarm_kwargs(time_delay),
    )
    _application(point)
    return point


async def _settle() -> None:
    await asyncio.sleep(0)
    await asyncio.sleep(0)


def _typed(obj, value):
    element_class = obj._elements["presentValue"]
    return element_class(element_class.cast(value))


async def test_binary_output_goes_offnormal_when_feedback_differs():
    point = _binary_output()
    await _settle()
    assert point.eventState.attr == "normal"

    set_feedback_mode(point, "mismatch")
    await _settle()

    assert point.eventState.attr == "offnormal"
    assert str(point.feedbackValue) == "active"


async def test_binary_output_returns_to_normal_when_feedback_matches():
    point = _binary_output()
    set_feedback_mode(point, "mismatch")
    await _settle()

    set_feedback_mode(point, "follow")
    await _settle()

    assert point.eventState.attr == "normal"
    assert feedback_mode(point) == "follow"


async def test_time_delay_is_honoured(monkeypatch):
    # The delay is a loop timer; the test holds the timers itself and fires
    # one by hand, so no real time passes and no margin can be missed.
    loop = asyncio.get_running_loop()
    real_call_later = loop.call_later
    held = []

    def hold(delay, callback, *args):
        handle = real_call_later(3600, callback, *args)
        held.append((delay, handle, callback, args))
        return handle

    monkeypatch.setattr(loop, "call_later", hold)
    point = _binary_output(time_delay=1)
    set_feedback_mode(point, "mismatch")
    await _settle()
    assert [delay for delay, *_ in held] == [1]
    assert point.eventState.attr == "normal"

    set_feedback_mode(point, "follow")
    await _settle()
    assert held[0][1].cancelled()  # back in agreement before the delay ran out
    assert point.eventState.attr == "normal"

    set_feedback_mode(point, "mismatch")
    await _settle()
    assert [delay for delay, *_ in held] == [1, 1]
    assert point.eventState.attr == "normal"
    _, handle, callback, args = held[1]
    handle.cancel()
    callback(*args)
    await _settle()
    assert point.eventState.attr == "offnormal"


async def test_feedback_follows_present_value_after_a_slot_write():
    point = _binary_output()
    await point.write_property(PropertyIdentifier.presentValue, _typed(point, 1), priority=10)
    assert str(point.presentValue) == "active"
    assert str(point.feedbackValue) == "active"


async def test_mismatch_holds_across_a_command_change():
    point = _binary_output()
    set_feedback_mode(point, "mismatch")
    await _settle()

    await point.write_property(PropertyIdentifier.presentValue, _typed(point, 1), priority=10)

    assert str(point.presentValue) == "active"
    assert str(point.feedbackValue) == "inactive"
    await _settle()
    assert point.eventState.attr == "offnormal"


async def test_multistate_output_command_failure():
    point = _multistate_output()
    await _settle()

    set_feedback_mode(point, "mismatch")
    await _settle()
    assert point.eventState.attr == "offnormal"
    assert int(point.feedbackValue) == 2  # the lowest state that differs from Present_Value 1

    set_feedback_mode(point, "follow")
    await _settle()
    assert point.eventState.attr == "normal"
    assert int(point.feedbackValue) == int(point.presentValue)


async def test_multistate_mismatch_picks_a_state_other_than_the_command():
    point = _multistate_output()
    await point.write_property(PropertyIdentifier.presentValue, _typed(point, 2), priority=10)
    set_feedback_mode(point, "mismatch")
    assert int(point.feedbackValue) == 1


async def test_notification_carries_command_and_feedback_values():
    point = _binary_output()
    sent = []

    async def capture(parameters):
        sent.append(parameters)

    bacpypes3_compat.event_algorithm(point).send_notifications = capture
    await _settle()

    set_feedback_mode(point, "mismatch")
    await _settle()

    assert len(sent) == 1
    assert sent[0]["toState"] == EventState.offnormal
    values = sent[0]["eventValues"].commandFailure
    assert str(values.commandValue.cast_out(type(point.presentValue))) == "inactive"
    assert str(values.feedbackValue.cast_out(type(point.feedbackValue))) == "active"


async def test_the_alarming_output_uses_the_command_failure_algorithm():
    assert isinstance(bacpypes3_compat.event_algorithm(_binary_output()), CommandFailureAlgorithm)
    assert isinstance(bacpypes3_compat.event_algorithm(_multistate_output()), CommandFailureAlgorithm)


async def test_feedback_is_not_writable_by_a_client():
    point = _binary_output()
    with pytest.raises(PropertyError) as exc:
        await point.write_property(PropertyIdentifier.feedbackValue, _typed(point, 1))
    assert exc.value.errorCode == "writeAccessDenied"
