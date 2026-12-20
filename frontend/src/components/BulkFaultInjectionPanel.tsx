import { useState } from "react";
import type { FaultSequence, FaultState, FaultStep } from "../api/types";
import { MAX_OFFSET_SECONDS, reliabilityOptions, stateOptions, validateSequence, type ChoiceOption } from "../utils/faultSequence";
import { commonFamily } from "../utils/simulation";
import { plural } from "../utils/text";
import Button from "./Button";
import { CheckField, Field, Fieldset, Form, FormActions, FormGrid, Segmented, useSubmitProblem } from "./Form";
import { ErrorBlock } from "./AsyncState";

interface Props {
  objectTypes: string[];
  selectedCount: number;
  applying: boolean;
  onApply: (seq: FaultSequence, stagger: { seconds: number; mode: "even" | "random" }) => void;
  onCancel: () => void;
}

interface DraftStep {
  state: FaultState;
  seconds: number;
  reliability: string;
  value: string;
}

// What every type in `lists` offers, in the first list's order and wording.
function shared(lists: ChoiceOption[][]): ChoiceOption[] {
  if (lists.length === 0) return [];
  return lists[0].filter((o) => lists.every((list) => list.some((p) => p.value === o.value)));
}

const wholeNumber = (raw: string) => (raw === "" ? 0 : Number(raw));

/** Bulk "Fault Injection on selected": one sequence for every selected
 * object, started one stagger apart. Only the states and reliabilities every
 * selected type has are offered, and an exact value only when the points
 * share a value family. */
