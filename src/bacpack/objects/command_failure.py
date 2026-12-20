"""Command-failure alarming for Binary and Multi-state Output (ASHRAE 135
13.3.4): off-normal while Feedback_Value differs from Present_Value.

bacpypes3 0.0.106 declares the algorithm but its execute() raises
NotImplementedError, so the algorithm and the Feedback_Value behaviour live
here. Feedback_Value is not saved and not writable by a client: it follows
Present_Value (a working actuator), except while an exerciser holds it in
"mismatch".
"""

from __future__ import annotations

from typing import Literal

from bacpypes3.basetypes import (
    EventState,
    NotificationParameters,
    NotificationParametersCommandFailure,
)
from bacpypes3.constructeddata import Any
from bacpypes3.local.event import CommandFailureEventAlgorithm

from .. import bacpypes3_compat

FeedbackMode = Literal["follow", "mismatch"]


class CommandFailureAlgorithm(CommandFailureEventAlgorithm):
    def execute(self):
        # The time delay and its cancellation are state_transition's.
        state = bacpypes3_compat.current_state(self)
        if state == EventState.normal and self.pFeedbackValue != self.pMonitoredValue:
            self.state_transition(EventState.offnormal)  # pyright: ignore[reportArgumentType]  # bacpypes3 types its enum members as int
            return
        if state == EventState.offnormal and self.pFeedbackValue == self.pMonitoredValue:
            self.state_transition(EventState.normal)  # pyright: ignore[reportArgumentType]  # bacpypes3 types its enum members as int
            return
        self.state_transition(None)

    def event_notification_parameters(self) -> NotificationParameters:
        return NotificationParameters(  # pyright: ignore[reportReturnType]  # a Choice's constructor is typed as Sequence
            commandFailure=NotificationParametersCommandFailure(
                commandValue=Any(self.pMonitoredValue),
                statusFlags=self.pStatusFlags,
                feedbackValue=Any(self.pFeedbackValue),
            ),
        )


def opposite_state(obj):
    """A Feedback_Value that differs from Present_Value: the other binary
    state, or the lowest multi-state number that isn't the command. A
    one-state output has no other state to name, so it matches."""
    present = obj.presentValue
    if str(obj.objectIdentifier[0]) == "binary-output":
        return "inactive" if str(present) == "active" else "active"
    for state in range(1, int(obj.numberOfStates) + 1):
        if state != int(present):
            return state
    return int(present)


class FeedbackTracksCommand:
    """Keeps Feedback_Value at Present_Value (or off it, in "mismatch") on
    every Present_Value change. An alarming output calls
    `_track_feedback` once after construction."""

    _feedback_mode: FeedbackMode = "follow"

    def _track_feedback(self) -> None:
        bacpypes3_compat.property_monitors(self, "presentValue").append(self._present_value_changed_feedback)

    def _present_value_changed_feedback(self, old_value, new_value) -> None:
        self._apply_feedback()

    def _apply_feedback(self) -> None:
        self.feedbackValue = opposite_state(self) if self._feedback_mode == "mismatch" else self.presentValue  # pyright: ignore[reportAttributeAccessIssue]  # mixin: the output class has them


def set_feedback_mode(obj, mode: FeedbackMode) -> None:
    obj._feedback_mode = mode
    obj._apply_feedback()


def feedback_mode(obj) -> FeedbackMode:
    return getattr(obj, "_feedback_mode", "follow")
