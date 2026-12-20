import { describe, expect, it } from "vitest";
import type { FaultSequence, FaultSequenceStatus } from "../api/types";
import {
  chatteringPreset,
  cleanupsDroppedText,
  countOwingCleanup,
  cycleSeconds,
  defaultSequence,
  describeStep,
  reliabilityOptions,
  slotWarning,
  stateOptions,
  statusLine,
  validateSequence,
} from "./faultSequence";

const values = (options: { value: string }[]) => options.map((o) => o.value);
const labels = (options: { label: string }[]) => options.map((o) => o.label);

const STATUS: FaultSequenceStatus = {
  running: false,
  dormant: false,
  step: null,
  step_started_at: null,
  step_elapsed_s: null,
  stopped_reason: null,
  waiting: null,
  last_refused: null,
  cleanup_pending: false,
  misfits: [],
  warnings: [],
  proxy: false,
  proxy_address: null,
  proxy_point: null,
};

const seq = (steps: FaultSequence["steps"], extra: Partial<FaultSequence> = {}): FaultSequence => ({
  ...defaultSequence(),
  steps,
  ...extra,
});

describe("stateOptions", () => {
  it("gives analog high and low alarm", () => {
    for (const type of ["analog-input", "analog-output", "analog-value"]) {
      expect(labels(stateOptions(type))).toEqual(["Normal", "High alarm", "Low alarm", "Fault", "Exact value"]);
    }
    expect(values(stateOptions("analog-value"))).toEqual(["normal", "high-alarm", "low-alarm", "fault", "value"]);
  });

  it("gives binary and multi-state inputs and values one alarm", () => {
    for (const type of ["binary-input", "binary-value", "multi-state-input", "multi-state-value"]) {
      expect(labels(stateOptions(type))).toEqual(["Normal", "Alarm", "Fault", "Exact value"]);
    }
  });

  it("outputs label Alarm as command failure", () => {
    for (const type of ["binary-output", "multi-state-output"]) {
      expect(labels(stateOptions(type))).toEqual(["Normal", "Alarm (command failure)", "Fault", "Exact value"]);
      expect(values(stateOptions(type))).toContain("alarm");
    }
  });

  it("offers nothing for a type without sequences", () => {
    expect(stateOptions("schedule")).toEqual([]);
  });
});

describe("reliabilityOptions", () => {
  it("offers over and under range only on analog points", () => {
    expect(values(reliabilityOptions("analog-input"))).toContain("over-range");
    expect(values(reliabilityOptions("binary-input"))).not.toContain("over-range");
    expect(values(reliabilityOptions("multi-state-value"))).not.toContain("under-range");
  });

  it("offers multi-state fault only on multi-state points", () => {
    expect(values(reliabilityOptions("multi-state-input"))).toContain("multi-state-fault");
    expect(values(reliabilityOptions("analog-input"))).not.toContain("multi-state-fault");
  });

  it("labels a reason in words", () => {
    expect(reliabilityOptions("analog-input")[0]).toEqual({ value: "no-sensor", label: "No sensor" });
  });
});

describe("presets", () => {
  it("defaultSequence is one normal 60 s step, local, no loop", () => {
    expect(defaultSequence()).toEqual({
      loop: false,
      start_offset_s: 0,
      target: "local",
      steps: [{ state: "normal", seconds: 60 }],
    });
  });

  it("chatteringPreset is alarm 5 s, normal 5 s, loop", () => {
    expect(chatteringPreset()).toEqual({
      loop: true,
      start_offset_s: 0,
      target: "local",
      steps: [
        { state: "alarm", seconds: 5 },
        { state: "normal", seconds: 5 },
      ],
    });
  });

  it("each call returns a fresh object", () => {
    expect(defaultSequence()).not.toBe(defaultSequence());
    expect(defaultSequence().steps).not.toBe(defaultSequence().steps);
  });
});