export default function BulkFaultInjectionPanel({ objectTypes, selectedCount, applying, onApply, onCancel }: Props) {
  const types = [...new Set(objectTypes)];
  const family = commonFamily(types);
  const exactOk = family !== null;
  const states = shared(types.map(stateOptions)).filter((o) => o.value !== "value" || exactOk);
  const reliabilities = shared(types.map(reliabilityOptions));

  const [steps, setSteps] = useState<DraftStep[]>([{ state: "normal", seconds: 60, reliability: "", value: "" }]);
  const [loop, setLoop] = useState(false);
  const [offset, setOffset] = useState(0);
  const [staggerSeconds, setStaggerSeconds] = useState(0);
  const [mode, setMode] = useState<"even" | "random">("even");

  const sequence: FaultSequence = {
    loop,
    start_offset_s: offset,
    target: "local",
    steps: steps.map((d): FaultStep => {
      const step: FaultStep = { state: d.state, seconds: d.seconds };
      if (d.state === "fault") step.reliability = d.reliability;
      else if (d.state === "value") step.value = family === "binary" ? d.value : d.value.trim() === "" ? "" : Number(d.value);
      return step;
    }),
  };
  const problems = [...new Set(types.flatMap((t) => validateSequence(sequence, t)))];
  if (!Number.isInteger(staggerSeconds) || staggerSeconds < 0 || staggerSeconds > 86400) {
    problems.push("The stagger must be a whole number of seconds, 0-86400.");
  }
  // An even stagger puts the last object's start offset at offset + (n - 1) * stagger;
  // a random one adds up to the whole stagger to any object, so the server's
  // refusal would come only now and then.
  const lastStart = offset + (selectedCount - 1) * staggerSeconds;
  const staggerValid = Number.isInteger(staggerSeconds) && staggerSeconds >= 0;
  if (mode === "even" && staggerValid && lastStart > MAX_OFFSET_SECONDS) {
    problems.push(
      `The last of ${selectedCount} objects would start ${lastStart} s in; the most is ${MAX_OFFSET_SECONDS} s. Lower the stagger or the start offset.`
    );
  }
  if (mode === "random" && staggerValid && offset + staggerSeconds > MAX_OFFSET_SECONDS) {
    problems.push(
      `A random start could be up to ${offset + staggerSeconds} s in; the most is ${MAX_OFFSET_SECONDS} s. Lower the stagger or the start offset.`
    );
  }
  const problem = useSubmitProblem(problems[0] ?? null);

  const setStep = (index: number, patch: Partial<DraftStep>) =>
    setSteps((all) => all.map((s, i) => (i === index ? { ...s, ...patch } : s)));
  const changeState = (index: number, state: FaultState) =>
    setStep(index, {
      state,
      reliability: state === "fault" ? reliabilities[0]?.value ?? "" : "",
      value: state === "value" && family === "binary" ? "active" : "",
    });

  if (selectedCount === 0 || types.some((t) => stateOptions(t).length === 0)) {
    return (
      <div className="bp-form">
        <p className="bp-muted">
          {selectedCount === 0 ? "Select objects first." : "The selected objects can't take a fault sequence."}
        </p>
        <div className="bp-cluster">
          <Button type="button" onClick={onCancel}>
            Close
          </Button>
        </div>
      </div>
    );
  }

  return (
    <Form
      onSubmit={(e) => {
        e.preventDefault();
        if (problem.canSubmit()) onApply(sequence, { seconds: staggerSeconds, mode });
      }}
    >
      <p className="bp-help">Replaces each selected object's sequence, then starts it. Sequences are local only.</p>
      {steps.map((step, index) => (
        <Fieldset key={index} legend={`Step ${index + 1}`}>
          <FormGrid>
            <Field label="State">
              <select value={step.state} onChange={(e) => changeState(index, e.target.value as FaultState)}>
                {states.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </Field>
            {step.state === "fault" && (
              <Field label="Reliability">
                <select value={step.reliability} onChange={(e) => setStep(index, { reliability: e.target.value })}>
                  {reliabilities.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </Field>
            )}
            {step.state === "value" && family === "binary" && (
              <Field label="Value">
                <select value={step.value} onChange={(e) => setStep(index, { value: e.target.value })}>
                  <option value="active">Active</option>
                  <option value="inactive">Inactive</option>
                </select>
              </Field>
            )}
            {step.state === "value" && family !== "binary" && (
              <Field label="Value">
                <input type="number" step="any" value={step.value} onChange={(e) => setStep(index, { value: e.target.value })} />
              </Field>
            )}
            <Field label="Seconds">
              <input
                type="number"
                min={1}
                max={86400}
                step={1}
                value={Number.isFinite(step.seconds) ? step.seconds : ""}
                onChange={(e) => setStep(index, { seconds: wholeNumber(e.target.value) })}
              />
            </Field>
          </FormGrid>
          <FormActions>
            <Button
              type="button"
              small
              variant="danger"
              aria-label={`Delete step ${index + 1}`}
              onClick={() => setSteps((all) => all.filter((_, i) => i !== index))}
            >
              Delete
            </Button>
          </FormActions>
        </Fieldset>
      ))}
      <FormActions>
        <Button
          type="button"
          onClick={() => setSteps((all) => [...all, { state: "normal", seconds: 60, reliability: "", value: "" }])}
        >
          Add step
        </Button>
      </FormActions>
      <CheckField label="Loop" checked={loop} onChange={(e) => setLoop(e.target.checked)} />
      <FormGrid>
        <Field label="Start offset (s)" help="Every object waits this long before step 1.">
          <input
            type="number"
            min={0}
            max={86400}
            step={1}
            value={Number.isFinite(offset) ? offset : ""}
            onChange={(e) => setOffset(wholeNumber(e.target.value))}
          />
        </Field>
        <Field label="Stagger (s)" help="Each object starts this much later than the one before it, or at a random time up to it.">
          <input
            type="number"
            min={0}
            max={86400}
            step={1}
            value={Number.isFinite(staggerSeconds) ? staggerSeconds : ""}
            onChange={(e) => setStaggerSeconds(wholeNumber(e.target.value))}
          />
        </Field>
      </FormGrid>
      <Segmented
        label="Stagger mode"
        value={mode}
        options={[
          { value: "even", label: "Evenly" },
          { value: "random", label: "Randomly" },
        ]}
        onChange={setMode}
      />
      {problem.shown && <ErrorBlock lead="Can't apply:">{problem.shown}</ErrorBlock>}
      <FormActions>
        <Button variant="primary" type="submit" disabled={applying}>
          Apply and start
        </Button>
        <Button variant="ghost" type="button" onClick={onCancel}>
          Cancel
        </Button>
      </FormActions>
      <p className="bp-help">{plural(selectedCount, "object")} selected.</p>
    </Form>
  );
}
