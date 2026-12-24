"""fault_sequence: the shape rules, the fit rules and the values a step picks."""
from __future__ import annotations

import copy

import pytest

from bacpack import fault_sequence
from bacpack.choices import canonicalize_object_fields


def _sequence(**changes) -> dict:
    seq = {
        "loop": True,
        "start_offset_s": 0,
        "target": "local",
        "steps": [
            {"state": "normal", "seconds": 60},
            {"state": "high-alarm", "seconds": 30},
            {"state": "fault", "reliability": "communication-failure", "seconds": 20},
            {"state": "value", "value": 104.5, "seconds": 10},
        ],
    }
    seq.update(changes)
    return seq


def test_a_complete_sequence_passes_shape():
    fault_sequence.check_shape(_sequence())


def test_a_minimal_sequence_passes_shape():
    fault_sequence.check_shape({"steps": [{"state": "normal", "seconds": 1}]})


def _with_step(**step) -> dict:
    return _sequence(steps=[{"state": "normal", "seconds": 5, **step}])


@pytest.mark.parametrize(
    "seq, message",
    [
        (_sequence(color="red"), "unknown key 'color'"),
        (_with_step(volume=3), "unknown key 'volume'"),
        (_with_step(seconds=True), "seconds must be a whole number"),
        (_with_step(seconds=0), "seconds must be a whole number"),
        (_with_step(seconds=86401), "seconds must be a whole number"),
        (_sequence(steps=[{"state": "normal", "seconds": 1}] * 101), "at most 100 steps"),
        (_sequence(steps=[]), "at least one step"),
        (_with_step(state="sideways"), "state must be one of"),
        (_with_step(state="fault"), "needs a reliability"),
        (_with_step(state="fault", reliability="no-fault-detected"), "needs a reliability"),
        (_with_step(reliability="no-sensor"), "only a fault step takes a reliability"),
        (_with_step(state="value"), "needs a value"),
        (_sequence(target="both"), "target must be one of"),
        (_sequence(loop="yes"), "loop must be true or false"),
        ({}, "at least one step"),
        ("seq", "must be an object"),
        (_sequence(start_offset_s=-1), "start_offset_s"),
        (_sequence(start_offset_s=True), "start_offset_s"),
        (_with_step(value=3), "only a value step"),
        (_with_step(state="alarm", value=0), "state number"),
    ],
)
def test_shape_refuses(seq, message):
    with pytest.raises(ValueError, match=message):
        fault_sequence.check_shape(seq)


def test_normalize_fills_defaults():
    normalized = fault_sequence.normalize({"steps": [{"state": "normal", "seconds": 5}]})
    assert normalized == {
        "loop": False,
        "start_offset_s": 0,
        "target": "local",
        "steps": [{"state": "normal", "seconds": 5}],
    }


def test_normalize_does_not_change_its_argument():
    seq = _sequence()
    before = copy.deepcopy(seq)
    fault_sequence.normalize(seq)
    assert seq == before


def test_canonicalize_accepts_any_case():
    row = {
        "object_type": "analog-value",
        "fault_sequence": {
            "target": "LOCAL",
            "steps": [
                {"state": "High-Alarm", "seconds": 5},
                {"state": "FAULT", "reliability": "Communication_Failure", "seconds": 5},
            ],
        },
    }
    steps = canonicalize_object_fields(row)["fault_sequence"]["steps"]
    assert canonicalize_object_fields(row)["fault_sequence"]["target"] == "local"
    assert steps[0]["state"] == "high-alarm"
    assert steps[1] == {"state": "fault", "reliability": "communication-failure", "seconds": 5}


def test_canonicalize_leaves_a_malformed_sequence_for_the_shape_check():
    assert canonicalize_object_fields({"fault_sequence": "nope"})["fault_sequence"] == "nope"
    row = {"fault_sequence": {"steps": ["x", {"state": "Normal", "seconds": 1}]}}
    assert canonicalize_object_fields(row)["fault_sequence"]["steps"] == ["x", {"state": "normal", "seconds": 1}]


