import { useState } from "react";
import { api, ApiError } from "../api";
import { useHasLibrary, useStore } from "../store";

/**
 * Whether an album or song is queued, running, owned or ready, and a way to
 * queue it: into the library, or (without one, in the kiosk edition) as a
 * download to the device, which the browser saves once it is ready.
 * `ready`: the files wait for this device; `saveUrl` gets them.
 */
export function useQueueItem(url: string, appleId: string, inLibrary?: string | null) {
  const { jobs, notify, expectDownload } = useStore();
  const hasLibrary = useHasLibrary();
  const destination = hasLibrary ? "library" : "device";
  const [busy, setBusy] = useState(false);
  // Only jobs for this destination: a download to the device does not make it owned.
  const job = jobs.find((j) => j.apple_id === appleId && (j.options.destination ?? "library") === destination);
  const state: "queued" | "running" | "owned" | "ready" | "available" =
    job?.status === "queued" ? "queued"
    : job?.status === "running" ? "running"
    : !hasLibrary ? (job?.status === "ready" && job.has_files && !job.fetched_at ? "ready" : "available")
    : inLibrary || job?.status === "done" ? "owned" : "available";

  async function add() {
    setBusy(true);
    try {
      const result = await api.addJobs([url], undefined, destination);
      if (result.rejected.length) notify(result.rejected[0].error, "error");
      if (destination === "device") expectDownload(result.added.map((j) => j.id));
    } catch (e) {
      notify(e instanceof ApiError ? e.message : "Could not add that to the queue.", "error");
    } finally {
      setBusy(false);
    }
  }
  const saveUrl = job ? api.downloadUrl(job.id) : "";
  return { state, job, busy, add, hasLibrary, saveUrl };
}
