import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { faultSequenceApi, objectsApi } from "../../api/endpoints";
import type { BacnetObjectDTO, FaultSequence, FaultState, FaultStep } from "../../api/types";
import {
  chatteringPreset,
  defaultSequence,
  describeStep,
  reliabilityLabel,
  reliabilityOptions,
  STATE_WORDS,
  slotWarning,
  stateOptions,
  statusLine,
  validateSequence,
} from "../../utils/faultSequence";
import { simFamily } from "../../utils/simulation";
import { formatUtcTime } from "../../utils/time";
import { useObjectLive } from "../../utils/useLiveState";
import Button from "../Button";
import Callout from "../Callout";
import { CheckField, Form, FormActions, Segmented, useSubmitProblem } from "../Form";
import { EmptyValue } from "../DataTable";
import StatusPill from "../StatusPill";
import UsageMeter from "../UsageMeter";
import { ActionStatus, ErrorBlock } from "../AsyncState";
import { useConfirm } from "../ConfirmDialog";
import { differs, useDraft, useUnsavedChanges } from "../UnsavedChanges";
import { useTabShown } from "../Tabs";
import ObjectTabLayout from "../ObjectTabLayout";

// A step as typed: every value a string until it is saved.
interface DraftStep {
  state: FaultState;
  seconds: number;
  reliability: string;
  value: string;
}

interface FormState {
  loop: boolean;
  start_offset_s: number;
  target: "local" | "controller";
  steps: DraftStep[];
}

const COMMAND_FAILURE_TYPES = ["binary-output", "multi-state-output"];

function binaryWord(value: unknown): string {
  if (value === true || value === 1) return "active";
  if (value === false || value === 0) return "inactive";
  return typeof value === "string" ? value.toLowerCase() : "";
}

function toDraft(seq: FaultSequence, objectType: string): FormState {
  const binary = simFamily(objectType) === "binary";
  return {
    loop: seq.loop ?? false,
    start_offset_s: seq.start_offset_s ?? 0,
    target: seq.target ?? "local",
    steps: seq.steps.map((step) => ({
      state: step.state,
      seconds: step.seconds,
      reliability: step.reliability ?? "",
      value: step.value === undefined ? "" : binary ? binaryWord(step.value) : String(step.value),
    })),
  };
}

function fromObject(obj: BacnetObjectDTO): FormState {
  return toDraft(obj.fault_sequence ?? defaultSequence(), obj.object_type);
}

function numberOrBlank(raw: string): number | string {
  return raw.trim() === "" ? "" : Number(raw);
}

function toSequence(form: FormState, objectType: string): FaultSequence {
  const binary = simFamily(objectType) === "binary";
  const steps = form.steps.map((draft): FaultStep => {
    const step: FaultStep = { state: draft.state, seconds: draft.seconds };
    if (draft.state === "fault") step.reliability = draft.reliability;
    else if (draft.state === "value") step.value = binary ? draft.value : numberOrBlank(draft.value);
    else if (draft.state === "alarm" && draft.value.trim() !== "") step.value = numberOrBlank(draft.value);
    return step;
  });
  return { loop: form.loop, start_offset_s: form.start_offset_s, target: form.target, steps };
}

const wholeNumber = (raw: string) => (raw === "" ? 0 : Number(raw));

