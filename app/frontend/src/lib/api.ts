import type {
  AlbumDetail,
  AlbumQuality,
  ArtistDetail,
  Destination,
  GroupPage,
  Job,
  JobFile,
  LogLine,
  MediaServer,
  MediaServerTest,
  OtherReleases,
  ReleaseGroup,
  SearchResults,
  SessionInfo,
  Settings,
  Storefront,
  Status,
} from "./types";
import { isRestricted, type Access } from "./access";
import { fileChoices } from "./files";

/** An error whose message is safe to show to the user. */
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly body?: unknown) {
    super(message);
  }
}

// A 401 marked `login` is Calavera's own login: the session ended (signed
// out elsewhere, the password changed), and the page reloads to its sign-in.
// Any other 401, or a redirect, comes from a login in front of Calavera (a
// proxy such as oauth2-proxy or Authelia): the sign-in there has ended.
export const SIGNED_OUT = "You were signed out. Reload the page to sign in again.";
let signedOutListener: () => void = () => undefined;

/** Call `listener` when a request finds the sign-in in front of Calavera ended. */
export function whenSignedOut(listener: () => void): void {
  signedOutListener = listener;
}

const isSignedOut = (response: Response) => response.status === 401 || response.type === "opaqueredirect";

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      redirect: "manual", // a redirect is a login page; see SIGNED_OUT
    });
  } catch {
    throw new ApiError("The server could not be reached. Is it still running?", 0);
  }
  const data = response.type === "opaqueredirect" ? null : await response.json().catch(() => null);
  if (response.status === 401 && data && data.login === true) {
    location.reload();
    throw new ApiError("Sign in again.", 401);
  }
  // A wrong password or setup code is a 401 too, with a message of its own.
  const refused = path.startsWith("/auth/") && data && typeof data.error === "string";
  if (isSignedOut(response) && !refused) {
    signedOutListener();
    throw new ApiError(SIGNED_OUT, 401);
  }
  if (!response.ok) {
    const message = (data && typeof data.error === "string" && data.error) || `Request failed (${response.status}).`;
    throw new ApiError(message, response.status, data);
  }
  return data as T;
}

// Reloading a page is a request for the latest: the catalogue calls of the
// reloaded page ask Apple afresh instead of using Calavera's short memory.
// It ends with the first move to another page: Layout reports that, but only
// after the new page has made its first calls, hence the address check too.
const reloadedAt = location.pathname + location.search;
let reloaded = (performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined)?.type === "reload";

export function leftReloadedPage(): void {
  reloaded = false;
}

const onReloadedPage = () => reloaded && location.pathname + location.search === reloadedAt;

/** The query string of a catalogue call. `fresh` asks Apple even if the answer is remembered. */
function query(params: Record<string, string | undefined>, fresh?: boolean): string {
  const all = { ...params, fresh: fresh || onReloadedPage() ? "1" : undefined };
  const pairs = Object.entries(all).filter((pair): pair is [string, string] => Boolean(pair[1]));
  return pairs.length ? `?${new URLSearchParams(pairs)}` : "";
}

export interface AddJobsResponse {
  added: Job[];
  rejected: { url: string; error: string }[];
}

export interface AuthState {
  /** false: no login of Calavera's own (LOGIN=off). */
  enabled: boolean;
  /** Whether a password is set; until then, the first one needs the setup code. */
  configured: boolean;
  /** The password comes from .env and cannot be changed in the UI. */
  from_env: boolean;
  signed_in: boolean;
  /** Of this browser; null when it is not signed in. */
  access: Access | null;
  /** Restricted access, and not known yet whose browser this is. */
  ask_name: boolean;
  /** Opened where a proxy allows restricted access only. */
  restricted_only: boolean;
  /** This Calavera's name (Settings, Appearance); empty: Calavera. */
  name: string;
  /** The accent colour's hue (Settings, Appearance); null: monochrome. */
  accent: number | null;
}

/** The password for restricted access. */
export interface RestrictedState {
  on: boolean;
  /** Set in .env (RESTRICTED_PASSWORD): it can't be changed in the UI. */
  from_env: boolean;
  /** false with LOGIN=off. */
  available: boolean;
}