describe("validateSequence", () => {
  it("accepts the default and the chattering preset", () => {
    expect(validateSequence(defaultSequence(), "analog-value")).toEqual([]);
    expect(validateSequence(chatteringPreset(), "binary-input")).toEqual([]);
  });

  it("names an empty list", () => {
    expect(validateSequence(seq([]), "analog-value")).toEqual(["Add at least one step."]);
  });

  it("refuses more than 100 steps", () => {
    const steps = Array.from({ length: 101 }, () => ({ state: "normal" as const, seconds: 1 }));
    expect(validateSequence(seq(steps), "analog-value")).toEqual(["A sequence has at most 100 steps."]);
  });

  it("refuses seconds 0 and 86401", () => {
    const problems = validateSequence(
      seq([
        { state: "normal", seconds: 0 },
        { state: "normal", seconds: 1 },
        { state: "normal", seconds: 86400 },
        { state: "normal", seconds: 86401 },
      ]),
      "analog-value"
    );
    expect(problems).toEqual([
      "Step 1: seconds must be a whole number 1-86400.",
      "Step 4: seconds must be a whole number 1-86400.",
    ]);
  });

  it("refuses fractional seconds", () => {
    expect(validateSequence(seq([{ state: "normal", seconds: 1.5 }]), "analog-value")).toHaveLength(1);
  });

  it("refuses a start offset outside 0-86400", () => {
    expect(validateSequence(seq([{ state: "normal", seconds: 5 }], { start_offset_s: -1 }), "analog-value")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "normal", seconds: 5 }], { start_offset_s: 86401 }), "analog-value")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "normal", seconds: 5 }], { start_offset_s: 86400 }), "analog-value")).toEqual([]);
  });

  it("needs a reliability on a fault step", () => {
    const problems = validateSequence(seq([{ state: "fault", seconds: 5 }]), "analog-value");
    expect(problems).toEqual(["Step 1: pick a reliability for a fault step."]);
    expect(validateSequence(seq([{ state: "fault", seconds: 5, reliability: "no-sensor" }]), "analog-value")).toEqual([]);
  });

  it("refuses a reliability this point type can't report", () => {
    expect(validateSequence(seq([{ state: "fault", seconds: 5, reliability: "over-range" }]), "binary-input")).toHaveLength(1);
  });

  it("refuses a reliability on a step that isn't a fault", () => {
    expect(validateSequence(seq([{ state: "normal", seconds: 5, reliability: "no-sensor" }]), "analog-value")).toHaveLength(1);
  });

  it("refuses a state the point type doesn't have", () => {
    expect(validateSequence(seq([{ state: "high-alarm", seconds: 5 }]), "binary-input")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "alarm", seconds: 5 }]), "analog-input")).toHaveLength(1);
  });

  it("wants a number for an analog exact value", () => {
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: 21.5 }]), "analog-value")).toEqual([]);
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: "21.5" }]), "analog-value")).toEqual([]);
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: "abc" }]), "analog-value")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: "" }]), "analog-value")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "value", seconds: 5 }]), "analog-value")).toHaveLength(1);
  });

  it("wants active or inactive for a binary exact value", () => {
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: "active" }]), "binary-value")).toEqual([]);
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: "Inactive" }]), "binary-value")).toEqual([]);
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: "on" }]), "binary-value")).toHaveLength(1);
  });

  it("wants a state number for a multi-state exact value", () => {
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: 3 }]), "multi-state-value")).toEqual([]);
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: 0 }]), "multi-state-value")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "value", seconds: 5, value: 1.5 }]), "multi-state-value")).toHaveLength(1);
  });

  it("takes an alarm state number on a multi-state input or value only", () => {
    expect(validateSequence(seq([{ state: "alarm", seconds: 5, value: 2 }]), "multi-state-input")).toEqual([]);
    expect(validateSequence(seq([{ state: "alarm", seconds: 5, value: 0 }]), "multi-state-input")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "alarm", seconds: 5, value: 2 }]), "multi-state-output")).toHaveLength(1);
    expect(validateSequence(seq([{ state: "alarm", seconds: 5, value: 2 }]), "binary-input")).toHaveLength(1);
  });

  it("refuses a value on a step that takes none", () => {
    expect(validateSequence(seq([{ state: "normal", seconds: 5, value: 1 }]), "analog-value")).toHaveLength(1);
  });
});

