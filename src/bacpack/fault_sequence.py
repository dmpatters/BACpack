"""Fault sequences: the saved step list a device process plays on one point.

Pure rules, no I/O. `check_shape` says whether a saved sequence is well
formed (what `object_config.check_object` enforces on every save path);
the fit rules and the values a step picks are further down.
"""
from __future__ import annotations

import math
from typing import Any, Literal, NamedTuple, Optional, TypeGuard

from .models import COMMAND_FAILURE_TYPES

STATES = ("normal", "high-alarm", "low-alarm", "alarm", "fault", "value")
TARGETS = ("local", "controller")

MAX_STEPS = 100
MIN_SECONDS = 1
MAX_SECONDS = 86400
MAX_OFFSET_SECONDS = 86400

SEQUENCE_TYPES = frozenset({
    "analog-input", "analog-output", "analog-value",
    "binary-input", "binary-output", "binary-value",
    "multi-state-input", "multi-state-output", "multi-state-value",
})

_TOP_KEYS = frozenset({"loop", "start_offset_s", "target", "steps"})
_STEP_KEYS = frozenset({"state", "seconds", "reliability", "value"})

# A fault step's Reliability reasons by value family. A reason for a type
# the point doesn't have (over-range on a binary point) names a fault that
# point can't report.
_COMMON_RELIABILITY = (
    "no-sensor", "open-loop", "shorted-loop", "unreliable-other", "process-error",
    "communication-failure", "configuration-error",
)
_ANALOG_RELIABILITY = ("no-sensor", "over-range", "under-range", *_COMMON_RELIABILITY[1:])
_MULTISTATE_RELIABILITY = (*_COMMON_RELIABILITY, "multi-state-fault")
ALL_RELIABILITY = tuple(dict.fromkeys((*_ANALOG_RELIABILITY, *_MULTISTATE_RELIABILITY)))


def reliability_names(object_type: str) -> tuple[str, ...]:
    if object_type.startswith("analog-"):
        return _ANALOG_RELIABILITY
    if object_type.startswith("multi-state-"):
        return _MULTISTATE_RELIABILITY
    return _COMMON_RELIABILITY


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_text_or_finite(value: Any) -> bool:
    if not isinstance(value, (int, float)):
        return isinstance(value, str)
    try:
        return math.isfinite(value)
    except OverflowError:  # an integer too large for a float
        return False


def normalize(seq: dict) -> dict:
    """The sequence with every top-level key present."""
    return {
        "loop": seq.get("loop", False),
        "start_offset_s": seq.get("start_offset_s", 0),
        "target": seq.get("target", "local"),
        "steps": [dict(step) for step in seq.get("steps", [])],
    }


def check_shape(seq: object) -> None:
    """ValueError naming the first problem with a saved sequence's shape."""
    if not isinstance(seq, dict):
        raise ValueError("fault_sequence must be an object")
    unknown = sorted(set(seq) - _TOP_KEYS)
    if unknown:
        raise ValueError(f"fault_sequence: unknown key {unknown[0]!r}")
    if "loop" in seq and not isinstance(seq["loop"], bool):
        raise ValueError("fault_sequence: loop must be true or false")
    offset = seq.get("start_offset_s", 0)
    if not _is_int(offset) or not 0 <= offset <= MAX_OFFSET_SECONDS:
        raise ValueError(f"fault_sequence: start_offset_s must be a whole number 0-{MAX_OFFSET_SECONDS}")
    if seq.get("target", "local") not in TARGETS:
        raise ValueError(f"fault_sequence: target must be one of {', '.join(TARGETS)}")
    steps = seq.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("fault_sequence: a sequence needs at least one step")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"fault_sequence: at most {MAX_STEPS} steps")
    for number, step in enumerate(steps, start=1):
        _check_step(number, step)


def _check_step(number: int, step: object) -> None:
    where = f"fault_sequence step {number}"
    if not isinstance(step, dict):
        raise ValueError(f"{where}: a step must be an object")
    unknown = sorted(set(step) - _STEP_KEYS)
    if unknown:
        raise ValueError(f"{where}: unknown key {unknown[0]!r}")
    state = step.get("state")
    if state not in STATES:
        raise ValueError(f"{where}: state must be one of {', '.join(STATES)}")
    seconds = step.get("seconds")
    if not _is_int(seconds) or not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise ValueError(f"{where}: seconds must be a whole number {MIN_SECONDS}-{MAX_SECONDS}")
    if state == "fault":
        if step.get("reliability") not in ALL_RELIABILITY:
            raise ValueError(f"{where}: a fault step needs a reliability from {', '.join(ALL_RELIABILITY)}")
    elif "reliability" in step:
        raise ValueError(f"{where}: only a fault step takes a reliability")
    if state == "value":
        if "value" not in step or step["value"] is None:
            raise ValueError(f"{where}: a value step needs a value")
        if not _is_text_or_finite(step["value"]):
            raise ValueError(f"{where}: a value step's value must be a finite number or text")
    elif state == "alarm":
        if "value" in step and (not _is_int(step["value"]) or step["value"] < 1):
            raise ValueError(f"{where}: an alarm step's value is a state number, 1 or more")
    elif "value" in step:
        raise ValueError(f"{where}: only a value step (or a multi-state alarm step) takes a value")


