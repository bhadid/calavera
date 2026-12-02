import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, whenSignedOut } from "./api";
import type { Job, ServerEvent, Status } from "./types";

type LogListener = (line: string, ts: number) => void;
type ToastKind = "info" | "error" | "success";
/** A link in a toast: a file to save (a link, so the tap counts as the user's). */
interface ToastAction {
  label: string;
  href: string;
}
interface ToastOptions {
  action?: ToastAction;
  /** Stays until dismissed or closed with closeToast. */
  sticky?: boolean;
  /** A later toast with the same key replaces this one; see closeToast. */
  key?: string;
}
interface Toast extends ToastOptions {
  id: number;
  kind: ToastKind;
  message: string;
}

interface Store {
  jobs: Job[];
  jobsLoaded: boolean;
  status: Status | null;
  /** True while the live connection to the server is up. */
  connected: boolean;
  /** True once a request found the sign-in in front of Calavera ended (see api.ts). */
  signedOut: boolean;
  refreshStatus: () => void;
  /** Receive live log lines of one job. Returns an unsubscribe function. */
  onLog: (jobId: string, listener: LogListener) => () => void;
  notify: (message: string, kind?: ToastKind, options?: ToastOptions) => void;
  toasts: Toast[];
  dismiss: (id: number) => void;
  /** Close the toast given this key, if it is still there. */
  closeToast: (key: string) => void;
  /**
   * Jobs this tab asked to download to the device: the browser saves each
   * one by itself once it is ready (see StoreProvider).
   */
  expectDownload: (ids: string[]) => void;
}

const StoreContext = createContext<Store | null>(null);

export function useStore(): Store {
  const store = useContext(StoreContext);
  if (!store) throw new Error("useStore must be used inside <StoreProvider>");
  return store;
}

/**
 * Why nothing can be added to the library right now (for example, its drive
 * is not mounted), or null. Adding is then disabled, with this as the reason;
 * downloads to the device still work.
 */
export function useLibraryProblem(): string | null {
  const { status } = useStore();
  if (!status?.library || status.library.ok) return null;
  return status.library.problem ?? "The music library is not available.";
}

/**
 * Whether this Calavera has a music library: false in the kiosk edition,
 * where everything that concerns the library is left out and adding
 * downloads to the device. Until the status is known: true.
 */
export function useHasLibrary(): boolean {
  const { status } = useStore();
  return status ? status.library !== null : true;
}

// The downloads this tab started, and those it already tried to save. In
// sessionStorage: a reload keeps them, and other tabs (or another device)
// do not save what this one asked for.
const DOWNLOADS = "calavera.downloads";
const SAVED = "calavera.saved";

function readIds(key: string): Set<string> {
  try {
    const list: unknown = JSON.parse(sessionStorage.getItem(key) ?? "[]");
    return new Set(Array.isArray(list) ? list.filter((id): id is string => typeof id === "string") : []);
  } catch {
    return new Set();
  }
}

function writeIds(key: string, ids: Set<string>): void {
  try {
    sessionStorage.setItem(key, JSON.stringify([...ids]));
  } catch {
    // Storage off (private mode): this tab still saves until it is reloaded.
  }
}

/** Have the browser save a file, as if a download link was tapped. */
function saveFile(href: string): void {
  const link = document.createElement("a");
  link.href = href;
  link.download = "";
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
}

const waitsForDevice = (job: Job) => job.status === "ready" && job.has_files && !job.fetched_at;
const titleOf = (job: Job) => job.title || (job.kind === "album" ? "Your album" : "Your song");