describe("validateSequence against the point's settings", () => {
  const high = seq([{ state: "high-alarm", seconds: 5 }]);
  const low = seq([{ state: "low-alarm", seconds: 5 }]);
  const alarmingOn = { alarming_enabled: true, alarm_high_limit: 80, alarm_low_limit: 20 };

  it("needs alarming on for an alarm step", () => {
    expect(validateSequence(high, "analog-value", { ...alarmingOn, alarming_enabled: false })).toEqual([
      "Step 1: high-alarm needs alarming turned on.",
    ]);
    expect(validateSequence(high, "analog-value", alarmingOn)).toEqual([]);
  });

  it("needs the limit set and enabled for a high or low alarm", () => {
    expect(validateSequence(high, "analog-value", { ...alarmingOn, alarm_high_limit: null })).toEqual([
      "Step 1: high-alarm needs the high limit set and enabled.",
    ]);
    expect(validateSequence(high, "analog-value", { ...alarmingOn, alarm_limit_enable: [true, false] })).toHaveLength(1);
    expect(validateSequence(low, "analog-value", { ...alarmingOn, alarm_limit_enable: [false, true] })).toEqual([
      "Step 1: low-alarm needs the low limit set and enabled.",
    ]);
    expect(validateSequence(low, "analog-value", { ...alarmingOn, alarm_limit_enable: [true, false] })).toEqual([]);
  });

  it("needs an alarm value for a binary alarm step and none for an output", () => {
    const alarm = seq([{ state: "alarm", seconds: 5 }]);
    expect(validateSequence(alarm, "binary-input", { alarming_enabled: true, alarm_value: null })).toEqual([
      "Step 1: alarm needs an alarm value.",
    ]);
    expect(validateSequence(alarm, "binary-input", { alarming_enabled: true, alarm_value: false })).toEqual([]);
    expect(validateSequence(alarm, "binary-output", { alarming_enabled: true, alarm_value: null })).toEqual([]);
    expect(validateSequence(alarm, "binary-output", { alarming_enabled: false })).toEqual([
      "Step 1: alarm needs alarming turned on.",
    ]);
  });

  it("needs alarm values for a multi-state alarm step, and its number among them", () => {
    const blank = seq([{ state: "alarm", seconds: 5 }]);
    const numbered = seq([{ state: "alarm", seconds: 5, value: 3 }]);
    expect(validateSequence(blank, "multi-state-value", { alarming_enabled: true, alarm_values: [] })).toEqual([
      "Step 1: alarm needs at least one alarm value.",
    ]);
    expect(validateSequence(blank, "multi-state-value", { alarming_enabled: true, alarm_values: [2] })).toEqual([]);
    expect(validateSequence(numbered, "multi-state-value", { alarming_enabled: true, alarm_values: [2] })).toEqual([
      "Step 1: alarm value 3 isn't one of the point's alarm values.",
    ]);
    expect(validateSequence(numbered, "multi-state-value", { alarming_enabled: true, alarm_values: [2, 3] })).toEqual([]);
  });

  it("holds a multi-state exact value to the state count", () => {
    const exact = (value: number) => seq([{ state: "value", seconds: 5, value }]);
    const fit = { state_text: ["Off", "Low", "High"] };
    expect(validateSequence(exact(3), "multi-state-value", fit)).toEqual([]);
    expect(validateSequence(exact(4), "multi-state-value", fit)).toEqual([
      "Step 1: the exact value must be a state number 1-3.",
    ]);
  });

  it("checks nothing about the point without it", () => {
    expect(validateSequence(high, "analog-value")).toEqual([]);
  });
});

describe("describeStep and cycleSeconds", () => {
  it("describes each kind of step", () => {
    expect(describeStep({ state: "normal", seconds: 60 })).toBe("Normal for 60 s");
    expect(describeStep({ state: "high-alarm", seconds: 300 })).toBe("High alarm for 5 min");
    expect(describeStep({ state: "fault", seconds: 30, reliability: "no-sensor" })).toBe("Fault (No sensor) for 30 s");
    expect(describeStep({ state: "value", seconds: 7200, value: 21.5 })).toBe("Exact value 21.5 for 2 h");
    expect(describeStep({ state: "alarm", seconds: 5, value: 3 })).toBe("Alarm (state 3) for 5 s");
  });

  it("adds up one pass", () => {
    expect(cycleSeconds(chatteringPreset())).toBe(10);
    expect(cycleSeconds(seq([]))).toBe(0);
  });
});