def test_reliability_lists_follow_the_value_family():
    assert "over-range" in fault_sequence.reliability_names("analog-input")
    assert "over-range" not in fault_sequence.reliability_names("binary-input")
    assert "multi-state-fault" in fault_sequence.reliability_names("multi-state-value")
    assert "multi-state-fault" not in fault_sequence.reliability_names("binary-value")
    for object_type in fault_sequence.SEQUENCE_TYPES:
        assert "no-fault-detected" not in fault_sequence.reliability_names(object_type)


# --- Fit, misfits, picked values and position -----------------------------------


def _analog_row(**changes) -> dict:
    row = {
        "alarming_enabled": True, "alarm_high_limit": 80.0, "alarm_low_limit": 10.0, "alarm_deadband": 0.0,
        "alarm_limit_enable": None, "alarm_time_delay": 0, "alarm_event_detection_enable": True,
    }
    row.update(changes)
    return row


def _plan(object_type, row, state, start_value=None, **step):
    return fault_sequence.plan_step(object_type, row, {"state": state, "seconds": 60, **step}, start_value=start_value)


def test_analog_normal_is_the_midpoint():
    row = _analog_row(alarm_high_limit=30.0, alarm_low_limit=10.0, alarm_deadband=2.0)
    assert _plan("analog-input", row, "normal").value == 20.0


def test_analog_normal_with_only_a_high_limit():
    row = _analog_row(alarm_high_limit=100.0, alarm_low_limit=None, alarm_deadband=2.0)
    assert _plan("analog-input", row, "normal").value == 93.0


def test_analog_normal_with_only_a_low_limit():
    row = _analog_row(alarm_high_limit=None, alarm_low_limit=0.0, alarm_deadband=0.0)
    assert _plan("analog-input", row, "normal").value == 1.0


def test_analog_normal_ignores_a_limit_that_is_set_but_disabled():
    row = _analog_row(alarm_high_limit=100.0, alarm_low_limit=0.0, alarm_limit_enable=[False, True], alarm_deadband=0.0)
    assert _plan("analog-input", row, "normal").value == 95.0


def test_analog_normal_with_no_limits_is_the_start_value():
    row = _analog_row(alarm_high_limit=None, alarm_low_limit=None)
    assert _plan("analog-input", row, "normal", start_value=42.5).value == 42.5


def test_high_alarm_clears_the_deadband():
    row = _analog_row(alarm_high_limit=80.0, alarm_deadband=5.0)
    assert _plan("analog-input", row, "high-alarm").value == 89.0


def test_low_alarm_below_the_low_limit():
    row = _analog_row(alarm_low_limit=10.0, alarm_deadband=1.0)
    assert _plan("analog-input", row, "low-alarm").value == 8.0


def test_every_step_but_a_fault_clears_reliability():
    row = _analog_row()
    for state in ("normal", "high-alarm", "low-alarm"):
        assert _plan("analog-value", row, state).reliability == "no-fault-detected"
    assert _plan("analog-value", row, "value", value=3).reliability == "no-fault-detected"


def test_a_fault_changes_only_reliability():
    effect = _plan("analog-input", _analog_row(), "fault", reliability="over-range")
    assert effect == fault_sequence.StepEffect("over-range", None, False, None)


def test_binary_alarm_and_normal():
    on = {"alarming_enabled": True, "alarm_value": True}
    off = {"alarming_enabled": True, "alarm_value": False}
    assert _plan("binary-input", on, "alarm").value == "active"
    assert _plan("binary-input", on, "normal").value == "inactive"
    assert _plan("binary-value", off, "alarm").value == "inactive"
    assert _plan("binary-value", off, "normal").value == "active"


def test_multistate_alarm_defaults_to_the_first_alarm_value():
    row = {"alarming_enabled": True, "alarm_values": [2, 3], "state_text": ["a", "b", "c"]}
    assert _plan("multi-state-input", row, "alarm").value == 2
    assert _plan("multi-state-input", row, "alarm", value=3).value == 3


def test_multistate_normal_is_the_first_state_outside_the_alarm_values():
    row = {"alarming_enabled": True, "alarm_values": [1, 2], "state_text": ["a", "b", "c"]}
    assert _plan("multi-state-value", row, "normal").value == 3


