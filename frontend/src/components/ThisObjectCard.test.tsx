import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { BacnetObjectDTO } from "../api/types";
import { ObjectPageContext } from "./ObjectPageContext";
import type { TabDef } from "./Tabs";
import ThisObjectCard from "./ThisObjectCard";

const POINT_TABS: TabDef[] = [
  { slug: "general", label: "General" },
  { slug: "trending", label: "Trending" },
  { slug: "alarming", label: "Alarming" },
  { slug: "simulation", label: "Simulation" },
  { slug: "fault-injection", label: "Fault Injection" },
];

function obj(extra: Partial<BacnetObjectDTO> = {}): BacnetObjectDTO {
  return {
    id: 5,
    object_type: "analog-value",
    instance_number: 7,
    name: "OBJ",
    units: "degreesFahrenheit",
    bacnet_writable: true,
    trended: false,
    trend_mode: "interval",
    trend_interval_seconds: null,
    alarming_enabled: false,
    notification_class_instance: null,
    ...extra,
  } as BacnetObjectDTO;
}

function renderCard(o: BacnetObjectDTO, tab = "general", tabs = POINT_TABS) {
  return render(
    <MemoryRouter>
      <ObjectPageContext.Provider value={{ deviceId: 1, obj: o, basePath: "/devices/1/objects/5", tab, tabs }}>
        <ThisObjectCard />
      </ObjectPageContext.Provider>
    </MemoryRouter>
  );
}

function row(label: string) {
  const link = screen.getByRole("link", { name: label });
  return { link, value: link.closest("dt")?.nextElementSibling as HTMLElement };
}

describe("ThisObjectCard", () => {
  it("names the object and lists the other tabs with their settings", () => {
    renderCard(obj());
    const card = screen.getByRole("region", { name: "This object" });
    expect(within(card).getByText("analog-value:7")).toBeInTheDocument();
    expect(row("Trending").value).toHaveTextContent("Not trended");
    expect(row("Alarming").value).toHaveTextContent("Off");
    expect(row("Simulation").value).toHaveTextContent("Off");
    expect(row("Fault Injection").value).toHaveTextContent("None");
  });

  it("leaves out the tab being shown", () => {
    renderCard(obj(), "trending");
    expect(screen.queryByRole("link", { name: "Trending" })).toBeNull();
    expect(row("General").value).toHaveTextContent("Writable by clients, °F");
  });

  it("says nothing about writing on a type the setting doesn't reach", () => {
    renderCard(obj({ object_type: "analog-input" }), "trending");
    expect(row("General").value).toHaveTextContent("°F");
    expect(row("General").value).not.toHaveTextContent(/Writable|Read only/);
  });

  it("shows the empty mark when there is nothing to say", () => {
    renderCard(obj({ object_type: "notification-class", units: null }), "trending");
    expect(row("General").value).not.toBeEmptyDOMElement();
    expect(row("General").value).not.toHaveTextContent(/Writable|Read only/);
  });

  it("links General to the object's page and the others to their tabs", () => {
    renderCard(obj(), "trending");
    expect(row("General").link).toHaveAttribute("href", "/devices/1/objects/5");
    expect(row("Alarming").link).toHaveAttribute("href", "/devices/1/objects/5/alarming");
    expect(row("Fault Injection").link).toHaveAttribute("href", "/devices/1/objects/5/fault-injection");
  });

  it("says what trending, alarming, simulation and a fault sequence are set to", () => {
    renderCard(
      obj({
        bacnet_writable: false,
        trended: true,
        trend_interval_seconds: 30,
        alarming_enabled: true,
        notification_class_instance: 1,
        simulation: { kind: "sine" } as never,
        fault_sequence: { steps: [{}, {}] } as never,
        fault_sequence_status: { running: true } as never,
      })
    );
    expect(row("Trending").value).toHaveTextContent("Trended, interval 30 s");
    expect(row("Alarming").value).toHaveTextContent("On, class 1");
    expect(row("Simulation").value).toHaveTextContent("Sine");
    expect(row("Fault Injection").value).toHaveTextContent("2 steps, running");
  });

  it("says COV when trended on change", () => {
    renderCard(obj({ trended: true, trend_mode: "cov" }));
    expect(row("Trending").value).toHaveTextContent("Trended, COV");
  });

  it("counts a schedule's write targets and a calendar's dates", () => {
    renderCard(
      obj({ object_type: "schedule", schedule_write_targets: [{}, {}, {}] as never }),
      "general",
      [{ slug: "general", label: "General" }, { slug: "schedule", label: "Schedule" }]
    );
    expect(row("Schedule").value).toHaveTextContent("3 write targets");
    renderCard(
      obj({ object_type: "calendar", date_list: [{}] as never }),
      "general",
      [{ slug: "general", label: "General" }, { slug: "dates", label: "Dates" }]
    );
    expect(row("Dates").value).toHaveTextContent("1 entry");
  });

  it("has no row for a tab the type lacks, and links the feeding connector", () => {
    renderCard(obj({ fed_by_connector_id: 4, fed_by_connector_name: "Weather" }), "general", [
      { slug: "general", label: "General" },
      { slug: "trending", label: "Trending" },
    ]);
    expect(screen.queryByRole("link", { name: "Alarming" })).toBeNull();
    expect(screen.getByRole("link", { name: "Weather" })).toHaveAttribute("href", "/connectors/4");
  });
});
