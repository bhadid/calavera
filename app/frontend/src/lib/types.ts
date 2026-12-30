import type { Access } from "./access";

export type JobStatus = "queued" | "running" | "done" | "ready" | "skipped" | "failed" | "canceled" | "interrupted";

/** Where a job puts what it downloads: the library, or staging for the browser to fetch. */
export type Destination = "library" | "device";

export interface JobResult {
  status: "imported" | "exists" | "failed" | "ready";
  message: string;
  path: string;
  artist?: string;
  album?: string;
  tracks?: number;
  format?: string;
  quality?: string[];
  /** Tracks on the album in total; 0 when unknown. */
  album_tracks?: number;
  /** Songs of the album Apple does not offer. */
  unavailable?: number;
}

export interface JobOptions {
  /** Only these songs of the album were asked for. */
  track_ids?: string[];
  merge?: boolean;
  resume?: boolean;
  destination: Destination;
}

/** Colours Apple picked from a cover: its background and four text colours for it. */
export interface ArtworkColors {
  bg: string;
  text: [string, string, string, string];
}

/** One of the artists behind an album or song: enough to link to their page. */
export interface ArtistRef {
  id: string;
  name: string;
}

export interface Job {
  id: string;
  url: string;
  kind: "album" | "song";
  storefront: string;
  apple_id: string;
  title: string;
  artist: string;
  artists: ArtistRef[];
  artwork_url: string;
  /** Missing for jobs from before they were kept. */
  artwork_colors?: ArtworkColors | null;
  status: JobStatus;
  stage: string;
  progress: number;
  detail: string;
  error: string;
  result: JobResult[];
  options: JobOptions;
  /** The browser that added the job (see SessionInfo), also after it signed
   *  out; empty when not known. */
  session_id: string;
  session_name: string;
  /** Added with restricted access: never goes to the library. */
  restricted: boolean;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  /** When the browser got all of a ready job's files; null before. */
  fetched_at: number | null;
  has_files: boolean;
  /** Finished tracks sitting in staging that could still be imported. */
  staged_tracks: number;
  /** Bytes the finished job's files take in staging; 0 without files. */
  files_bytes: number;
}

/** One file of a job that is ready to download. */
export interface JobFile {
  index: number;
  /** "Artist - Album/01 Song.flac" */
  name: string;
  size: number;
}

export interface LogLine {
  ts: number;
  line: string;
}

export type ServerEvent =
  | { type: "job"; job: Job }
  | { type: "removed"; id: string }
  /** A signed-in browser was renamed. */
  | { type: "session"; id: string; name: string }
  | { type: "log"; id: string; line: string; ts: number };

export interface LoginState {
  state: "idle" | "running" | "awaiting_2fa" | "succeeded" | "failed";
  message: string;
  twofa_deadline: number | null;
}

export interface WrapperStatus {
  reachable: boolean;
  phase: "unreachable" | "needs_fix" | "waiting_for_clock" | "no_session" | "starting" | "running" | "logging_in" | "awaiting_2fa";
  session: boolean;
  /** Why the wrapper cannot start, with the command that fixes it (phase "needs_fix"). */
  problem?: string | null;
  /** Why wrapper-lite waits for the server's clock to agree with Apple's (phase "waiting_for_clock"). */
  clock?: string | null;
  ready: boolean;
  regions: string[];
  login: LoginState;
  /** Whether Apple still accepts the session. When it does not, wrapper-lite
   * keeps running and listing storefronts, but downloads fail. */
  auth: { ok: boolean; problem: string | null; since: number | null };
}

export interface Status {
  version: string;
  /** The queue and the settings live in memory: gone after a restart. */
  in_memory: boolean;
  /** This browser's sign-in; null with LOGIN=off. */
  session: { id: string; name: string; access: Access } | null;
  /** When downloads are deleted from the server: see Settings. `days` with a library only. */
  keep: { hours: number; after_download: boolean; days: number | null };
  /** What files are like unless restricted access chose otherwise: see Settings. */
  files: FileSettings;
  wrapper: WrapperStatus;
  /** null without a music library. leftovers: imports interrupted by a crash,
   * left in the library's .calavera-incoming folder. */
  library: { ok: boolean; problem: string | null; free_bytes: number | null; total_bytes: number | null; leftovers: number } | null;
  /** kept (with a library only): files of finished jobs other than downloads waiting for a device. */
  staging: { free_bytes: number | null; total_bytes: number | null; kept_bytes?: number; kept_jobs?: number };
  storefront: string;
}

/** A browser signed in to Calavera. */
export interface SessionInfo {
  id: string;
  /** "Safari on iPhone", until it is renamed. */
  name: string;
  /** Whose browser it is, as they said; only with restricted access, empty until then. */
  person: string;
  access: Access;
  created_at: number;
  seen_at: number;
  /** This browser. */
  current: boolean;
}