describe("slotWarning", () => {
  const slots = (held: Record<number, unknown>) => Array.from({ length: 16 }, (_, i) => held[i + 1] ?? null);

  it("names the lowest occupied slot above 10", () => {
    expect(slotWarning(slots({ 8: 50, 3: 20, 12: 1 }), "analog-value")).toBe(
      "Priority 3 holds a value; a step can't take effect under it"
    );
    expect(slotWarning(slots({ 9: 1 }), "binary-output")).toBe("Priority 9 holds a value; a step can't take effect under it");
  });

  it("is null when only slot 10 or below is held", () => {
    expect(slotWarning(slots({ 10: 5, 14: 7, 16: 0 }), "analog-value")).toBeNull();
  });

  it("counts a held zero or false", () => {
    expect(slotWarning(slots({ 8: 0 }), "analog-value")).not.toBeNull();
    expect(slotWarning(slots({ 8: false }), "binary-value")).not.toBeNull();
  });

  it("is null with no priority array", () => {
    expect(slotWarning(undefined, "analog-value")).toBeNull();
    expect(slotWarning(null, "analog-input")).toBeNull();
    expect(slotWarning(slots({ 8: 1 }), "analog-input")).toBeNull();
  });
});

describe("statusLine", () => {
  it("names the zone", () => {
    const status = { ...STATUS, running: true, step: 2, step_started_at: "2026-11-27T14:03:07+00:00" };
    expect(statusLine(status, 5)).toBe("Step 2 of 5 since 14:03:07 UTC");
  });

  it("reads Step 2 without a count when none is given", () => {
    const status = { ...STATUS, running: true, step: 2, step_started_at: "2026-11-27T14:03:07" };
    expect(statusLine(status)).toBe("Step 2 since 14:03:07 UTC");
  });

  it("says why a running sequence waits", () => {
    expect(statusLine({ ...STATUS, running: true, waiting: "out-of-service" })).toBe("Waiting: out of service");
    expect(statusLine({ ...STATUS, running: true, waiting: "controller" })).toBe("Waiting: for the controller to be read");
  });

  it("says a running sequence on a stopped device plays when it runs", () => {
    const status = { ...STATUS, running: true, step: null };
    expect(statusLine(status, 2, { deviceStopped: true })).toBe("Plays once the device runs");
  });

  it("tells waiting for the start offset from starting", () => {
    const status = { ...STATUS, running: true, step: null };
    expect(statusLine(status, 2, { startOffset: 30 })).toBe("Waiting for the start offset (30 s)");
    expect(statusLine(status, 2, { startOffset: 0 })).toBe("Starting");
    expect(statusLine(status, 2)).toBe("Starting");
  });

  it("says why it stopped", () => {
    expect(statusLine({ ...STATUS, stopped_reason: "ended" })).toBe("Stopped: ended");
    expect(statusLine({ ...STATUS, stopped_reason: "proxy-removed" })).toBe("Stopped: proxy removed");
  });

  it("counts owing objects, among the listed ids when given", () => {
    const o = (type: string, instance: number, owes: boolean | null) => ({
      object_type: type,
      instance_number: instance,
      fault_sequence_status: owes === null ? null : ({ cleanup_pending: owes } as FaultSequenceStatus),
    });
    const objects = [o("analog-value", 1, true), o("analog-value", 2, false), o("binary-value", 1, true), o("binary-value", 2, null)];
    expect(countOwingCleanup(objects)).toBe(2);
    expect(countOwingCleanup(objects, ["analog-value:1", "analog-value:2", "binary-value:2"])).toBe(1);
    expect(countOwingCleanup(objects, [])).toBe(0);
  });

  it("words the dropped-cleanups warning by count and action", () => {
    expect(cleanupsDroppedText(0, "Deleting")).toBe("");
    expect(cleanupsDroppedText(1, "Deleting")).toBe(
      "A fault sequence on 1 object still owes a controller cleanup. Deleting drops it, and that controller stays held at the sequence's value."
    );
    expect(cleanupsDroppedText(3, "Importing")).toBe(
      "Fault sequences on 3 objects still owe controller cleanups. Importing drops them, and those controllers stay held at the sequences' values."
    );
  });

  it("says a cleanup is owed", () => {
    expect(statusLine({ ...STATUS, cleanup_pending: true })).toBe("Cleanup pending");
    expect(statusLine({ ...STATUS, stopped_reason: "stopped", cleanup_pending: true })).toBe(
      "Stopped · Cleanup pending"
    );
  });

  it("names a dormant sequence and an idle one", () => {
    expect(statusLine({ ...STATUS, dormant: true })).toBe("Dormant: this object type takes no sequence");
    expect(statusLine(STATUS)).toBe("Not running");
    expect(statusLine(null)).toBe("");
  });
});
