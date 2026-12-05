import { useMutation, useQueryClient } from "@tanstack/react-query";
import { engineApi } from "../api/endpoints";
import type { DeviceSummary, RestartAllResult } from "../api/types";
import { errorMessage, type Notice } from "./Banner";
import Button from "./Button";

function devices(n: number) {
  return `${n} running device${n === 1 ? "" : "s"}`;
}

// Not every engine error names its device, so each failure leads with the
// device's name (from the page's device list), or its id without one.
function resultNotice({ restarted, failed }: RestartAllResult, nameOf: (id: number) => string): Notice {
  if (failed.length === 0) {
    return restarted.length === 0
      ? { type: "ok", message: "No devices are running." }
      : { type: "ok", message: `restarted ${devices(restarted.length)}` };
  }
  const total = restarted.length + failed.length;
  return {
    type: "error",
    message: `restarted ${restarted.length} of ${devices(total)}: ${failed.map((f) => `${nameOf(f.device_id)}: ${f.error}`).join("; ")}`,
  };
}

// Settings only read when a device starts (network role, BBMD peers) need
// every running device restarted; stopped and crashed ones are left alone.
export default function RestartAllButton({
  onNotice,
  disabled = false,
}: {
  onNotice: (notice: Notice) => void;
  disabled?: boolean;
}) {
  const queryClient = useQueryClient();
  const restartAll = useMutation({
    mutationFn: engineApi.restartAll,
    onSuccess: (result) => {
      const known = queryClient.getQueryData<DeviceSummary[]>(["devices"]) ?? [];
      const nameOf = (id: number) => known.find((d) => d.id === id)?.name ?? `device ${id}`;
      onNotice(resultNotice(result, nameOf));
    },
    onError: (err) => onNotice({ type: "error", message: errorMessage(err) }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["engineStatus"] }),
  });

  return (
    <Button
      type="button"
      disabled={restartAll.isPending || disabled}
      onClick={() => restartAll.mutate()}
      title={
        disabled
          ? "No devices are running."
          : "Restart every running device."
      }
    >
      {restartAll.isPending ? "Restarting…" : "Restart all running devices"}
    </Button>
  );
}
