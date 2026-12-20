import type { BacnetObjectDTO, FaultSequence, FaultSequenceStatus, FaultState, FaultStep } from "../api/types";
import { objectId } from "./text";
import { simFamily } from "./simulation";
import type { SimFamily } from "./simulation";
import { formatUtcTime } from "./time";

// Fault Injection's sequences. Mirrors fault_sequence.py's shape rules and
// the states and reliabilities each point type can take.
export const MAX_STEPS = 100;
export const MIN_SECONDS = 1;
export const MAX_SECONDS = 86400;
export const MAX_OFFSET_SECONDS = 86400;

// A step's value can't take effect under a priority slot above the sequence's own.
const SEQUENCE_PRIORITY = 10;

export interface ChoiceOption {
  value: string;
  label: string;
}

const NORMAL: ChoiceOption = { value: "normal", label: "Normal" };
const FAULT: ChoiceOption = { value: "fault", label: "Fault" };
const EXACT: ChoiceOption = { value: "value", label: "Exact value" };

// Outputs alarm on a command failure (Feedback_Value differing from Present_Value).
const COMMAND_FAILURE_TYPES = ["binary-output", "multi-state-output"];

export function stateOptions(objectType: string): ChoiceOption[] {
  const family = simFamily(objectType);
  if (family === null) return [];
  if (family === "analog") {
    return [
      NORMAL,
      { value: "high-alarm", label: "High alarm" },
      { value: "low-alarm", label: "Low alarm" },
      FAULT,
      EXACT,
    ];
  }
  const alarm = COMMAND_FAILURE_TYPES.includes(objectType) ? "Alarm (command failure)" : "Alarm";
  return [NORMAL, { value: "alarm", label: alarm }, FAULT, EXACT];
}

const COMMON_RELIABILITY = [
  "no-sensor",
  "open-loop",
  "shorted-loop",
  "unreliable-other",
  "process-error",
  "communication-failure",
  "configuration-error",
];
const RELIABILITY: Record<SimFamily, string[]> = {
  analog: ["no-sensor", "over-range", "under-range", ...COMMON_RELIABILITY.slice(1)],
  binary: COMMON_RELIABILITY,
  "multi-state": [...COMMON_RELIABILITY, "multi-state-fault"],
};