def test_output_alarm_is_a_feedback_mismatch_and_writes_no_value():
    row = {"alarming_enabled": True, "state_text": ["a", "b"]}
    effect = _plan("binary-output", row, "alarm")
    assert effect == fault_sequence.StepEffect("no-fault-detected", None, False, "mismatch")
    assert _plan("multi-state-output", row, "alarm").feedback == "mismatch"


def test_output_normal_follows():
    effect = _plan("binary-output", {"alarming_enabled": True}, "normal")
    assert effect == fault_sequence.StepEffect("no-fault-detected", None, False, "follow")


def test_an_exact_value_is_planned_as_given_in_the_points_type():
    assert _plan("analog-value", _analog_row(), "value", value=7).value == 7.0
    assert isinstance(_plan("analog-value", _analog_row(), "value", value=7).value, float)
    assert _plan("binary-value", {}, "value", value=1).value == "active"
    assert _plan("binary-value", {}, "value", value="Inactive").value == "inactive"
    assert _plan("multi-state-value", {"state_text": ["a", "b"]}, "value", value=2).value == 2
    assert _plan("multi-state-value", {"state_text": ["a", "b"]}, "value", value=2).set_value is True


def _multistate_row(**changes) -> dict:
    return {"alarming_enabled": True, "alarm_values": [2, 3], "state_text": ["a", "b", "c"], **changes}


@pytest.mark.parametrize(
    "object_type, row, step, message",
    [
        ("analog-input", _analog_row(alarming_enabled=False), {"state": "high-alarm"}, "needs alarming turned on"),
        ("analog-input", _analog_row(alarm_limit_enable=[True, False]), {"state": "high-alarm"}, "high limit"),
        ("analog-input", _analog_row(alarm_high_limit=None), {"state": "high-alarm"}, "high limit"),
        ("analog-input", _analog_row(alarm_limit_enable=[False, True]), {"state": "low-alarm"}, "low limit"),
        ("binary-input", {"alarming_enabled": True, "alarm_value": True}, {"state": "high-alarm"}, "analog points"),
        ("analog-input", _analog_row(), {"state": "alarm"}, "binary and multi-state"),
        ("multi-state-input", _multistate_row(), {"state": "alarm", "value": 5}, "isn't one of"),
        ("multi-state-input", _multistate_row(alarm_values=[]), {"state": "alarm"}, "at least one alarm value"),
        ("binary-input", {"alarming_enabled": True, "alarm_value": True}, {"state": "value", "value": 7.5}, "active or inactive"),
        ("multi-state-input", _multistate_row(), {"state": "value", "value": 9}, "state number 1-3"),
        ("analog-input", _analog_row(), {"state": "value", "value": "active"}, "finite number"),
        ("analog-input", _analog_row(), {"state": "value", "value": float("inf")}, "finite number"),
        ("binary-input", {}, {"state": "fault", "reliability": "over-range"}, "type can report"),
        ("binary-output", {"alarming_enabled": False}, {"state": "alarm"}, "needs alarming turned on"),
    ],
)
def test_fit_refuses_(object_type, row, step, message):
    seq = {"steps": [{"state": "normal", "seconds": 5}, {"seconds": 30, **step}]}
    with pytest.raises(ValueError, match=f"step 2: .*{message}"):
        fault_sequence.check_fit(object_type, row, seq)


def test_fit_refuses_a_type_outside_the_nine():
    with pytest.raises(ValueError, match="schedule has no fault sequence"):
        fault_sequence.check_fit("schedule", {}, {"steps": [{"state": "normal", "seconds": 5}]})


def test_fit_accepts_a_sequence_that_suits_the_point():
    seq = {"steps": [{"state": "normal", "seconds": 5}, {"state": "high-alarm", "seconds": 30}, {"state": "value", "value": 3, "seconds": 5}]}
    fault_sequence.check_fit("analog-input", _analog_row(), seq)
    fault_sequence.check_fit("multi-state-input", _multistate_row(), {"steps": [{"state": "alarm", "value": 3, "seconds": 9}]})
    fault_sequence.check_fit("binary-output", {"alarming_enabled": True}, {"steps": [{"state": "alarm", "seconds": 9}]})


