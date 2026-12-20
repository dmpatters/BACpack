import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FlagCells, FlagHeaders } from "./FlagChips";
import type { FaultSequence } from "../api/types";

const none = {
  bacnet_writable: false,
  trended: false,
  alarming_enabled: false,
  out_of_service_default: false,
  simulation: null,
  fault_sequence: null,
};
const sequence = { steps: [] } as unknown as FaultSequence;
const NAMES = ["BACnet writable", "Trended", "Alarming", "Out of service by default", "Simulated", "Fault sequence"];

function renderTable(obj: typeof none | Record<string, unknown>) {
  render(
    <table>
      <thead>
        <tr>
          <FlagHeaders />
        </tr>
      </thead>
      <tbody>
        <tr>
          <FlagCells obj={obj as typeof none} />
        </tr>
      </tbody>
    </table>
  );
  return within(screen.getAllByRole("row")[1]).getAllByRole("cell");
}

describe("FlagChips", () => {
  it("heads one column per flag, in W T A O S F order, named in full", () => {
    renderTable(none);
    const headers = screen.getAllByRole("columnheader");
    expect(headers.map((h) => h.querySelector("[aria-hidden]")?.textContent)).toEqual(["W", "T", "A", "O", "S", "F"]);
    expect(headers.map((h) => h.getAttribute("title"))).toEqual(NAMES);
    headers.forEach((h, i) => {
      expect(h).toHaveClass("bp-cell-flag");
      expect(h).toHaveAccessibleName(NAMES[i]);
    });
  });

  it("puts each set flag under its own header and leaves the others empty", () => {
    const cells = renderTable({ ...none, bacnet_writable: true, simulation: { kind: "sine" } });
    expect(cells.map((c) => c.querySelector("[aria-hidden]")?.textContent ?? "")).toEqual(["W", "", "", "", "S", ""]);
    cells.forEach((c) => expect(c).toHaveClass("bp-cell-flag"));
    expect(cells[1]).toBeEmptyDOMElement();
  });

  it("shows F for an object with a fault sequence", () => {
    const cells = renderTable({ ...none, fault_sequence: sequence });
    expect(within(cells[5]).getByTitle("Fault sequence")).toHaveClass("bp-flag");
  });

  it("shows every set flag, each with a title", () => {
    const cells = renderTable({
      bacnet_writable: true,
      trended: true,
      alarming_enabled: true,
      out_of_service_default: true,
      simulation: { kind: "sine" },
      fault_sequence: sequence,
    });
    expect(cells.map((c) => c.querySelector(".bp-flag")?.getAttribute("title"))).toEqual(NAMES);
  });

  it("says each set flag in words, not only in a hover title", () => {
    const cells = renderTable({ ...none, bacnet_writable: true });
    const chip = cells[0].querySelector(".bp-flag")!;
    expect(chip).toHaveTextContent("WBACnet writable");
    expect(chip.querySelector(".bp-visually-hidden")).toHaveTextContent("BACnet writable");
    expect(within(cells[0]).getByText("W")).toHaveAttribute("aria-hidden", "true");
  });
});
