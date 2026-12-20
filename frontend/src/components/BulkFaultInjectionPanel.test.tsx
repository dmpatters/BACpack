import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import BulkFaultInjectionPanel from "./BulkFaultInjectionPanel";

function renderPanel(objectTypes: string[], onApply = vi.fn(), selectedCount = objectTypes.length) {
  render(
    <BulkFaultInjectionPanel
      objectTypes={objectTypes}
      selectedCount={selectedCount}
      applying={false}
      onApply={onApply}
      onCancel={() => {}}
    />
  );
  return { onApply, user: userEvent.setup() };
}

const stateValues = () => [...(screen.getByLabelText("State") as HTMLSelectElement).options].map((o) => o.value);

describe("BulkFaultInjectionPanel", () => {
  it("offers only the states every selected type has", () => {
    renderPanel(["analog-value", "binary-value"]);
    expect(stateValues()).toEqual(["normal", "fault"]);
  });

  it("offers high and low alarm when every type is analog", () => {
    renderPanel(["analog-input", "analog-output"]);
    expect(stateValues()).toEqual(["normal", "high-alarm", "low-alarm", "fault", "value"]);
  });

  it("offers only the reliabilities every type has", async () => {
    const { user } = renderPanel(["analog-value", "binary-value"]);
    await user.selectOptions(screen.getByLabelText("State"), "Fault");
    const options = [...(screen.getByLabelText("Reliability") as HTMLSelectElement).options].map((o) => o.value);
    expect(options).not.toContain("over-range");
    expect(options).toContain("no-sensor");
  });

  it("needs a selection", () => {
    renderPanel([], vi.fn(), 0);
    expect(screen.getByText("Select objects first.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Apply and start" })).not.toBeInTheDocument();
  });

  it("sends the sequence and the stagger", async () => {
    const { onApply, user } = renderPanel(["analog-value", "analog-input"]);
    await user.selectOptions(screen.getByLabelText("State"), "High alarm");
    await user.click(screen.getByLabelText("Loop"));
    await user.type(screen.getByLabelText("Stagger (s)"), "5");
    await user.click(screen.getByRole("radio", { name: "Randomly" }));
    await user.click(screen.getByRole("button", { name: "Apply and start" }));
    expect(onApply).toHaveBeenCalledWith(
      { loop: true, start_offset_s: 0, target: "local", steps: [{ state: "high-alarm", seconds: 60 }] },
      { seconds: 5, mode: "random" }
    );
  });

  it("defaults to no stagger, spread evenly", async () => {
    const { onApply, user } = renderPanel(["binary-value"]);
    await user.click(screen.getByRole("button", { name: "Apply and start" }));
    expect(onApply.mock.calls[0][1]).toEqual({ seconds: 0, mode: "even" });
  });

  it("won't apply a step that is wrong", async () => {
    const { onApply, user } = renderPanel(["analog-value"]);
    await user.selectOptions(screen.getByLabelText("State"), "Exact value");
    await user.click(screen.getByRole("button", { name: "Apply and start" }));
    expect(screen.getByText("Can't apply:").closest(".bp-error")).toHaveTextContent("the exact value must be a number");
    expect(onApply).not.toHaveBeenCalled();
  });

  it("won't apply an even stagger that runs past a day", async () => {
    const { onApply, user } = renderPanel(["binary-value"], vi.fn(), 3);
    await user.type(screen.getByLabelText("Stagger (s)"), "50000");
    await user.click(screen.getByRole("button", { name: "Apply and start" }));
    expect(screen.getByText("Can't apply:").closest(".bp-error")).toHaveTextContent(
      "The last of 3 objects would start 100000 s in; the most is 86400 s."
    );
    expect(onApply).not.toHaveBeenCalled();
  });

  it("won't apply a random stagger that could run past a day", async () => {
    const { onApply, user } = renderPanel(["binary-value"], vi.fn(), 3);
    await user.clear(screen.getByLabelText("Start offset (s)"));
    await user.type(screen.getByLabelText("Start offset (s)"), "80000");
    await user.type(screen.getByLabelText("Stagger (s)"), "7000");
    await user.click(screen.getByRole("radio", { name: "Randomly" }));
    await user.click(screen.getByRole("button", { name: "Apply and start" }));
    expect(screen.getByText("Can't apply:").closest(".bp-error")).toHaveTextContent(
      "A random start could be up to 87000 s in; the most is 86400 s."
    );
    expect(onApply).not.toHaveBeenCalled();
  });

  it("applies an even stagger that just fits", async () => {
    const { onApply, user } = renderPanel(["binary-value"], vi.fn(), 3);
    await user.type(screen.getByLabelText("Stagger (s)"), "43200");
    await user.click(screen.getByRole("button", { name: "Apply and start" }));
    expect(onApply.mock.calls[0][1]).toEqual({ seconds: 43200, mode: "even" });
  });
});