# --- Fit: does the sequence suit this point? ---------------------------------------
# Checked where a sequence is set. A later change to the point (alarming
# turned off, a limit disabled) never refuses a save: the steps that no
# longer fit run as normal steps and `misfits` says why.

_ANALOG = "analog"
_BINARY = "binary"
_MULTISTATE = "multi-state"


def _family(object_type: str) -> str:
    if object_type.startswith("analog-"):
        return _ANALOG
    if object_type.startswith("binary-"):
        return _BINARY
    return _MULTISTATE


def _limit_enabled(row: dict, side: str) -> bool:
    """Whether the `high` or `low` limit is set and enabled."""
    limit = row.get(f"alarm_{side}_limit")
    if limit is None:
        return False
    enable = row.get("alarm_limit_enable")
    if enable is None or len(enable) != 2:
        return True
    return bool(enable[1] if side == "high" else enable[0])


def _binary_word(value: Any) -> Optional[str]:
    if isinstance(value, bool):
        return "active" if value else "inactive"
    if isinstance(value, int) and value in (0, 1):
        return "active" if value else "inactive"
    if isinstance(value, str) and value.lower() in ("active", "inactive"):
        return value.lower()
    return None


def _value_problem(object_type: str, row: dict, value: Any) -> Optional[str]:
    family = _family(object_type)
    if family == _ANALOG:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return "an analog point's value must be a finite number"
    elif family == _BINARY:
        if _binary_word(value) is None:
            return "a binary point's value must be active or inactive"
    else:
        states = len(row.get("state_text") or [])
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= states:
            return f"a multi-state point's value must be a state number 1-{states}"
    return None


def _alarm_values(row: dict) -> list:
    return [int(v) for v in row.get("alarm_values") or []]


def _fit_problem(object_type: str, row: dict, step: dict) -> Optional[str]:
    """Why `step` doesn't suit the point's config, or None. Not about timing."""
    state = step["state"]
    family = _family(object_type)
    if state in ("high-alarm", "low-alarm"):
        if family != _ANALOG:
            return f"{state} is for analog points"
        if not row.get("alarming_enabled"):
            return f"{state} needs alarming turned on"
        side = "high" if state == "high-alarm" else "low"
        if not _limit_enabled(row, side):
            return f"{state} needs the {side} limit set and enabled"
    elif state == "alarm":
        if family == _ANALOG:
            return "alarm is for binary and multi-state points"
        if not row.get("alarming_enabled"):
            return "alarm needs alarming turned on"
        if object_type in COMMAND_FAILURE_TYPES:
            if "value" in step:
                return "an output's alarm step takes no value"
        elif family == _BINARY:
            if "value" in step:
                return "a binary alarm step takes no value"
            if row.get("alarm_value") is None:
                return "alarm needs an alarm value"
        else:
            values = _alarm_values(row)
            if "value" in step:
                if step["value"] not in values:
                    return f"alarm value {step['value']} isn't one of the point's alarm values"
            elif not values:
                return "alarm needs at least one alarm value"
    elif state == "fault":
        if step.get("reliability") not in reliability_names(object_type):
            return f"{step.get('reliability')} isn't a fault this point type can report"
    elif state == "value":
        return _value_problem(object_type, row, step.get("value"))
    return None


def check_fit(object_type: str, row: dict, seq: dict) -> None:
    """ValueError "step N: ..." naming the first reason the sequence doesn't
    suit the point; the shape is assumed good (check_shape)."""
    if object_type not in SEQUENCE_TYPES:
        raise ValueError(f"{object_type} has no fault sequence")
    for number, step in enumerate(seq["steps"], start=1):
        problem = _fit_problem(object_type, row, step)
        if problem is not None:
            raise ValueError(f"step {number}: {problem}")


def _step_problem(object_type: str, row: dict, step: dict) -> Optional[str]:
    problem = _fit_problem(object_type, row, step)
    if problem is None and step["state"] in ("high-alarm", "low-alarm", "alarm"):
        if row.get("alarm_event_detection_enable") is False:
            return "Event_Detection_Enable is off, so no alarm is raised"
        delay = row.get("alarm_time_delay") or 0
        if step["seconds"] <= delay:
            return f"the step is {step['seconds']} s, not longer than the time delay ({delay} s), so no alarm is raised"
    return problem


