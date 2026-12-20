import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { liveApi } from "../api/endpoints";
import type { BacnetObjectDTO } from "../api/types";
import { inAside, inMain } from "../testing/layout";
import ObjectTabLayout from "./ObjectTabLayout";
import { ObjectPageContext } from "./ObjectPageContext";
import { TabPanels, type TabDef } from "./Tabs";

vi.mock("../api/endpoints", () => ({
  liveApi: { object: vi.fn() },
}));

const TABS: TabDef[] = [
  { slug: "general", label: "General" },
  { slug: "trending", label: "Trending" },
];

function object(objectType: string): BacnetObjectDTO {
  return { id: 5, device_id: 1, object_type: objectType, instance_number: 3, name: "OBJ", units: null } as BacnetObjectDTO;
}

function page(objectType: string, children: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ObjectPageContext.Provider
          value={{ deviceId: 1, obj: object(objectType), basePath: "/devices/1/objects/5", tab: "general", tabs: TABS }}
        >
          {children}
        </ObjectPageContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(liveApi.object).mockReset();
  vi.mocked(liveApi.object).mockResolvedValue({
    object_id: 5,
    object_type: "analog-value",
    instance: 3,
    present_value: 1,
    priority_array: Array(16).fill(null),
    controlling_priority: null,
    relinquish_default: 0,
    status_flags: [],
    event_state: "normal",
    reliability: null,
    out_of_service: false,
    read_at: "2026-10-16T10:48:02+00:00",
  } as never);
});

describe("ObjectTabLayout", () => {
  it("puts the form in main and 'This object', then the priority array, in the right column", async () => {
    render(page("analog-value", <ObjectTabLayout>form</ObjectTabLayout>));
    const card = screen.getByRole("region", { name: "This object" });
    const array = await screen.findByLabelText("Priority array");
    expect(inMain(screen.getByText("form"))).toBe(true);
    expect(inAside(card)).toBe(true);
    expect(inAside(array)).toBe(true);
    expect(card.compareDocumentPosition(array) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("replaces 'This object' with the tab's own card", async () => {
    render(page("analog-value", <ObjectTabLayout card={<p>Own card</p>}>form</ObjectTabLayout>));
    expect(inAside(screen.getByText("Own card"))).toBe(true);
    expect(screen.queryByRole("region", { name: "This object" })).toBeNull();
    expect(await screen.findByLabelText("Priority array")).toBeInTheDocument();
  });

  it("has no priority array for an object that can't be commanded", async () => {
    render(page("schedule", <ObjectTabLayout>form</ObjectTabLayout>));
    expect(screen.getByRole("region", { name: "This object" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Priority array")).toBeNull();
    expect(liveApi.object).not.toHaveBeenCalled();
  });

  it("renders no column for a hidden tab but keeps its form mounted", () => {
    const panels = (active: string) =>
      page(
        "schedule",
        <TabPanels
          active={active}
          panels={[
            { key: "general", render: () => <ObjectTabLayout>one</ObjectTabLayout> },
            { key: "trending", render: () => <ObjectTabLayout>two</ObjectTabLayout> },
          ]}
        />
      );
    const { rerender } = render(panels("general"));
    expect(screen.getAllByRole("region", { name: "This object" })).toHaveLength(1);
    rerender(panels("trending"));
    expect(screen.getByText("one")).toBeInTheDocument();
    expect(screen.getAllByRole("region", { name: "This object", hidden: true })).toHaveLength(1);
    expect(screen.getByRole("region", { name: "This object" })).toBeInTheDocument();
  });

  it("is just its content outside the object page", () => {
    const { container } = render(<ObjectTabLayout>form</ObjectTabLayout>);
    expect(container.querySelector(".bp-with-aside")).toBeNull();
    expect(screen.getByText("form")).toBeInTheDocument();
  });
});

describe("ObjectTabLayout outside the object page", () => {
  it("shows the tab's own card after its content", () => {
    render(<ObjectTabLayout card={<p>Own card</p>}>form</ObjectTabLayout>);
    expect(screen.getByText("Own card")).toBeInTheDocument();
  });
});