export function StoreProvider({ children }: { children: ReactNode }) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobsLoaded, setJobsLoaded] = useState(false);
  const [status, setStatus] = useState<Status | null>(null);
  const [connected, setConnected] = useState(false);
  const [signedOut, setSignedOut] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const logListeners = useRef(new Map<string, Set<LogListener>>());
  const nextToast = useRef(1);
  // The last known status of each job, to notice one becoming ready.
  const lastStatus = useRef(new Map<string, Job["status"]>());

  const dismiss = useCallback((id: number) => setToasts((all) => all.filter((t) => t.id !== id)), []);
  const closeToast = useCallback((key: string) => setToasts((all) => all.filter((t) => t.key !== key)), []);
  const notify = useCallback(
    (message: string, kind: ToastKind = "info", options: ToastOptions = {}) => {
      const id = nextToast.current++;
      setToasts((all) => [...all.filter((t) => !options.key || t.key !== options.key).slice(-3), { id, kind, message, ...options }]);
      if (!options.sticky) window.setTimeout(() => dismiss(id), kind === "error" ? 9000 : 5000);
    },
    [dismiss],
  );

  // Downloads to the device started in this tab save themselves once ready.
  // The browser may hold back a download no tap started (Safari on iPhone,
  // or Chrome asking about several downloads), and the page cannot tell, so
  // a toast with a Save link stays until the server has sent the file.
  const mine = useRef(readIds(DOWNLOADS));
  const saved = useRef(readIds(SAVED));
  const expectDownload = useCallback((ids: string[]) => {
    ids.forEach((id) => {
      mine.current.add(id);
      saved.current.delete(id); // a retried job saves again
    });
    writeIds(DOWNLOADS, mine.current);
    writeIds(SAVED, saved.current);
  }, []);
  const forget = useCallback(
    (id: string) => {
      closeToast(id);
      if (!mine.current.delete(id)) return;
      saved.current.delete(id);
      writeIds(DOWNLOADS, mine.current);
      writeIds(SAVED, saved.current);
    },
    [closeToast],
  );
  /** What a job's new state means for this tab; `before` is its last known status. */
  const consider = useCallback(
    (job: Job, before: Job["status"] | undefined) => {
      const becameReady = job.status === "ready" && before !== undefined && before !== "ready";
      if (!mine.current.has(job.id)) {
        if (becameReady) notify(`${titleOf(job)} is ready. Download it from the Queue.`, "success");
        return;
      }
      if (job.status === "queued" || job.status === "running") return;
      if (!waitsForDevice(job)) {
        if ((job.status === "failed" || job.status === "interrupted") && (before === "queued" || before === "running")) {
          notify(`${titleOf(job)}: ${job.error || "the download failed."}`, "error");
        }
        forget(job.id); // sent, expired, failed or canceled: nothing more to save
        return;
      }
      const action = { label: "Save", href: api.downloadUrl(job.id) };
      if (saved.current.has(job.id)) {
        // Tried before this reload; once is enough without a tap.
        notify(`${titleOf(job)} is ready to save.`, "success", { action, sticky: true, key: job.id });
        return;
      }
      saved.current.add(job.id);
      writeIds(SAVED, saved.current);
      saveFile(action.href);
      notify(`Saving ${titleOf(job)}. If nothing happens, tap Save.`, "success", { action, sticky: true, key: job.id });
    },
    [notify, forget],
  );

  useEffect(() => whenSignedOut(() => setSignedOut(true)), []);

  const refreshStatus = useCallback(() => {
    api.status().then(setStatus).catch(() => undefined);
  }, []);

  // Live job updates. The browser reconnects by itself; on every (re)connect
  // the full list is reloaded so nothing missed while offline stays stale.
  //
  // A browser opens at most six connections to a site over plain HTTP, and
  // each open stream holds one. So a tab in the background closes its stream
  // and opens it again when shown: otherwise a few open tabs use up all six,
  // and every further request waits (pages stop loading).
  //
  // Signed out (a login in front of Calavera ended), the stream stays closed:
  // the browser would otherwise retry it every few seconds until a reload.
  useEffect(() => {
    if (signedOut) return;
    let source: EventSource | null = null;
    const load = () =>
      api
        .jobs()
        .then((list) => {
          const known = new Set(list.map((j) => j.id));
          [...mine.current].filter((id) => !known.has(id)).forEach(forget);
          list.forEach((j) => {
            consider(j, lastStatus.current.get(j.id));
            lastStatus.current.set(j.id, j.status);
          });
          setJobs(list);
          setJobsLoaded(true);
        })
        .catch(() => undefined);
    const open = () => {
      if (source) return;
      const stream = new EventSource("/api/events");
      source = stream;
      stream.onopen = () => {
        setConnected(true);
        load();
      };
      stream.onerror = () => {
        if (source !== stream) return;
        setConnected(false);
        // An event stream cannot see why it failed; a plain request can.
        api.health().catch(() => undefined);
      };
      stream.onmessage = (message) => {
        const event = JSON.parse(message.data) as ServerEvent;
        if (event.type === "job") {
          const before = lastStatus.current.get(event.job.id);
          lastStatus.current.set(event.job.id, event.job.status);
          consider(event.job, before);
          setJobs((all) => {
            const index = all.findIndex((j) => j.id === event.job.id);
            if (index === -1) return [event.job, ...all];
            const copy = all.slice();
            copy[index] = event.job;
            return copy;
          });
        } else if (event.type === "removed") {
          forget(event.id);
          setJobs((all) => all.filter((j) => j.id !== event.id));
        } else if (event.type === "log") {
          logListeners.current.get(event.id)?.forEach((listener) => listener(event.line, event.ts));
        }
      };
    };
    // Closed on purpose, not lost: "connected" keeps its value, so no
    // "reconnecting" note shows while the tab comes back.
    const close = () => {
      source?.close();
      source = null;
    };
    const onVisibility = () => (document.visibilityState === "hidden" ? close() : open());
    load(); // do not depend on the event stream for the first paint
    if (document.visibilityState !== "hidden") open();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      close();
    };
  }, [consider, forget, signedOut]);

  // Status changes slowly, except during a sign-in.
  // An expired session changes only when the user signs in, which makes it busy.
  const busy =
    status?.wrapper.login.state === "running" ||
    status?.wrapper.login.state === "awaiting_2fa" ||
    (!status?.wrapper.ready && status?.wrapper.auth.ok !== false);
  useEffect(() => {
    if (signedOut) return;
    refreshStatus();
    const timer = window.setInterval(refreshStatus, busy ? 2000 : 15000);
    return () => window.clearInterval(timer);
  }, [refreshStatus, busy, signedOut]);

  const onLog = useCallback((jobId: string, listener: LogListener) => {
    const listeners = logListeners.current;
    if (!listeners.has(jobId)) listeners.set(jobId, new Set());
    listeners.get(jobId)!.add(listener);
    return () => {
      listeners.get(jobId)?.delete(listener);
    };
  }, []);

  const value = useMemo(
    () => ({ jobs, jobsLoaded, status, connected, signedOut, refreshStatus, onLog, notify, toasts, dismiss, closeToast, expectDownload }),
    [jobs, jobsLoaded, status, connected, signedOut, refreshStatus, onLog, notify, toasts, dismiss, closeToast, expectDownload],
  );
  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>;
}
