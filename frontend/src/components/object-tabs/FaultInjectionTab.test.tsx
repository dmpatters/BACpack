import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import FaultInjectionTab from "./FaultInjectionTab";
import { faultSequenceApi, liveApi, objectsApi } from "../../api/endpoints";
import { ApiError } from "../../api/http";
import type { BacnetObjectDTO, FaultSequence, FaultSequenceStatus } from "../../api/types";
import { OnObjectPage } from "../../testing/objectPage";
import { inAside, inMain } from "../../testing/layout";

vi.mock("../../api/endpoints", () => ({
  objectsApi: { update: vi.fn(), get: vi.fn() },
  liveApi: { object: vi.fn() },
  faultSequenceApi: { start: vi.fn(), stop: vi.fn() },
}));

const SEQUENCE: FaultSequence = {
  loop: false,
  start_offset_s: 0,
  target: "local",
  steps: [
    { state: "normal", seconds: 60 },
    { state: "high-alarm", seconds: 30 },
  ],
};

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

function makeObj(overrides: Partial<BacnetObjectDTO> = {}): BacnetObjectDTO {
  return {
    id: 5,
    device_id: 599002,
    object_type: "analog-value",
    instance_number: 1,
    name: "AV-1",
    units: null,
    state_text: null,
    fault_sequence: SEQUENCE,
    fault_sequence_status: STATUS,
    ...overrides,
  } as BacnetObjectDTO;
}

function withStatus(extra: Partial<FaultSequenceStatus>, overrides: Partial<BacnetObjectDTO> = {}) {
  return makeObj({ fault_sequence_status: { ...STATUS, ...extra }, ...overrides });
}

function renderTab(obj: BacnetObjectDTO, client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={client}>
      <FaultInjectionTab deviceId={599002} obj={obj} />
    </QueryClientProvider>
  );
}

const field = (n: number, what: string) => screen.getByLabelText(`Step ${n} ${what}`);

