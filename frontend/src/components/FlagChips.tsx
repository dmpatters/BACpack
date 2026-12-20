import type { BacnetObjectDTO } from "../api/types";

type Flagged = Pick<
  BacnetObjectDTO,
  "bacnet_writable" | "trended" | "alarming_enabled" | "out_of_service_default" | "simulation" | "fault_sequence"
>;

const FLAGS: Array<[(o: Flagged) => boolean, string, string]> = [
  [(o) => o.bacnet_writable, "W", "BACnet writable"],
  [(o) => o.trended, "T", "Trended"],
  [(o) => o.alarming_enabled, "A", "Alarming"],
  [(o) => o.out_of_service_default, "O", "Out of service by default"],
  [(o) => o.simulation != null, "S", "Simulated"],
  [(o) => o.fault_sequence != null, "F", "Fault sequence"],
];

// One column per flag, so each letter sits under its own header on every row.
export function FlagHeaders() {
  return (
    <>
      {FLAGS.map(([, letter, title]) => (
        <th key={letter} className="bp-cell-flag" title={title}>
          <span aria-hidden="true">{letter}</span>
          <span className="bp-visually-hidden">{title}</span>
        </th>
      ))}
    </>
  );
}

export function FlagCells({ obj }: { obj: Flagged }) {
  return (
    <>
      {FLAGS.map(([on, letter, title]) => (
        <td key={letter} className="bp-cell-flag">
          {on(obj) && (
            <span className="bp-flag" title={title}>
              <span aria-hidden="true">{letter}</span>
              <span className="bp-visually-hidden">{title}</span>
            </span>
          )}
        </td>
      ))}
    </>
  );
}