export function reliabilityLabel(name: string): string {
  const words = name.replace(/-/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function reliabilityOptions(objectType: string): ChoiceOption[] {
  const family = simFamily(objectType);
  return family === null ? [] : RELIABILITY[family].map((value) => ({ value, label: reliabilityLabel(value) }));
}

export function defaultSequence(): FaultSequence {
  return { loop: false, start_offset_s: 0, target: "local", steps: [{ state: "normal", seconds: 60 }] };
}

export function chatteringPreset(): FaultSequence {
  return {
    loop: true,
    start_offset_s: 0,
    target: "local",
    steps: [
      { state: "alarm", seconds: 5 },
      { state: "normal", seconds: 5 },
    ],
  };
}

const isWhole = (n: unknown): n is number => typeof n === "number" && Number.isInteger(n);

function binaryWord(value: unknown): "active" | "inactive" | null {
  if (typeof value === "boolean") return value ? "active" : "inactive";
  if (value === 0 || value === 1) return value ? "active" : "inactive";
  if (typeof value === "string") {
    const word = value.trim().toLowerCase();
    if (word === "active" || word === "inactive") return word;
  }
  return null;
}

/** The point's own settings a step has to suit (the object's fields of these names). */
export interface SequenceFit {
  alarming_enabled?: boolean;
  alarm_high_limit?: number | null;
  alarm_low_limit?: number | null;
  alarm_limit_enable?: [boolean, boolean] | null;
  alarm_value?: boolean | null;
  alarm_values?: number[] | null;
  state_text?: string[] | null;
}

// Mirrors fault_sequence.py's _limit_enabled.
function limitEnabled(fit: SequenceFit, side: "high" | "low"): boolean {
  const limit = side === "high" ? fit.alarm_high_limit : fit.alarm_low_limit;
  if (limit === null || limit === undefined) return false;
  const enable = fit.alarm_limit_enable;
  if (!enable || enable.length !== 2) return true;
  return Boolean(side === "high" ? enable[1] : enable[0]);
}

function valueProblem(objectType: string, value: unknown, fit?: SequenceFit): string | null {
  const family = simFamily(objectType);
  if (family === "analog") {
    const n = typeof value === "string" ? (value.trim() === "" ? NaN : Number(value)) : value;
    return typeof n === "number" && Number.isFinite(n) ? null : "the exact value must be a number";
  }
  if (family === "binary") return binaryWord(value) === null ? "the exact value must be active or inactive" : null;
  const n = typeof value === "string" && value.trim() !== "" ? Number(value) : value;
  if (fit) {
    const states = fit.state_text?.length ?? 0;
    return isWhole(n) && n >= 1 && n <= states ? null : `the exact value must be a state number 1-${states}`;
  }
  return isWhole(n) && n >= 1 ? null : "the exact value must be a state number, 1 or more";
}

// Mirrors fault_sequence.py's _fit_problem for the point's saved settings.
function fitProblem(step: FaultStep, objectType: string, fit: SequenceFit): string | null {
  const family = simFamily(objectType);
  if (step.state === "high-alarm" || step.state === "low-alarm") {
    if (!fit.alarming_enabled) return `${step.state} needs alarming turned on`;
    const side = step.state === "high-alarm" ? "high" : "low";
    if (!limitEnabled(fit, side)) return `${step.state} needs the ${side} limit set and enabled`;
  } else if (step.state === "alarm") {
    if (!fit.alarming_enabled) return "alarm needs alarming turned on";
    if (COMMAND_FAILURE_TYPES.includes(objectType)) return null;
    if (family === "binary") {
      return fit.alarm_value === null || fit.alarm_value === undefined ? "alarm needs an alarm value" : null;
    }
    const values = fit.alarm_values ?? [];
    if (step.value !== undefined) {
      return values.includes(Number(step.value)) ? null : `alarm value ${step.value} isn't one of the point's alarm values`;
    }
    return values.length > 0 ? null : "alarm needs at least one alarm value";
  }
  return null;
}

function stepProblem(step: FaultStep, objectType: string, fit?: SequenceFit): string | null {
  if (!stateOptions(objectType).some((o) => o.value === step.state)) {
    return `${step.state} isn't a state this point type has`;
  }
  if (!isWhole(step.seconds) || step.seconds < MIN_SECONDS || step.seconds > MAX_SECONDS) {
    return `seconds must be a whole number ${MIN_SECONDS}-${MAX_SECONDS}`;
  }
  if (step.state === "fault") {
    if (!reliabilityOptions(objectType).some((o) => o.value === step.reliability)) return "pick a reliability for a fault step";
  } else if (step.reliability !== undefined) {
    return "only a fault step takes a reliability";
  }
  if (step.state === "value") {
    if (step.value === undefined || step.value === null) return "an exact value step needs a value";
    return valueProblem(objectType, step.value, fit);
  }
  if (step.state === "alarm" && step.value !== undefined) {
    if (simFamily(objectType) !== "multi-state" || COMMAND_FAILURE_TYPES.includes(objectType)) {
      return "this point's alarm step takes no value";
    }
    if (!(isWhole(step.value) && step.value >= 1)) return "an alarm step's value is a state number, 1 or more";
  }
  if (step.state !== "alarm" && step.value !== undefined) return "only an exact value step takes a value";
  return fit ? fitProblem(step, objectType, fit) : null;
}

/** One message per problem, as the person edits; empty when the server will
 * accept it. With `fit`, the steps are also checked against the point's own
 * alarm settings and state count, as the server does on save. */
export function validateSequence(seq: FaultSequence, objectType: string, fit?: SequenceFit): string[] {
  const problems: string[] = [];
  if (seq.steps.length === 0) problems.push("Add at least one step.");
  if (seq.steps.length > MAX_STEPS) problems.push(`A sequence has at most ${MAX_STEPS} steps.`);
  if (!isWhole(seq.start_offset_s) || seq.start_offset_s < 0 || seq.start_offset_s > MAX_OFFSET_SECONDS) {
    problems.push(`The start offset must be a whole number of seconds, 0-${MAX_OFFSET_SECONDS}.`);
  }
  seq.steps.forEach((step, index) => {
    const problem = stepProblem(step, objectType, fit);
    if (problem !== null) problems.push(`Step ${index + 1}: ${problem}.`);
  });
  return problems;
}

function duration(seconds: number): string {
  if (seconds < 120) return `${seconds} s`;
  if (seconds < 7200) return `${+(seconds / 60).toFixed(1)} min`;
  return `${+(seconds / 3600).toFixed(1)} h`;
}

export const STATE_WORDS: Record<FaultState, string> = {
  normal: "Normal",
  "high-alarm": "High alarm",
  "low-alarm": "Low alarm",
  alarm: "Alarm",
  fault: "Fault",
  value: "Exact value",
};

/** One line, e.g. "Fault (No sensor) for 30 s". */
export function describeStep(step: FaultStep): string {
  let what = STATE_WORDS[step.state] ?? step.state;
  if (step.state === "fault" && step.reliability) what += ` (${reliabilityLabel(step.reliability)})`;
  else if (step.state === "value" && step.value !== undefined) what += ` ${step.value}`;
  else if (step.state === "alarm" && step.value !== undefined) what += ` (state ${step.value})`;
  return `${what} for ${duration(step.seconds)}`;
}

/** Seconds one pass through the steps takes. */
export function cycleSeconds(seq: FaultSequence): number {
  return seq.steps.reduce((total, step) => total + (Number(step.seconds) || 0), 0);
}

/** A held priority slot 1-9 beats the slot a step writes (10): names the
 * lowest-numbered one held, or null. A point with no priority array has none. */
export function slotWarning(priorityArray: unknown[] | null | undefined, objectType: string): string | null {
  if (!priorityArray || objectType.endsWith("-input")) return null;
  const held = priorityArray.slice(0, SEQUENCE_PRIORITY - 1).findIndex((slot) => slot !== null && slot !== undefined);
  return held < 0 ? null : `Priority ${held + 1} holds a value; a step can't take effect under it`;
}

const WAITING: Record<string, string> = {
  "out-of-service": "out of service",
  controller: "for the controller to be read",
};

export interface StatusContext {
  // The device isn't running, so nothing plays.
  deviceStopped?: boolean;
  // The saved sequence's wait before step 1.
  startOffset?: number;
}

/** The status in one line. `stepCount` is the saved sequence's length. */
export function statusLine(
  status: FaultSequenceStatus | null | undefined,
  stepCount?: number,
  context: StatusContext = {}
): string {
  if (!status) return "";
  if (status.dormant) return "Dormant: this object type takes no sequence";
  if (status.running) {
    if (context.deviceStopped) return "Plays once the device runs";
    if (status.waiting) return `Waiting: ${WAITING[status.waiting] ?? status.waiting}`;
    const of = stepCount === undefined ? "" : ` of ${stepCount}`;
    const since = status.step_started_at ? ` since ${formatUtcTime(status.step_started_at)}` : "";
    if (status.step === null) {
      return context.startOffset ? `Waiting for the start offset (${context.startOffset} s)` : "Starting";
    }
    return `Step ${status.step}${of}${since}`;
  }
  const parts: string[] = [];
  if (status.stopped_reason === "stopped") parts.push("Stopped");
  else if (status.stopped_reason) parts.push(`Stopped: ${status.stopped_reason.replace(/-/g, " ")}`);
  if (status.cleanup_pending) parts.push("Cleanup pending");
  return parts.length > 0 ? parts.join(" · ") : "Not running";
}

type Owing = Pick<BacnetObjectDTO, "object_type" | "instance_number" | "fault_sequence_status">;

/** How many of `objects` owe a controller cleanup, counting only the ids in
 * `among` (`analog-value:1`) when given. */
export function countOwingCleanup(objects: Owing[], among?: string[]): number {
  const wanted = among === undefined ? null : new Set(among);
  return objects.filter(
    (o) =>
      o.fault_sequence_status?.cleanup_pending && (wanted === null || wanted.has(objectId(o.object_type, o.instance_number)))
  ).length;
}

/** The warning for an action that drops owed cleanups, or "" when none are owed. */
export function cleanupsDroppedText(count: number, action: "Deleting" | "Importing" | "Applying"): string {
  if (count === 0) return "";
  return count === 1
    ? `A fault sequence on 1 object still owes a controller cleanup. ${action} drops it, and that controller stays held at the sequence's value.`
    : `Fault sequences on ${count} objects still owe controller cleanups. ${action} drops them, and those controllers stay held at the sequences' values.`;
}