/** An Apple Music store and the languages it offers (its default first). */
export interface Storefront {
  id: string;
  name: string;
  default_language: string;
  languages: string[];
}

export const SAMPLE_RATES = [44100, 48000, 96000, 192000] as const;
export const COVER_SIZES = [1400, 3000, 5000] as const;

/** What the downloaded files are like. With restricted access, each browser may choose its own. */
export interface FileSettings {
  flac: boolean;
  max_sample_rate: (typeof SAMPLE_RATES)[number];
  lyrics: boolean;
  cover_size: (typeof COVER_SIZES)[number];
}

export interface Settings extends FileSettings {
  /** This Calavera's name, for every browser; empty: Calavera. */
  name: string;
  /** The accent colour's hue (0-359), for every browser; null: monochrome. */
  accent: number | null;
  language: string;
  storefront: string;
  /** Delete a download for the device shortly after it was downloaded completely. */
  delete_after_download: boolean;
  /** Hours a download for the device waits before its files are deleted otherwise. */
  keep_ready_hours: number;
  /** With a library only (these two). */
  keep_files_days?: number;
  /** Ask the media server to scan the library after each import. */
  scan_after_import?: boolean;
}

export interface Album {
  id: string;
  name: string;
  /** The name as Apple prints it, e.g. "A & B"; `artists` are the people in it. */
  artist: string;
  artists: ArtistRef[];
  artwork: string;
  colors?: ArtworkColors | null;
  url: string;
  track_count: number;
  release_date: string;
  traits: string[];
  explicit: boolean;
  single: boolean;
  /** The record label, if Apple names one. */
  label?: string;
  /** Outside Apple's grouping: the group the release belongs to. */
  group?: ReleaseGroup;
  /** On an artist page: another release under the same title as one in Apple's own grouping. */
  other_release?: boolean;
  in_library?: string | null;
}

export type ReleaseGroup = "albums" | "singles" | "compilations" | "live" | "appears_on";

export interface Track extends Omit<Song, "in_library"> {
  track_number: number;
  disc_number: number;
  /** False for songs Apple lists but does not offer (greyed out in its apps). */
  available: boolean;
  /** On an album page: whether the album's folder has this track. */
  in_library?: boolean;
}

/** The lossless quality an album is offered in. The two rates differ for a
 *  hi-res album whose exact rate is not known. */
export interface AlbumQuality {
  bit_depth: number;
  sample_rate_min: number;
  sample_rate_max: number;
}

export interface AlbumDetail extends Album {
  /** Set when Apple could not be reached and this is an older answer: when it is from (Unix seconds). */
  stale_since?: number | null;
  storefront: string;
  /** The album's folder in the library, relative to its root: the existing one, or the one a download would create. */
  library_path?: string;
  /** Whether the existing folder holds this edition or another one under the
   *  same title, going by the barcode in its files; null when unknown. */
  edition?: "same" | "other" | null;
  tracks: Track[];
}

export interface Song {
  id: string;
  name: string;
  artist: string;
  artists: ArtistRef[];
  album: string;
  /** The album's artist, under whom its folder is. */
  album_artist?: string;
  artwork: string;
  colors?: ArtworkColors | null;
  url: string;
  duration_ms: number;
  traits: string[];
  explicit: boolean;
  /** The album folder holding this song, if the library has it. */
  in_library?: string | null;
}

export interface Artist {
  id: string;
  name: string;
  artwork: string;
  colors?: ArtworkColors | null;
  url: string;
}

/** The first releases of one group on an artist page. */
export interface Shelf {
  group: ReleaseGroup;
  items: Album[];
  /** The group has more releases than these. */
  more: boolean;
}

export interface ArtistDetail extends Artist {
  /** Set when Apple could not be reached and this is an older answer: when it is from (Unix seconds). */
  stale_since?: number | null;
  shelves: Shelf[];
}

/** One page of an artist's group. */
export interface GroupPage {
  stale_since?: number | null;
  items: Album[];
  /** Where the following page starts, or null after the last one. */
  next: number | null;
}

/** Releases Apple lists for an artist outside its own grouping, each with its `group`. */
export interface OtherReleases {
  stale_since?: number | null;
  items: Album[];
}

export interface SearchResults {
  /** Set when Apple could not be reached and this is an older answer: when it is from (Unix seconds). */
  stale_since?: number | null;
  albums: Album[];
  songs: Song[];
  artists: Artist[];
}

/** The media server scanned after each import (Subsonic API), set up under Settings or in .env. Its password never comes back. */
export interface MediaServer {
  configured: boolean;
  /** Set in .env (SUBSONIC_*): it can't be changed in the UI. */
  from_env: boolean;
  url: string;
  user: string;
  /** The latest scan's outcome since Calavera started. */
  last: { ok: boolean; message: string; at: number } | null;
}

export type MediaServerTest = { ok: true; server: string; version: string } | { ok: false; message: string };