def test_misfits_list_a_step_not_longer_than_the_time_delay():
    seq = {"steps": [{"state": "normal", "seconds": 5}, {"state": "high-alarm", "seconds": 10}]}
    messages = fault_sequence.misfits("analog-input", _analog_row(alarm_time_delay=10), seq)
    assert len(messages) == 1 and "step 2" in messages[0] and "time delay" in messages[0]


def test_misfits_name_event_detection_off():
    seq = {"steps": [{"state": "high-alarm", "seconds": 30}]}
    messages = fault_sequence.misfits("analog-input", _analog_row(alarm_event_detection_enable=False), seq)
    assert len(messages) == 1 and "Event_Detection_Enable" in messages[0]


def test_misfits_name_alarming_off_after_the_fact():
    seq = {"steps": [{"state": "alarm", "seconds": 30}]}
    messages = fault_sequence.misfits("binary-input", {"alarming_enabled": False, "alarm_value": True}, seq)
    assert len(messages) == 1 and "alarming" in messages[0]


def test_misfits_name_limits_too_close():
    row = _analog_row(alarm_high_limit=12.0, alarm_low_limit=10.0, alarm_deadband=2.0)
    assert fault_sequence.misfits("analog-input", row, {"steps": [{"state": "normal", "seconds": 5}]}) == [
        "limits too close: normal is inside the deadband"
    ]


def test_misfits_are_empty_for_a_sequence_that_fits():
    seq = {"steps": [{"state": "normal", "seconds": 5}, {"state": "high-alarm", "seconds": 30}]}
    assert fault_sequence.misfits("analog-input", _analog_row(), seq) == []


def test_a_misfit_step_is_planned_as_normal():
    row = _analog_row(alarming_enabled=False)
    assert _plan("analog-input", row, "high-alarm").value == _plan("analog-input", row, "normal").value == 45.0


def test_a_step_not_longer_than_the_time_delay_is_planned_as_normal():
    row = _analog_row(alarm_time_delay=60)
    assert _plan("analog-input", row, "high-alarm").value == 45.0


def test_a_dormant_type_reports_one_misfit():
    messages = fault_sequence.misfits("schedule", {}, {"steps": [{"state": "normal", "seconds": 5}]})
    assert len(messages) == 1 and "dormant" in messages[0]


_STEPS = [{"state": "normal", "seconds": 60}, {"state": "high-alarm", "seconds": 30}, {"state": "normal", "seconds": 30}]


def test_position_loops_by_modulo():
    assert fault_sequence.position(_STEPS, 185.0, loop=True) == (1, 5.0)  # 120 s per cycle
    assert fault_sequence.position(_STEPS, 120.0 * 1000 + 65.0, loop=True) == (1, 5.0)


def test_position_is_none_after_a_non_looping_end():
    assert fault_sequence.position(_STEPS, 119.9, loop=False) == (2, pytest.approx(29.9))
    assert fault_sequence.position(_STEPS, 120.0, loop=False) is None
    assert fault_sequence.position(_STEPS, 500.0, loop=False) is None


def test_position_at_a_boundary_is_the_next_step():
    assert fault_sequence.position(_STEPS, 60.0, loop=False) == (1, 0.0)
    assert fault_sequence.position(_STEPS, 90.0, loop=True) == (2, 0.0)
    assert fault_sequence.position(_STEPS, 0.0, loop=True) == (0, 0.0)


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 10**400, [1], {"a": 1}], ids=str)
def test_shape_refuses_a_value_that_is_no_number_or_text(value):
    with pytest.raises(ValueError, match="value step's value must be"):
        fault_sequence.check_shape(_with_step(state="value", value=value))


@pytest.mark.parametrize("value", ["active", True, 0, -2.5])
def test_shape_takes_a_value_of_text_or_a_finite_number(value):
    fault_sequence.check_shape(_with_step(state="value", value=value))