describe("FaultInjectionTab", () => {
  beforeEach(() => {
    vi.mocked(objectsApi.update).mockReset().mockResolvedValue(makeObj());
    vi.mocked(objectsApi.get).mockReset().mockResolvedValue(makeObj());
    vi.mocked(faultSequenceApi.start).mockReset().mockResolvedValue(makeObj());
    vi.mocked(faultSequenceApi.stop).mockReset().mockResolvedValue(makeObj());
    vi.mocked(liveApi.object).mockReset().mockRejectedValue(new Error("not under test"));
  });

  it("shows the saved steps", () => {
    renderTab(makeObj());
    expect(field(1, "state")).toHaveValue("normal");
    expect(field(1, "seconds")).toHaveValue(60);
    expect(field(2, "state")).toHaveValue("high-alarm");
    expect(field(2, "seconds")).toHaveValue(30);
  });

  it("adding a step appends a normal 60 s step", async () => {
    const user = userEvent.setup();
    renderTab(makeObj());
    await user.click(screen.getByRole("button", { name: "Add step" }));
    expect(field(3, "state")).toHaveValue("normal");
    expect(field(3, "seconds")).toHaveValue(60);
  });

  it("a fault step shows a reliability select", async () => {
    const user = userEvent.setup();
    renderTab(makeObj());
    expect(screen.queryByLabelText("Step 1 reliability")).not.toBeInTheDocument();
    await user.selectOptions(field(1, "state"), "Fault");
    expect(field(1, "reliability")).toHaveValue("no-sensor");
  });

  it("the chattering preset fills alarm 5 / normal 5 and loop", async () => {
    const user = userEvent.setup();
    renderTab(makeObj({ object_type: "binary-value" }));
    await user.click(screen.getByRole("button", { name: "Chattering point" }));
    expect(field(1, "state")).toHaveValue("alarm");
    expect(field(1, "seconds")).toHaveValue(5);
    expect(field(2, "state")).toHaveValue("normal");
    expect(field(2, "seconds")).toHaveValue(5);
    expect(screen.queryByLabelText("Step 3 state")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Loop")).toBeChecked();
  });

  it("Save sends the sequence through objects.update", async () => {
    const user = userEvent.setup();
    renderTab(makeObj());
    await user.selectOptions(field(2, "state"), "Fault");
    await user.selectOptions(field(2, "reliability"), "Over range");
    await user.click(screen.getByLabelText("Loop"));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(objectsApi.update).toHaveBeenCalledWith(599002, 5, {
      fault_sequence: {
        loop: true,
        start_offset_s: 0,
        target: "local",
        steps: [
          { state: "normal", seconds: 60 },
          { state: "fault", seconds: 30, reliability: "over-range" },
        ],
      },
    });
  });

  it("won't save a step that is wrong", async () => {
    const user = userEvent.setup();
    renderTab(makeObj());
    await user.selectOptions(field(1, "state"), "Exact value");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByText("Can't save:").closest(".bp-error")).toHaveTextContent("Step 1: the exact value must be a number.");
    expect(objectsApi.update).not.toHaveBeenCalled();
  });

  it("Start calls the start endpoint", async () => {
    const user = userEvent.setup();
    renderTab(makeObj());
    await user.click(screen.getByRole("button", { name: "Start" }));
    expect(faultSequenceApi.start).toHaveBeenCalledWith(599002, 5);
  });

  it("Start is disabled while the form has unsaved changes", async () => {
    const user = userEvent.setup();
    renderTab(makeObj());
    expect(screen.getByRole("button", { name: "Start" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Add step" }));
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
    expect(screen.getByText("Save the changes before starting.")).toBeInTheDocument();
    expect(faultSequenceApi.start).not.toHaveBeenCalled();
  });

  it("can't start with nothing saved", () => {
    renderTab(makeObj({ fault_sequence: null, fault_sequence_status: null }));
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
  });

  it("offers Stop while running", async () => {
    const user = userEvent.setup();
    renderTab(withStatus({ running: true, step: 1, step_started_at: "2026-11-27T14:03:07+00:00" }));
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(faultSequenceApi.stop).toHaveBeenCalledWith(599002, 5);
  });

  it("names the step playing, its zone and the next step", () => {
    renderTab(withStatus({ running: true, step: 1, step_started_at: "2026-11-27T14:03:07+00:00" }));
    expect(screen.getByRole("status")).toHaveTextContent("Step 1 of 2 since 14:03:07 UTC");
    expect(screen.getByText("Next: step 2, High alarm for 30 s")).toBeInTheDocument();
  });

  it("shows Waiting: out of service while running and waiting", () => {
    renderTab(withStatus({ running: true, waiting: "out-of-service", step: 1 }));
    expect(screen.getByText("Waiting: out of service")).toBeInTheDocument();
  });

  it("shows the last refused write with its class and code", () => {
    renderTab(
      withStatus({
        last_refused: { at: "2026-11-27T14:03:07+00:00", step: 2, what: "present value", error: "property: write-access-denied" },
      })
    );
    const refused = screen.getByText(/The controller refused a write/);
    expect(refused).toHaveTextContent("present value, step 2");
    expect(refused).toHaveTextContent("14:03:07 UTC");
    expect(refused).toHaveTextContent("property: write-access-denied");
  });

  it("says the controller didn't answer a write that timed out", () => {
    renderTab(
      withStatus({
        last_refused: { at: "2026-11-27T14:03:07+00:00", step: null, what: "cleanup present-value", error: "communication: timeout" },
      })
    );
    expect(screen.getByText(/The controller didn't answer a write/)).toHaveTextContent("cleanup present-value");
    expect(screen.queryByText(/refused a write/)).not.toBeInTheDocument();
  });

  it("shows Cleanup pending", () => {
    renderTab(withStatus({ cleanup_pending: true }));
    expect(screen.getByText("Cleanup pending")).toBeInTheDocument();
  });

  it("warns about an occupied priority slot 8", async () => {
    vi.mocked(liveApi.object).mockResolvedValue({
      object_id: 5, object_type: "analog-value", instance: 1, present_value: 21.4,
      priority_array: [...Array(7).fill(null), 50, ...Array(8).fill(null)],
      controlling_priority: 8, relinquish_default: null, status_flags: [], event_state: "normal",
      reliability: null, out_of_service: false, read_at: "2026-11-27T14:00:00+00:00",
    });
    renderTab(makeObj());
    expect(await screen.findByText("Priority 8 holds a value; a step can't take effect under it")).toBeInTheDocument();
  });

  const PROXY = { address: "192.168.1.60", point: "analog-value:7" };

  it("the target choice appears only on a proxy point", () => {
    const { unmount } = renderTab(makeObj());
    expect(screen.queryByRole("radiogroup", { name: "Target" })).not.toBeInTheDocument();
    unmount();
    renderTab(makeObj({ fault_sequence_proxy: PROXY }));
    expect(screen.getByRole("radiogroup", { name: "Target" })).toBeInTheDocument();
  });

  it("the target choice appears on a proxy point that has no sequence yet", () => {
    renderTab(makeObj({ fault_sequence: null, fault_sequence_status: null, fault_sequence_proxy: PROXY }));
    expect(screen.getByRole("radiogroup", { name: "Target" })).toBeInTheDocument();
  });

  it("shows the controller warning only for Send to controller", async () => {
    const user = userEvent.setup();
    renderTab(makeObj({ fault_sequence_proxy: PROXY }));
    expect(screen.queryByText(/commands the real controller/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Send to controller" }));
    expect(screen.getByText(/commands the real controller/)).toHaveTextContent(
      "This commands the real controller at 192.168.1.60 and point analog-value:7."
    );
    await user.click(screen.getByRole("radio", { name: "Local only" }));
    expect(screen.queryByText(/commands the real controller/)).not.toBeInTheDocument();
  });

  it("lists misfits and warnings from the status", () => {
    renderTab(withStatus({ misfits: ["step 2: high-alarm needs alarming turned on; it runs as a normal step"], warnings: ["a Schedule writes this point at priority 10 and a step overwrites it"] }));
    expect(screen.getByText("step 2: high-alarm needs alarming turned on; it runs as a normal step")).toBeInTheDocument();
    expect(screen.getByText("a Schedule writes this point at priority 10 and a step overwrites it")).toBeInTheDocument();
  });

  it("won't save a step the point's alarm settings can't play", async () => {
    const user = userEvent.setup();
    renderTab(makeObj({ alarming_enabled: false }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByText("Can't save:").closest(".bp-error")).toHaveTextContent(
      "Step 2: high-alarm needs alarming turned on."
    );
    expect(objectsApi.update).not.toHaveBeenCalled();
  });

  it("saves a high alarm step on a point with alarming and a high limit", async () => {
    const user = userEvent.setup();
    renderTab(makeObj({ alarming_enabled: true, alarm_high_limit: 80, alarm_limit_enable: [true, true] }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(objectsApi.update).toHaveBeenCalledTimes(1);
  });

  describe("removing the sequence", () => {
    it("saves null at once when it is not running", async () => {
      const user = userEvent.setup();
      renderTab(makeObj());
      await user.click(screen.getByRole("button", { name: "Remove sequence" }));
      expect(objectsApi.update).toHaveBeenCalledWith(599002, 5, { fault_sequence: null });
    });

    it("asks first when it is running", async () => {
      const user = userEvent.setup();
      renderTab(withStatus({ running: true, step: 1 }));
      await user.click(screen.getByRole("button", { name: "Remove sequence" }));
      expect(objectsApi.update).not.toHaveBeenCalled();
      const dialog = screen.getByRole("alertdialog", { name: "Remove the running sequence?" });
      await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
      expect(objectsApi.update).not.toHaveBeenCalled();
      await user.click(screen.getByRole("button", { name: "Remove sequence" }));
      await user.click(
        within(screen.getByRole("alertdialog", { name: "Remove the running sequence?" })).getByRole("button", {
          name: "Remove sequence",
        })
      );
      expect(objectsApi.update).toHaveBeenCalledWith(599002, 5, { fault_sequence: null });
    });

    it("is not offered when nothing is saved", () => {
      renderTab(makeObj({ fault_sequence: null, fault_sequence_status: null }));
      expect(screen.queryByRole("button", { name: "Remove sequence" })).not.toBeInTheDocument();
    });
  });

  describe("the status of a sequence that is running", () => {
    const RUNNING = { running: true, step: null as number | null };

    it("says a stopped device plays it once it runs", async () => {
      vi.mocked(liveApi.object).mockRejectedValue(new ApiError("device 599002 is not running", 409));
      renderTab(withStatus(RUNNING));
      expect(await screen.findByText("Plays once the device runs")).toBeInTheDocument();
      expect(screen.queryByText("Starting")).not.toBeInTheDocument();
    });

    it("tells waiting for the start offset from starting", () => {
      const { unmount } = renderTab(withStatus(RUNNING, { fault_sequence: { ...SEQUENCE, start_offset_s: 45 } }));
      expect(screen.getByRole("status")).toHaveTextContent("Waiting for the start offset (45 s)");
      unmount();
      renderTab(withStatus(RUNNING));
      expect(screen.getByRole("status")).toHaveTextContent("Starting");
    });
  });

  describe("re-reading a running sequence", () => {
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
    });
    afterEach(() => {
      vi.useRealTimers();
      Object.defineProperty(document, "hidden", { configurable: true, value: false });
    });

    const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

    // Reads start only once the device has answered; its slot 8 warning shows
    // that it has.
    async function renderOnRunningDevice(client?: QueryClient) {
      vi.mocked(liveApi.object).mockResolvedValue({
        object_id: 5, object_type: "analog-value", instance: 1, present_value: 21.4,
        priority_array: [...Array(7).fill(null), 50, ...Array(8).fill(null)],
        controlling_priority: 8, relinquish_default: null, status_flags: [], event_state: "normal",
        reliability: null, out_of_service: false, read_at: "2026-11-27T14:00:00+00:00",
      });
      const view = renderTab(withStatus({ running: true, step: 1 }), client);
      await screen.findByText("Priority 8 holds a value; a step can't take effect under it");
      return view;
    }

    it("reads this one object every 3 s while it runs on a running device", async () => {
      await renderOnRunningDevice();
      expect(objectsApi.get).not.toHaveBeenCalled();
      await advance(3100);
      expect(objectsApi.get).toHaveBeenCalledWith(599002, 5);
      expect(objectsApi.get).toHaveBeenCalledTimes(1);
      await advance(3000);
      expect(objectsApi.get).toHaveBeenCalledTimes(2);
    });

    it("keeps reading while a controller cleanup is pending", async () => {
      vi.mocked(liveApi.object).mockResolvedValue({
        object_id: 5, object_type: "analog-value", instance: 1, present_value: 21.4,
        priority_array: [...Array(7).fill(null), 50, ...Array(8).fill(null)],
        controlling_priority: 8, relinquish_default: null, status_flags: [], event_state: "normal",
        reliability: null, out_of_service: false, read_at: "2026-11-27T14:00:00+00:00",
      });
      renderTab(withStatus({ cleanup_pending: true }));
      await screen.findByText("Priority 8 holds a value; a step can't take effect under it");
      await advance(3100);
      expect(objectsApi.get).toHaveBeenCalledWith(599002, 5);
    });

    it("reads nothing when it is not running", async () => {
      renderTab(makeObj());
      await advance(10000);
      expect(objectsApi.get).not.toHaveBeenCalled();
    });

    it("reads nothing once the device is stopped", async () => {
      vi.mocked(liveApi.object).mockRejectedValue(new ApiError("device 599002 is not running", 409));
      renderTab(withStatus({ running: true, step: 1 }));
      await screen.findByText("Plays once the device runs");
      await advance(10000);
      expect(objectsApi.get).not.toHaveBeenCalled();
    });

    it("skips a tick while the page is hidden", async () => {
      await renderOnRunningDevice();
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      await advance(10000);
      expect(objectsApi.get).not.toHaveBeenCalled();
      Object.defineProperty(document, "hidden", { configurable: true, value: false });
      await advance(3100);
      expect(objectsApi.get).toHaveBeenCalledTimes(1);
    });

    it("drops a read that was on its way when Stop landed", async () => {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      client.setQueryData(["objects", 599002], [withStatus({ running: true, step: 1 })]);
      let finishRead: (o: BacnetObjectDTO) => void = () => undefined;
      vi.mocked(objectsApi.get).mockReturnValue(new Promise((resolve) => (finishRead = resolve)));
      await renderOnRunningDevice(client);
      await advance(3100);
      expect(objectsApi.get).toHaveBeenCalledTimes(1);

      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.click(screen.getByRole("button", { name: "Stop" }));
      await advance(0);
      const running = () =>
        client.getQueryData<BacnetObjectDTO[]>(["objects", 599002])?.[0].fault_sequence_status?.running;
      expect(running()).toBe(false);

      finishRead(withStatus({ running: true, step: 1 }));
      await advance(0);
      expect(running()).toBe(false);
    });

    it("stops reading when the tab is unmounted", async () => {
      const { unmount } = await renderOnRunningDevice();
      unmount();
      await advance(10000);
      expect(objectsApi.get).not.toHaveBeenCalled();
    });
  });

  it("Escape does not close the tab's panel", async () => {
    const user = userEvent.setup();
    renderTab(makeObj());
    await user.click(screen.getByLabelText("Loop"));
    await user.keyboard("{Escape}");
    expect(field(1, "state")).toBeInTheDocument();
    expect(screen.getByLabelText("Loop")).toBeChecked();
  });

  describe("the timeline", () => {
    const blocks = () => within(screen.getByRole("list", { name: "Timeline" })).getAllByRole("listitem");

    it("shows one block per draft step, as wide as its seconds, and follows edits", () => {
      renderTab(makeObj());
      let items = blocks();
      expect(items).toHaveLength(2);
      expect(items[0]).toHaveTextContent("1 · Normal");
      expect(items[0]).toHaveTextContent("0–60 s");
      expect(items[0].style.flexGrow).toBe("60");
      expect(items[1]).toHaveTextContent("2 · High alarm");
      expect(items[1]).toHaveTextContent("60–90 s");
      expect(items[1].style.flexGrow).toBe("30");

      fireEvent.change(field(2, "seconds"), { target: { value: "120" } });
      items = blocks();
      expect(items[1].style.flexGrow).toBe("120");
      expect(items[1]).toHaveTextContent("60–180 s");
    });

    it("grows a block for each added step and drops one for a deleted step", async () => {
      const user = userEvent.setup();
      renderTab(makeObj());
      await user.click(screen.getByRole("button", { name: "Add step" }));
      expect(blocks()).toHaveLength(3);
      await user.click(screen.getByRole("button", { name: "Delete step 1" }));
      expect(blocks()).toHaveLength(2);
      expect(blocks()[0]).toHaveTextContent("1 · High alarm");
    });

    it("tones alarm and fault steps and names what a fault or value step plays", async () => {
      const user = userEvent.setup();
      renderTab(makeObj());
      expect(blocks()[1]).toHaveClass("bp-fault-timeline__step--alarm");
      expect(blocks()[0]).not.toHaveClass("bp-fault-timeline__step--alarm");
      await user.selectOptions(field(1, "state"), "Fault");
      expect(blocks()[0]).toHaveClass("bp-fault-timeline__step--fault");
      expect(blocks()[0]).toHaveTextContent("1 · Fault · No sensor");
      await user.selectOptions(field(1, "state"), "Exact value");
      await user.type(field(1, "value"), "21.5");
      expect(blocks()[0]).toHaveTextContent("1 · Exact value · 21.5");
      expect(blocks()[0]).not.toHaveClass("bp-fault-timeline__step--fault");
    });

    it("says where it ends, loops and starts", async () => {
      const user = userEvent.setup();
      renderTab(makeObj());
      const axis = () => screen.getByRole("list", { name: "Timeline" }).nextElementSibling as HTMLElement;
      expect(axis()).toHaveTextContent("ends after 90 s");
      expect(axis()).not.toHaveTextContent("starts");
      await user.click(screen.getByLabelText("Loop"));
      expect(axis()).toHaveTextContent("loops after 90 s");
      expect(axis()).not.toHaveTextContent("ends after");
      fireEvent.change(screen.getByLabelText("Start offset (s)"), { target: { value: "45" } });
      expect(axis()).toHaveTextContent("0 s · starts 45 s after Start");
    });
  });

  describe("the steps table", () => {
    it("lists where each step starts, summed from the steps before it", async () => {
      const user = userEvent.setup();
      renderTab(makeObj());
      expect(screen.getByRole("columnheader", { name: "Starts at" })).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Add step" }));
      const rows = within(screen.getByRole("table", { name: "Steps" })).getAllByRole("row").slice(1);
      const startsAt = rows.map((row) => within(row).getAllByRole("cell")[4].textContent);
      expect(startsAt).toEqual(["0", "60", "90"]);
      fireEvent.change(field(1, "seconds"), { target: { value: "10" } });
      const after = within(screen.getByRole("table", { name: "Steps" }))
        .getAllByRole("row")
        .slice(1)
        .map((row) => within(row).getAllByRole("cell")[4].textContent);
      expect(after).toEqual(["0", "10", "40"]);
    });

    it("names every row control and keeps the move and delete buttons working", async () => {
      const user = userEvent.setup();
      renderTab(makeObj());
      for (const what of ["state", "seconds"]) {
        expect(field(1, what)).toBeInTheDocument();
        expect(field(2, what)).toBeInTheDocument();
      }
      expect(screen.getByRole("button", { name: "Move step 1 up" })).toBeDisabled();
      expect(screen.getByRole("button", { name: "Move step 2 down" })).toBeDisabled();
      await user.click(screen.getByRole("button", { name: "Move step 2 up" }));
      expect(field(1, "state")).toHaveValue("high-alarm");
      expect(field(2, "state")).toHaveValue("normal");
      await user.click(screen.getByRole("button", { name: "Delete step 2" }));
      expect(screen.queryByLabelText("Step 2 state")).not.toBeInTheDocument();
      expect(field(1, "state")).toHaveValue("high-alarm");
    });

    it("shows a reliability or value control only for the step that needs one", async () => {
      const user = userEvent.setup();
      renderTab(makeObj());
      const middle = (n: number) => within(screen.getAllByRole("row")[n]).getAllByRole("cell")[2];
      expect(middle(1)).toHaveTextContent("—");
      await user.selectOptions(field(1, "state"), "Exact value");
      expect(field(1, "value")).toHaveAttribute("type", "number");
      expect(middle(1)).not.toHaveTextContent("—");
      expect(middle(2)).toHaveTextContent("—");
    });

    it("gives a binary exact value an active or inactive select", async () => {
      const user = userEvent.setup();
      renderTab(makeObj({ object_type: "binary-value" }));
      await user.selectOptions(field(1, "state"), "Exact value");
      expect(field(1, "value").tagName).toBe("SELECT");
      expect(field(1, "value")).toHaveValue("active");
    });

    it("gives a multi-state alarm step an alarm state number", () => {
      renderTab(
        makeObj({ object_type: "multi-state-value", fault_sequence: { ...SEQUENCE, steps: [{ state: "alarm", seconds: 10 }] } })
      );
      expect(field(1, "alarm state number")).toHaveAttribute("type", "number");
    });
  });

  describe("the step that is running", () => {
    const STARTED = "2026-11-27T14:03:07+00:00";
    const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    const blocks = () => within(screen.getByRole("list", { name: "Timeline" })).getAllByRole("listitem");
    const rows = () => screen.getAllByRole("row").slice(1);
    const meter = () => screen.getByRole("meter", { name: "Step progress" });
    const playing = (extra: Partial<FaultSequenceStatus> = {}) =>
      withStatus({ running: true, step: 1, step_started_at: STARTED, step_elapsed_s: 15, ...extra });
    // The shaded share of the first block, in percent.
    const elapsedShare = () =>
      parseFloat(blocks()[0].querySelector<HTMLElement>(".bp-fault-timeline__elapsed")!.style.getPropertyValue("--elapsed"));
    const nothingMarked = () => {
      expect(blocks().some((b) => b.hasAttribute("aria-current"))).toBe(false);
      expect(rows().some((r) => r.hasAttribute("data-selected") || r.hasAttribute("aria-current"))).toBe(false);
      expect(screen.queryByRole("meter")).not.toBeInTheDocument();
    };

    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
    });
    afterEach(() => {
      // Spies on the fake timer functions go first: real timers can't come back over a spy.
      vi.restoreAllMocks();
      vi.useRealTimers();
    });

    it("outlines the step, shades its elapsed part and marks its row", async () => {
      renderTab(playing());
      expect(blocks()[0]).toHaveAttribute("aria-current", "step");
      expect(blocks()[0]).toHaveClass("bp-fault-timeline__step--now");
      expect(blocks()[1]).not.toHaveAttribute("aria-current");
      expect(elapsedShare()).toBeCloseTo(25, 0);
      expect(blocks()[1].querySelector(".bp-fault-timeline__elapsed")).toBeNull();
      expect(rows()[0]).toHaveAttribute("data-selected");
      expect(rows()[0]).toHaveAttribute("aria-current", "step");
      expect(rows()[1]).not.toHaveAttribute("data-selected");
      expect(rows()[1]).not.toHaveAttribute("aria-current");
      expect(meter()).toHaveAttribute("aria-valuetext", "15 of 60 s");

      await advance(5000);
      expect(elapsedShare()).toBeCloseTo(33.3, 0);
      expect(meter()).toHaveAttribute("aria-valuetext", "20 of 60 s");
    });

    it("counts the step from the elapsed seconds the server gave, not from its device-clock stamp", () => {
      // A stamp a year in the past would fill the step if it were what counted.
      renderTab(playing({ step_started_at: "2025-01-01T00:00:00+00:00", step_elapsed_s: 6 }));
      expect(meter()).toHaveAttribute("aria-valuetext", "6 of 60 s");
    });

    it("follows the running step to the next one", () => {
      renderTab(playing({ step: 2, step_elapsed_s: 0 }));
      expect(blocks()[0]).not.toHaveAttribute("aria-current");
      expect(blocks()[1]).toHaveAttribute("aria-current", "step");
      expect(rows()[1]).toHaveAttribute("data-selected");
      expect(rows()[1]).toHaveAttribute("aria-current", "step");
    });

    it("keeps the elapsed time inside the step, whatever the server sent", () => {
      const { unmount } = renderTab(playing({ step_elapsed_s: -5 }));
      expect(meter()).toHaveAttribute("aria-valuetext", "0 of 60 s");
      expect(elapsedShare()).toBe(0);
      unmount();
      renderTab(playing({ step_elapsed_s: 100 }));
      expect(meter()).toHaveAttribute("aria-valuetext", "60 of 60 s");
      expect(elapsedShare()).toBe(100);
    });

    it("marks nothing when the sequence is not running", () => {
      renderTab(makeObj());
      nothingMarked();
    });

    it("marks nothing while the draft differs from the saved steps", () => {
      renderTab(playing());
      expect(blocks()[0]).toHaveAttribute("aria-current", "step");
      fireEvent.click(screen.getByRole("button", { name: "Add step" }));
      expect(blocks()).toHaveLength(3);
      expect(blocks().some((b) => b.hasAttribute("aria-current"))).toBe(false);
      expect(rows().some((r) => r.hasAttribute("data-selected"))).toBe(false);
    });

    it("marks nothing on a stopped device", async () => {
      vi.mocked(liveApi.object).mockRejectedValue(new ApiError("device 599002 is not running", 409));
      renderTab(playing());
      await screen.findByText("Plays once the device runs");
      nothingMarked();
      expect(screen.getByText("Device stopped")).toHaveClass("bp-pill");
    });

    it("marks nothing on a device that has to be restarted first", async () => {
      vi.mocked(liveApi.object).mockRejectedValue(new ApiError("restart the device to apply its changes", 409));
      renderTab(playing());
      expect(await screen.findByText("Not playing")).toHaveClass("bp-pill");
      nothingMarked();
      expect(screen.queryByText(/^Next:/)).not.toBeInTheDocument();
    });

    it("shows no shading or progress while it waits", () => {
      renderTab(playing({ waiting: "out-of-service" }));
      expect(blocks()[0].querySelector(".bp-fault-timeline__elapsed")).toBeNull();
      expect(screen.queryByRole("meter")).not.toBeInTheDocument();
    });

    it("gives every block its full label as a tooltip", () => {
      renderTab(makeObj());
      expect(blocks()[1]).toHaveAttribute("title", "2 · High alarm, 60–90 s");
    });

    describe("its clock", () => {
      // The 1 s intervals the shading and the meter each start.
      const clockIds = (spy: { mock: { calls: unknown[][]; results: { value: unknown }[] } }) =>
        spy.mock.calls.flatMap((call, i) => (call[1] === 1000 ? [spy.mock.results[i].value] : []));

      it("ticks in the shading and the meter and stops when the sequence stops", () => {
        const set = vi.spyOn(window, "setInterval");
        const clear = vi.spyOn(window, "clearInterval");
        const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        const view = renderTab(playing(), client);
        const ids = clockIds(set);
        expect(ids).toHaveLength(2);
        view.rerender(
          <QueryClientProvider client={client}>
            <FaultInjectionTab deviceId={599002} obj={makeObj()} />
          </QueryClientProvider>
        );
        expect(screen.queryByRole("meter")).not.toBeInTheDocument();
        const cleared = clear.mock.calls.map((call) => call[0]);
        for (const id of ids) expect(cleared).toContain(id);
      });

      it("stops once the step's time is used up", async () => {
        const set = vi.spyOn(window, "setInterval");
        const clear = vi.spyOn(window, "clearInterval");
        renderTab(playing({ step_elapsed_s: 58 }));
        const ids = clockIds(set);
        expect(ids.length).toBeGreaterThan(0);
        expect(clear.mock.calls.map((call) => call[0])).not.toContain(ids[0]);
        await advance(3000);
        expect(meter()).toHaveAttribute("aria-valuetext", "60 of 60 s");
        const cleared = clear.mock.calls.map((call) => call[0]);
        for (const id of ids) expect(cleared).toContain(id);
      });

      it("never starts for a step that is already used up", () => {
        const set = vi.spyOn(window, "setInterval");
        renderTab(playing({ step_elapsed_s: 100 }));
        expect(clockIds(set)).toHaveLength(0);
      });
    });
  });

  describe("the Run card", () => {
    const run = () => within(screen.getByRole("region", { name: "Run" }));

    it("holds the status, Start and Remove sequence, and not the step editing", () => {
      renderTab(makeObj());
      expect(run().getByRole("heading", { name: "Run" })).toBeInTheDocument();
      expect(run().getByText("Not running", { selector: ".bp-pill" })).toBeInTheDocument();
      expect(run().getByRole("status")).toHaveTextContent("Not running");
      expect(run().getByRole("button", { name: "Start" })).toBeInTheDocument();
      expect(run().getByRole("button", { name: "Remove sequence" })).toBeInTheDocument();
      expect(run().queryByRole("button", { name: "Stop" })).not.toBeInTheDocument();
      expect(run().queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
      expect(run().queryByRole("button", { name: "Add step" })).not.toBeInTheDocument();
    });

    it("shows Running with Restart and Stop while a sequence plays", () => {
      renderTab(withStatus({ running: true, step: 1, step_started_at: "2026-11-27T14:03:07+00:00" }));
      expect(run().getByText("Running")).toHaveClass("bp-pill--ok");
      expect(run().getByRole("status")).toHaveTextContent("Step 1 of 2 since 14:03:07 UTC");
      expect(run().getByRole("button", { name: "Restart" })).toBeInTheDocument();
      expect(run().getByRole("button", { name: "Stop" })).toBeInTheDocument();
      expect(run().getByText("Next: step 2, High alarm for 30 s")).toBeInTheDocument();
    });

    it("says Stopped once to the eye, keeping the status line for screen readers", () => {
      renderTab(withStatus({ stopped_reason: "stopped" }));
      expect(run().getByText("Stopped", { selector: ".bp-pill" })).toBeInTheDocument();
      expect(run().getByRole("status")).toHaveTextContent("Stopped");
      expect(run().getByRole("status")).toHaveClass("bp-visually-hidden");
    });

    it("says Not running once to the eye", () => {
      renderTab(makeObj());
      expect(run().getByRole("status")).toHaveClass("bp-visually-hidden");
    });

    it("shows a status line that says more than the pill", () => {
      renderTab(withStatus({ stopped_reason: "ended" }));
      expect(run().getByText("Not running", { selector: ".bp-pill" })).toBeInTheDocument();
      expect(run().getByRole("status")).toHaveTextContent("Stopped: ended");
      expect(run().getByRole("status")).not.toHaveClass("bp-visually-hidden");
    });

    it("tells a multi-state point's blank alarm state number", () => {
      const { unmount } = renderTab(makeObj());
      expect(screen.queryByText(/blank means the first alarm value/)).not.toBeInTheDocument();
      unmount();
      renderTab(makeObj({ object_type: "multi-state-value" }));
      expect(screen.getByText(/Alarm state number: blank means the first alarm value/)).toBeInTheDocument();
    });

    it("holds the callouts and the unsaved-changes note", async () => {
      const user = userEvent.setup();
      renderTab(withStatus({ misfits: ["step 2: no alarming"], warnings: ["a Schedule writes this point"] }));
      expect(run().getByText("step 2: no alarming")).toBeInTheDocument();
      expect(run().getByText("a Schedule writes this point")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Add step" }));
      expect(run().getByText("Save the changes before starting.")).toBeInTheDocument();
    });
  });
});

describe("FaultInjectionTab layout", () => {
  it("puts the steps in main, and the Run card then the priority array in the right column", async () => {
    vi.mocked(liveApi.object).mockReset().mockRejectedValue(new Error("not under test"));
    const obj = makeObj();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <OnObjectPage obj={obj} tab="fault-injection">
          <FaultInjectionTab deviceId={599002} obj={obj} />
        </OnObjectPage>
      </QueryClientProvider>
    );
    const run = screen.getByRole("region", { name: "Run" });
    const array = await screen.findByLabelText("Priority array");
    expect(inAside(run)).toBe(true);
    expect(inAside(array)).toBe(true);
    expect(run.compareDocumentPosition(array) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(inMain(screen.getByLabelText("Step 1 state"))).toBe(true);
    expect(inMain(screen.getByRole("button", { name: "Add step" }))).toBe(true);
    expect(screen.queryByRole("region", { name: "This object" })).toBeNull();
  });
});