export const api = {
  authState: () => request<AuthState>("GET", "/auth"),
  setUp: (code: string, password: string) => request<unknown>("POST", "/auth/setup", { code, password }),
  checkSetupCode: (code: string) => request<unknown>("POST", "/auth/setup-code", { code }),
  signIn: (password: string) => request<unknown>("POST", "/auth/login", { password }),
  setPerson: (name: string) => request<unknown>("PUT", "/auth/person", { name }),
  signOut: () => request<unknown>("POST", "/auth/logout"),
  changePassword: (current: string, next: string) => request<unknown>("POST", "/auth/password", { current, new: next }),

  restricted: () => request<RestrictedState>("GET", "/auth/restricted"),
  setRestricted: (password: string) => request<RestrictedState>("PUT", "/auth/restricted", { password }),
  removeRestricted: () => request<RestrictedState>("DELETE", "/auth/restricted"),

  sessions: () => request<{ sessions: SessionInfo[] }>("GET", "/auth/sessions").then((r) => r.sessions),
  renameSession: (id: string, name: string, person?: string) => request<unknown>("PUT", `/auth/sessions/${id}`, { name, person }),
  endSession: (id: string) => request<unknown>("DELETE", `/auth/sessions/${id}`),
  /** Sign out every browser but this one. */
  endOtherSessions: () => request<{ ended: number }>("DELETE", "/auth/sessions"),

  health: () => request<unknown>("GET", "/health"),
  status: () => request<Status>("GET", "/status"),
  mediaServer: () => request<MediaServer>("GET", "/media-server"),
  /** Tests the details and saves them if they work; an empty password keeps the saved one. */
  saveMediaServer: (url: string, user: string, password: string) =>
    request<MediaServer & { server: string; version: string }>("PUT", "/media-server", { url, user, password }),
  removeMediaServer: () => request<MediaServer>("DELETE", "/media-server"),
  testMediaServer: () => request<MediaServerTest>("POST", "/media-server/test"),
  scanMediaServer: () => request<{ ok: true }>("POST", "/media-server/scan"),

  jobs: () => request<{ jobs: Job[] }>("GET", "/jobs").then((r) => r.jobs),
  job: (id: string) => request<{ job: Job; log: LogLine[] }>("GET", `/jobs/${id}`),
  /**
   * Queue links. `trackIds` (for a single album link) limits the job to
   * those songs. With restricted access, this browser's choice of files goes
   * along. Resolves with both lists even when every link was rejected.
   */
  addJobs: async (urls: string[], trackIds?: string[], destination: Destination = "library"): Promise<AddJobsResponse> => {
    const body = {
      ...(trackIds ? { items: urls.map((url) => ({ url, track_ids: trackIds, destination })) } : { urls, destination }),
      ...(isRestricted() && { files: fileChoices() }),
    };
    try {
      return await request<AddJobsResponse>("POST", "/jobs", body);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && e.body && typeof e.body === "object" && "rejected" in e.body) {
        return e.body as AddJobsResponse;
      }
      throw e;
    }
  },
  cancelJob: (id: string) => request<unknown>("POST", `/jobs/${id}/cancel`),
  retryJob: (id: string) => request<unknown>("POST", `/jobs/${id}/retry`),
  /** Import what the job has or can still get, adding to an existing album folder. */
  importJob: (id: string) => request<unknown>("POST", `/jobs/${id}/import`),
  discardFiles: (id: string) => request<unknown>("DELETE", `/jobs/${id}/files`),
  discardKept: () => request<{ discarded: number }>("POST", "/staging/discard-kept"),
  removeJob: (id: string) => request<unknown>("DELETE", `/jobs/${id}`),
  /** A ready job's files one by one, for when the whole download did not work out. */
  jobFiles: (id: string) => request<{ files: JobFile[] }>("GET", `/jobs/${id}/files`).then((r) => r.files),
  /** Addresses the browser opens itself (a link), so the file streams to disk. */
  downloadUrl: (id: string) => `/api/jobs/${id}/download`,
  fileUrl: (id: string, index: number) => `/api/jobs/${id}/files/${index}`,

  settings: () => request<{ settings: Settings; defaults: Settings }>("GET", "/settings"),
  saveSettings: (settings: Partial<Settings>) =>
    request<{ settings: Settings }>("PUT", "/settings", settings).then((r) => r.settings),

  login: (email: string, password: string) => request<unknown>("POST", "/account/login", { email, password }),
  /** Deletes the Apple session from the server. */
  signOutOfApple: () => request<unknown>("POST", "/account/logout"),
  submitCode: (code: string) => request<unknown>("POST", "/account/code", { code }),

  /** The wrapper's last log lines. */
  accountLog: () => request<{ lines: string[] }>("GET", "/account/log").then((r) => r.lines),

  storefronts: () => request<{ storefronts: Storefront[]; stale_since: number | null }>("GET", "/catalog/storefronts"),
  search: (q: string, fresh?: boolean) => request<SearchResults>("GET", `/catalog/search${query({ q }, fresh)}`),
  album: (id: string, storefront?: string) =>
    request<AlbumDetail>("GET", `/catalog/albums/${encodeURIComponent(id)}${query({ sf: storefront })}`),
  albumQuality: (id: string, storefront?: string) =>
    request<{ quality: AlbumQuality | null }>("GET", `/catalog/albums/${encodeURIComponent(id)}/quality${query({ sf: storefront })}`),
  albumOtherRelease: (id: string, storefront?: string) =>
    request<{ other_release: boolean }>("GET", `/catalog/albums/${encodeURIComponent(id)}/other-release${query({ sf: storefront })}`),
  artist: (id: string) => request<ArtistDetail>("GET", `/catalog/artists/${encodeURIComponent(id)}${query({})}`),
  artistGroup: (id: string, group: ReleaseGroup | "all", offset: number) =>
    request<GroupPage>("GET", `/catalog/artists/${encodeURIComponent(id)}/groups/${group}${query({ offset: String(offset) })}`),
  artistOthers: (id: string) => request<OtherReleases>("GET", `/catalog/artists/${encodeURIComponent(id)}/others${query({})}`),
};