def misfits(object_type: str, row: dict, seq: dict, *, has_proxy: bool = True) -> list[str]:
    """One message per step of a saved sequence that will run as a normal
    step or do nothing, plus a limits warning and, for a sequence that sends
    to the controller from a point with no proxy mapping, why it won't."""
    if object_type not in SEQUENCE_TYPES:
        return [f"{object_type} has no fault sequence, so this one is dormant"]
    messages = []
    if seq.get("target") == "controller" and not has_proxy:
        messages.append("send to controller needs a proxy mapping; running as local only")
    for number, step in enumerate(seq["steps"], start=1):
        problem = _step_problem(object_type, row, step)
        if problem is not None:
            messages.append(f"step {number}: {problem}; it runs as a normal step")
    if _family(object_type) == _ANALOG and _limit_enabled(row, "high") and _limit_enabled(row, "low"):
        deadband = row.get("alarm_deadband") or 0.0
        if row["alarm_high_limit"] - row["alarm_low_limit"] <= 2 * deadband:
            messages.append("limits too close: normal is inside the deadband")
    return messages


# --- The values a step picks -----------------------------------------------------


class StepEffect(NamedTuple):
    """What entering a step does. `reliability` is a kebab name, and
    "no-fault-detected" when the step clears one; `feedback` is an output's
    Feedback_Value mode; `set_value` says whether `value` is written."""

    reliability: Optional[str]
    value: Any
    set_value: bool
    feedback: Optional[Literal["follow", "mismatch"]]


def _margin(row: dict, limit: float) -> float:
    return (row.get("alarm_deadband") or 0.0) + max(1.0, abs(limit) * 0.05)


def _enabled_limit(row: dict, side: str) -> Optional[float]:
    return float(row[f"alarm_{side}_limit"]) if _limit_enabled(row, side) else None


def _analog_value(row: dict, state: str, start_value: Any) -> float:
    high, low = _enabled_limit(row, "high"), _enabled_limit(row, "low")
    if state == "high-alarm" and high is not None:
        return high + _margin(row, high)
    if state == "low-alarm" and low is not None:
        return low - _margin(row, low)
    if high is not None and low is not None:
        return (high + low) / 2
    if high is not None:
        return high - _margin(row, high)
    if low is not None:
        return low + _margin(row, low)
    return 0.0 if start_value is None else float(start_value)


def plan_step(object_type: str, row: dict, step: dict, *, start_value: Any) -> StepEffect:
    """The effect of entering `step` on the point as configured now. A step
    that no longer fits is planned as a normal step."""
    state = step["state"]
    if state != "fault" and _step_problem(object_type, row, step) is not None:
        state = "normal"
    family = _family(object_type)
    output = object_type in COMMAND_FAILURE_TYPES
    if state == "fault":
        return StepEffect(step["reliability"], None, False, None)
    clear = "no-fault-detected"
    if state == "value":
        value = step["value"]
        if family == _ANALOG:
            value = float(value)
        elif family == _BINARY:
            value = _binary_word(value)
        return StepEffect(clear, value, True, "follow" if output else None)
    if output:
        return StepEffect(clear, None, False, "mismatch" if state == "alarm" else "follow")
    if family == _ANALOG:
        return StepEffect(clear, _analog_value(row, state, start_value), True, None)
    alarming = state == "alarm"
    if family == _BINARY:
        alarm_word = "active" if row.get("alarm_value") else "inactive"
        other = "inactive" if alarm_word == "active" else "active"
        return StepEffect(clear, alarm_word if alarming else other, True, None)
    values = _alarm_values(row)
    if alarming:
        return StepEffect(clear, step.get("value", values[0]), True, None)
    states = len(row.get("state_text") or [])
    normal = next((n for n in range(1, states + 1) if n not in values), 1)
    return StepEffect(clear, normal, True, None)


def position(steps: list, elapsed: float, *, loop: bool) -> Optional[tuple[int, float]]:
    """(index of the step playing, seconds into it) `elapsed` seconds after
    the start; None once a sequence that doesn't loop has ended."""
    total = sum(step["seconds"] for step in steps)
    if loop:
        elapsed %= total
    elif elapsed >= total:
        return None
    for index, step in enumerate(steps):
        if elapsed < step["seconds"]:
            return index, elapsed
        elapsed -= step["seconds"]
    return len(steps) - 1, float(steps[-1]["seconds"])  # float rounding at the very end
