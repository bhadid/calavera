import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, whenSignedOut } from "./api";
import type { Job, ServerEvent, Status } from "./types";

type LogListener = (line: string, ts: number) => void;
type ToastKind = "info" | "error" | "success";
interface Toast {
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
  notify: (message: string, kind?: ToastKind) => void;
  toasts: Toast[];
  dismiss: (id: number) => void;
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
  const notify = useCallback(
    (message: string, kind: ToastKind = "info") => {
      const id = nextToast.current++;
      setToasts((all) => [...all.slice(-3), { id, kind, message }]);
      window.setTimeout(() => dismiss(id), kind === "error" ? 9000 : 5000);
    },
    [dismiss],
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
          list.forEach((j) => lastStatus.current.set(j.id, j.status));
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
          if (event.job.status === "ready" && before && before !== "ready") {
            notify(`${event.job.title || "Your download"} is ready. Download it from the Queue.`, "success");
          }
          setJobs((all) => {
            const index = all.findIndex((j) => j.id === event.job.id);
            if (index === -1) return [event.job, ...all];
            const copy = all.slice();
            copy[index] = event.job;
            return copy;
          });
        } else if (event.type === "removed") {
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
  }, [notify, signedOut]);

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
    () => ({ jobs, jobsLoaded, status, connected, signedOut, refreshStatus, onLog, notify, toasts, dismiss }),
    [jobs, jobsLoaded, status, connected, signedOut, refreshStatus, onLog, notify, toasts, dismiss],
  );
  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>;
}