// The saved step list a device process plays on this point (Start and Stop
// act on the saved list, not the draft).
export default function FaultInjectionTab({ deviceId, obj }: { deviceId: number; obj: BacnetObjectDTO }) {
  const type = obj.object_type;
  const family = simFamily(type);
  const queryClient = useQueryClient();
  const tabShown = useTabShown();
  const { form, setForm, baseline, setBaseline } = useDraft(obj, fromObject);
  const dirty = differs(form, baseline);
  useUnsavedChanges(dirty, `/devices/${deviceId}/objects/${obj.id}`);

  const status = obj.fault_sequence_status ?? null;
  const running = status?.running ?? false;
  // A pending cleanup clears on the server's own time, after the run has ended.
  const polling = running || (status?.cleanup_pending ?? false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["objects", deviceId] });
  // Puts one object's fresh state into the cached list, without refetching it.
  const put = (fresh: BacnetObjectDTO) =>
    queryClient.setQueryData<BacnetObjectDTO[]>(["objects", deviceId], (list) =>
      list?.map((o) => (o.id === fresh.id ? fresh : o))
    );

  const live = useObjectLive(deviceId, obj.id, tabShown);
  const deviceStopped = live.status === "stopped";
  // A failed read still means the device answered before; loading, stopped,
  // missing and outdated don't show a device playing this sequence (an
  // outdated device needs a restart first), so nothing is re-read for them.
  const deviceRuns = live.status === "live" || live.status === "stale";
  const { ask, dialog } = useConfirm();

  // Bumped when a change starts and ends: a read that was already on its way
  // carries the state from before the change and is dropped.
  const changes = useRef(0);
  const changing = { onMutate: () => void changes.current++, onSettled: () => void changes.current++ };

  // The list only changes when something saves, so a running sequence's step
  // is re-read, this one object, on a timer. A stopped device plays nothing
  // and a hidden page needs no reading.
  useEffect(() => {
    if (!polling || !deviceRuns || !tabShown) return;
    const poll = () => {
      if (document.hidden) return;
      const before = changes.current;
      objectsApi.get(deviceId, obj.id).then(
        (fresh) => {
          if (changes.current === before) put(fresh);
        },
        () => undefined
      );
    };
    const id = window.setInterval(poll, 3000);
    document.addEventListener("visibilitychange", poll);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [polling, deviceRuns, tabShown, deviceId, obj.id]);

  // When this status was read: the step's elapsed seconds count on from here
  // by the browser's clock.
  const readAt = useMemo(() => Date.now(), [status]);

  const save = useMutation({
    mutationFn: (sent: FormState) => objectsApi.update(deviceId, obj.id, { fault_sequence: toSequence(sent, type) }),
    ...changing,
    onSuccess: (_result, sent) => {
      setBaseline(sent);
      refresh();
    },
  });
  const start = useMutation({ mutationFn: () => faultSequenceApi.start(deviceId, obj.id), ...changing, onSuccess: put });
  const stop = useMutation({ mutationFn: () => faultSequenceApi.stop(deviceId, obj.id), ...changing, onSuccess: put });
  const remove = useMutation({
    mutationFn: () => objectsApi.update(deviceId, obj.id, { fault_sequence: null }),
    ...changing,
    onSuccess: () => {
      const fresh = toDraft(defaultSequence(), type);
      setForm(fresh);
      setBaseline(fresh);
      refresh();
    },
  });

  const sequence = toSequence(form, type);
  const problems = validateSequence(sequence, type, obj);
  const problem = useSubmitProblem(problems[0] ?? null);

  const slot = slotWarning(live.data?.priority_array, type);

  const states = stateOptions(type);
  const reliabilities = reliabilityOptions(type);
  const binary = family === "binary";
  const commandFailure = COMMAND_FAILURE_TYPES.includes(type);

  const setStep = (index: number, patch: Partial<DraftStep>) =>
    setForm((f) => ({ ...f, steps: f.steps.map((s, i) => (i === index ? { ...s, ...patch } : s)) }));
  const changeState = (index: number, state: FaultState) =>
    setStep(index, {
      state,
      reliability: state === "fault" ? reliabilities[0]?.value ?? "" : "",
      value: state === "value" && binary ? "active" : "",
    });
  const move = (index: number, by: -1 | 1) =>
    setForm((f) => {
      const steps = [...f.steps];
      [steps[index], steps[index + by]] = [steps[index + by], steps[index]];
      return { ...f, steps };
    });
  const chattering = () => {
    const preset = toDraft(chatteringPreset(), type);
    // An analog point has no plain alarm state: its high alarm stands in.
    const alarm = family === "analog" ? "high-alarm" : "alarm";
    setForm((f) => ({
      ...f,
      loop: preset.loop,
      steps: preset.steps.map((s) => (s.state === "alarm" ? { ...s, state: alarm } : s)),
    }));
  };

  const saved = obj.fault_sequence ?? null;
  const next = nextStep(saved, status?.step ?? null);
  const proxy = obj.fault_sequence_proxy ?? null;
  const proxyKnown = proxy !== null;
  // A saved sequence the point no longer fits still starts (its misfits show below).
  const startBlocked = dirty || validateSequence(sequence, type).length > 0 || saved === null || start.isPending || save.isPending;

  // The draft's steps laid end to end: where each starts and ends, in seconds
  // after step 1 begins (the start offset comes before that).
  const lengths = form.steps.map((s) => Number(s.seconds) || 0);
  const starts = lengths.map((_, i) => lengths.slice(0, i).reduce((sum, n) => sum + n, 0));
  const total = lengths.reduce((sum, n) => sum + n, 0);

  // The step playing, shown on the draft only while the draft is what plays.
  // (An outdated or missing device isn't playing it; loading is given the benefit of the doubt.)
  const shows = deviceRuns || live.status === "loading";
  const playing = running && shows && status?.step != null ? status.step : null;
  const marked = playing !== null && !dirty ? playing : null;
  const savedLength = playing !== null ? saved?.steps[playing - 1]?.seconds : undefined;
  const elapsedAtRead = status?.step_elapsed_s ?? null;
  const counting = !status?.waiting && tabShown;

  const line = status ? statusLine(status, saved?.steps.length, { deviceStopped, startOffset: saved?.start_offset_s }) : "";
  // Its words match the status line's where both say the same thing.
  const pill: { text: string; tone?: "ok" } = running
    ? deviceStopped
      ? { text: "Device stopped" }
      : shows
        ? { text: "Running", tone: "ok" }
        : { text: "Not playing" }
    : { text: line === "Stopped" ? "Stopped" : "Not running" };

  const run = (
    <section className="bp-card bp-card--stack bp-card--titled bp-fault__run" aria-label="Run">
      <div className="bp-fault__run-head">
        <h2 className="bp-card__title">Run</h2>
        <StatusPill tone={pill.tone} plain={pill.tone === undefined}>
          {pill.text}
        </StatusPill>
      </div>
      {status && (
        <p role="status" className={line === pill.text ? "bp-visually-hidden" : undefined}>
          {line}
        </p>
      )}
      {playing !== null && counting && elapsedAtRead !== null && savedLength !== undefined && savedLength > 0 && (
        <StepMeter length={savedLength} atRead={elapsedAtRead} readAt={readAt} />
      )}
      {running && shows && next && <p className="bp-help">Next: {next}</p>}
      {proxyKnown && form.target === "controller" && (
        <Callout tone="danger">
          This commands the real controller at {proxy?.address ?? "its address"} and point{" "}
          {proxy?.point ?? "its mapped point"}.
        </Callout>
      )}
      <FormActions>
        <Button type="button" variant="primary" disabled={startBlocked} onClick={() => start.mutate()}>
          {running ? "Restart" : "Start"}
        </Button>
        {running && (
          <Button type="button" disabled={stop.isPending} onClick={() => stop.mutate()}>
            Stop
          </Button>
        )}
        {saved !== null && (
          <Button
            type="button"
            variant="danger"
            className="bp-fault__remove"
            disabled={remove.isPending}
            onClick={() =>
              running
                ? ask({
                    title: "Remove the running sequence?",
                    body: "It stops now and the point goes back to its own value.",
                    confirmLabel: "Remove sequence",
                    onConfirm: () => remove.mutateAsync().catch(() => undefined),
                  })
                : remove.mutate()
            }
          >
            Remove sequence
          </Button>
        )}
      </FormActions>
      {dialog}
      {dirty && <p className="bp-help">Save the changes before starting.</p>}
      <ActionStatus action={start} failed="Couldn't start" />
      <ActionStatus action={stop} failed="Couldn't stop" />
      <ActionStatus action={remove} failed="Couldn't remove" />
      {status?.last_refused && (
        <Callout tone="danger">
          {status.last_refused.error === "communication: timeout"
            ? "The controller didn't answer a write"
            : "The controller refused a write"}{" "}
          ({status.last_refused.what}
          {status.last_refused.step !== null ? `, step ${status.last_refused.step}` : ""}) at{" "}
          {formatUtcTime(status.last_refused.at)}: {status.last_refused.error}
        </Callout>
      )}
      {status && status.misfits.length > 0 && (
        <Callout tone="warn" lead="This point doesn't fit the steps:">
          <ul>
            {status.misfits.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        </Callout>
      )}
      {status?.warnings.map((w) => (
        <Callout key={w} tone="warn">
          {w}
        </Callout>
      ))}
      {slot && <Callout tone="warn">{slot}</Callout>}
    </section>
  );

  return (
    <ObjectTabLayout card={run}>
      <Form
        onSubmit={(e) => {
          e.preventDefault();
          if (problem.canSubmit()) save.mutate(form);
        }}
      >
        {form.steps.length > 0 && (
          <div>
            <ol className="bp-fault-timeline" aria-label="Timeline">
              {form.steps.map((step, index) => {
                const current = marked === index + 1;
                const tone = ALARM_STATES.includes(step.state) ? " bp-fault-timeline__step--alarm" : step.state === "fault" ? " bp-fault-timeline__step--fault" : "";
                return (
                  <li
                    key={index}
                    className={`bp-fault-timeline__step${tone}${current ? " bp-fault-timeline__step--now" : ""}`}
                    style={{ flexGrow: lengths[index] > 0 ? lengths[index] : 1 }}
                    aria-current={current ? "step" : undefined}
                    title={`${index + 1} · ${stepWords(step)}, ${starts[index]}–${starts[index] + lengths[index]} s`}
                  >
                    {current && counting && elapsedAtRead !== null && lengths[index] > 0 && (
                      <ElapsedShade length={lengths[index]} atRead={elapsedAtRead} readAt={readAt} />
                    )}
                    <span className="bp-fault-timeline__label">{`${index + 1} · ${stepWords(step)}`}</span>
                    <span className="bp-fault-timeline__range">{`${starts[index]}–${starts[index] + lengths[index]} s`}</span>
                  </li>
                );
              })}
            </ol>
            <p className="bp-fault-timeline__axis">
              <span>{form.start_offset_s > 0 ? `0 s · starts ${form.start_offset_s} s after Start` : "0 s"}</span>
              <span>{`${form.loop ? "loops" : "ends"} after ${total} s`}</span>
            </p>
          </div>
        )}
        {form.steps.length > 0 ? (
          <div className="bp-table-wrap">
            <table className="bp-table bp-fault__table" aria-label="Steps">
              <thead>
                <tr>
                  <th>Step</th>
                  <th>State</th>
                  <th>Reliability or value</th>
                  <th className="bp-cell-num">Seconds</th>
                  <th className="bp-cell-num">Starts at</th>
                  <th className="bp-cell-actions">
                    <span className="bp-visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {form.steps.map((step, index) => {
                  const n = index + 1;
                  return (
                    <tr
                      key={index}
                      data-selected={marked === n ? "" : undefined}
                      aria-current={marked === n ? "step" : undefined}
                    >
                      <td className="bp-cell-id">{n}</td>
                      <td>
                        <select
                          className="bp-select"
                          aria-label={`Step ${n} state`}
                          value={step.state}
                          onChange={(e) => changeState(index, e.target.value as FaultState)}
                        >
                          {states.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        {step.state === "fault" ? (
                          <select
                            className="bp-select"
                            aria-label={`Step ${n} reliability`}
                            value={step.reliability}
                            onChange={(e) => setStep(index, { reliability: e.target.value })}
                          >
                            {reliabilities.map((o) => (
                              <option key={o.value} value={o.value}>
                                {o.label}
                              </option>
                            ))}
                          </select>
                        ) : step.state === "value" && binary ? (
                          <select
                            className="bp-select"
                            aria-label={`Step ${n} value`}
                            value={step.value}
                            onChange={(e) => setStep(index, { value: e.target.value })}
                          >
                            <option value="active">Active</option>
                            <option value="inactive">Inactive</option>
                          </select>
                        ) : step.state === "value" ? (
                          <input
                            className="bp-input"
                            type="number"
                            step="any"
                            aria-label={`Step ${n} value`}
                            value={step.value}
                            onChange={(e) => setStep(index, { value: e.target.value })}
                          />
                        ) : step.state === "alarm" && family === "multi-state" && !commandFailure ? (
                          <input
                            className="bp-input"
                            type="number"
                            min={1}
                            step={1}
                            aria-label={`Step ${n} alarm state number`}
                            title="Blank: the first alarm value."
                            placeholder="First"
                            value={step.value}
                            onChange={(e) => setStep(index, { value: e.target.value })}
                          />
                        ) : (
                          <EmptyValue />
                        )}
                      </td>
                      <td className="bp-cell-num">
                        <input
                          className="bp-input"
                          type="number"
                          min={1}
                          max={86400}
                          step={1}
                          aria-label={`Step ${n} seconds`}
                          value={Number.isFinite(step.seconds) ? step.seconds : ""}
                          onChange={(e) => setStep(index, { seconds: wholeNumber(e.target.value) })}
                        />
                      </td>
                      <td className="bp-cell-num bp-cell-start">{starts[index]}</td>
                      <td className="bp-cell-actions">
                        <Button type="button" small disabled={index === 0} aria-label={`Move step ${n} up`} onClick={() => move(index, -1)}>
                          Up
                        </Button>
                        <Button
                          type="button"
                          small
                          disabled={index === form.steps.length - 1}
                          aria-label={`Move step ${n} down`}
                          onClick={() => move(index, 1)}
                        >
                          Down
                        </Button>
                        <Button
                          type="button"
                          small
                          variant="delete"
                          aria-label={`Delete step ${n}`}
                          onClick={() => setForm((f) => ({ ...f, steps: f.steps.filter((_, i) => i !== index) }))}
                        >
                          Delete
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="bp-help">No steps yet.</p>
        )}
        <div className="bp-fault__settings">
          <Button
            type="button"
            onClick={() =>
              setForm((f) => ({ ...f, steps: [...f.steps, { state: "normal", seconds: 60, reliability: "", value: "" }] }))
            }
          >
            Add step
          </Button>
          <Button type="button" variant="ghost" onClick={chattering}>
            Chattering point
          </Button>
          <CheckField label="Loop" checked={form.loop} onChange={(e) => setForm((f) => ({ ...f, loop: e.target.checked }))} />
          <label className="bp-fault__inline">
            <span className="bp-label">Start offset (s)</span>
            <input
              className="bp-input"
              type="number"
              min={0}
              max={86400}
              step={1}
              value={Number.isFinite(form.start_offset_s) ? form.start_offset_s : ""}
              onChange={(e) => setForm((f) => ({ ...f, start_offset_s: wholeNumber(e.target.value) }))}
            />
          </label>
          {proxyKnown && (
            <Segmented
              label="Target"
              value={form.target}
              options={[
                { value: "local", label: "Local only" },
                { value: "controller", label: "Send to controller" },
              ]}
              onChange={(target) => setForm((f) => ({ ...f, target }))}
            />
          )}
          <div className="bp-fault__save">
            <Button variant="primary" type="submit" disabled={save.isPending}>
              Save
            </Button>
          </div>
        </div>
        <p className="bp-help">
          Plays these steps on this point, one after another. Value steps are written at priority 10. Loop starts again at
          step 1 after the last step; the start offset waits before step 1.
          {family === "multi-state" && !commandFailure && " Alarm state number: blank means the first alarm value."}
        </p>
        {problem.shown && <ErrorBlock lead="Can't save:">{problem.shown}</ErrorBlock>}
        <ActionStatus action={save} failed="Couldn't save" done="Saved." hideDone={dirty} />
      </Form>
    </ObjectTabLayout>
  );
}

// The words one step shows on the timeline: its state, plus the reliability
// or the value it plays.
function stepWords(step: DraftStep): string {
  const word = STATE_WORDS[step.state] ?? step.state;
  if (step.state === "fault" && step.reliability) return `${word} · ${reliabilityLabel(step.reliability)}`;
  if (step.state === "value" && step.value !== "") return `${word} · ${step.value}`;
  if (step.state === "alarm" && step.value.trim() !== "") return `${word} · state ${step.value}`;
  return word;
}

const ALARM_STATES: FaultState[] = ["high-alarm", "low-alarm", "alarm"];

// Seconds the step has run: what the server said when the tab read it, plus
// the browser's time since. The clock lives in these small children, so a
// tick re-renders only them, and it stops once the step's time is used up
// (the next read brings the following step).
function useStepElapsed(atRead: number, readAt: number, length: number): number {
  const [now, setNow] = useState(() => Date.now());
  const elapsed = Math.max(0, Math.min(length, atRead + (now - readAt) / 1000));
  const done = elapsed >= length;
  useEffect(() => {
    if (done) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [done, readAt]);
  return elapsed;
}

interface ElapsedProps {
  length: number;
  atRead: number;
  readAt: number;
}

function ElapsedShade({ length, atRead, readAt }: ElapsedProps) {
  const elapsed = useStepElapsed(atRead, readAt, length);
  const share = Math.round((elapsed / length) * 1000) / 10;
  return <span className="bp-fault-timeline__elapsed" style={{ "--elapsed": `${share}%` } as CSSProperties} />;
}

function StepMeter({ length, atRead, readAt }: ElapsedProps) {
  const elapsed = useStepElapsed(atRead, readAt, length);
  return (
    <UsageMeter
      small
      warns={false}
      label="Step progress"
      valueText={`${Math.floor(elapsed)} of ${length} s`}
      percent={(elapsed / length) * 100}
    />
  );
}


// What plays after the step now running (1-based), or null when nothing does.
function nextStep(saved: FaultSequence | null, step: number | null): string | null {
  if (!saved || step === null) return null;
  const upcoming = saved.steps[step] ?? (saved.loop ? saved.steps[0] : undefined);
  if (!upcoming) return "the sequence ends";
  const number = step < saved.steps.length ? step + 1 : 1;
  return `step ${number}, ${describeStep(upcoming)}`;
}
