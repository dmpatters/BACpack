import { Fragment } from "react";
import { Link, useLocation } from "react-router-dom";
import type { BacnetObjectDTO } from "../api/types";
import { isCommandable } from "../utils/objectTypes";
import { KIND_LABELS } from "../utils/simulation";
import { unitShort } from "../utils/units";
import Card from "./Card";
import { EmptyValue } from "./DataTable";
import { useObjectPage } from "./ObjectPageContext";

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

// What each tab holds for this object, from fields the object already has.
function summary(slug: string, obj: BacnetObjectDTO): string {
  switch (slug) {
    case "general": {
      const writeMatters =
        isCommandable(obj.object_type) || obj.object_type === "schedule" || obj.object_type === "calendar";
      const access = writeMatters ? (obj.bacnet_writable ? "Writable by clients" : "Read only") : "";
      return [access, unitShort(obj.units)].filter(Boolean).join(", ");
    }
    case "trending":
      if (!obj.trended) return "Not trended";
      return obj.trend_mode === "cov" ? "Trended, COV" : `Trended, interval ${obj.trend_interval_seconds ?? 60} s`;
    case "alarming":
      return obj.alarming_enabled
        ? `On${obj.notification_class_instance != null ? `, class ${obj.notification_class_instance}` : ""}`
        : "Off";
    case "recipients":
      return plural(obj.notification_recipient_list?.length ?? 0, "recipient", "recipients");
    case "schedule":
      return plural(obj.schedule_write_targets?.length ?? 0, "write target", "write targets");
    case "dates":
      return plural(obj.date_list?.length ?? 0, "entry", "entries");
    case "simulation":
      return obj.simulation != null ? (KIND_LABELS[obj.simulation.kind] ?? obj.simulation.kind) : "Off";
    case "fault-injection": {
      const steps = obj.fault_sequence?.steps.length;
      if (!steps) return "None";
      const count = plural(steps, "step", "steps");
      return obj.fault_sequence_status?.running ? `${count}, running` : count;
    }
    default:
      return "";
  }
}

// The right-hand card of an object tab with none of its own: the identifier,
// then every other tab with what it is set to, each a link to it.
export default function ThisObjectCard() {
  const page = useObjectPage();
  const { state } = useLocation();
  if (!page) return null;
  const { obj, basePath, tab, tabs } = page;
  return (
    <Card title="This object">
      <p className="bp-help">{`${obj.object_type}:${obj.instance_number}`}</p>
      <dl className="bp-facts">
        {tabs
          .filter((t) => t.slug !== tab)
          .map((t) => (
            <Fragment key={t.slug}>
              <dt>
                <Link to={t.slug === tabs[0].slug ? basePath : `${basePath}/${t.slug}`} replace state={state}>
                  {t.label}
                </Link>
              </dt>
              <dd>{summary(t.slug, obj) || <EmptyValue />}</dd>
            </Fragment>
          ))}
        {obj.fed_by_connector_id != null && (
          <>
            <dt>Fed by</dt>
            <dd>
              <Link to={`/connectors/${obj.fed_by_connector_id}`}>
                {obj.fed_by_connector_name ?? `Connector ${obj.fed_by_connector_id}`}
              </Link>
            </dd>
          </>
        )}
      </dl>
    </Card>
  );
}
