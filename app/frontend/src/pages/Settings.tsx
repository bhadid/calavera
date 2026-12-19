import { useEffect, useState, type FormEvent } from "react";
import { useAccent } from "../lib/accent";
import { useMovingBackdrop } from "../lib/backdrop";
import { api, ApiError } from "../lib/api";
import { accentTokens, type AccentChoice } from "../lib/accentColour";
import { atTime, bytes, plural } from "../lib/format";
import { useSettingsDraft } from "../lib/hooks/settings";
import { DEFAULT_NAME, NAME_MAX } from "../lib/name";
import { useHasLibrary, useStore } from "../lib/store";
import { useTheme, type Theme } from "../lib/theme";
import type { MediaServer, Settings, Storefront } from "../lib/types";
import { Segmented, Switch } from "../components/Controls";
import { useConfirm } from "../components/Confirm";
import { Icon } from "../components/Icon";
import { PasswordField } from "../components/PasswordField";
import { Skeleton } from "../components/Skeleton";
import { Notice, span } from "../components/tiles";

const RATES: { value: Settings["max_sample_rate"]; label: string }[] = [
  { value: 44100, label: "44.1" },
  { value: 48000, label: "48" },
  { value: 96000, label: "96" },
  { value: 192000, label: "192 kHz" },
];
const COVERS: { value: Settings["cover_size"]; label: string }[] = [
  { value: 1400, label: "1400" },
  { value: 3000, label: "3000" },
  { value: 5000, label: "5000 px" },
];
const KEEP_FILES: { value: number; label: string }[] = [
  { value: 1, label: "1 day" },
  { value: 3, label: "3 days" },
  { value: 7, label: "1 week" },
  { value: 14, label: "2 weeks" },
];
const KEEP: { value: number; label: string }[] = [
  { value: 2, label: "2 h" },
  { value: 24, label: "1 day" },
  { value: 72, label: "3 days" },
  { value: 168, label: "1 week" },
];
const THEMES: { value: Theme; label: string }[] = [
  { value: "system", label: "Automatic" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

// A few accent colours to choose from, as in the Appearance settings of macOS.
const ACCENTS: { name: string; hue: number }[] = [
  { name: "Red", hue: 21 },
  { name: "Orange", hue: 55 },
  { name: "Yellow", hue: 95 },
  { name: "Green", hue: 145 },
  { name: "Teal", hue: 195 },
  { name: "Blue", hue: 255 },
  { name: "Purple", hue: 300 },
  { name: "Pink", hue: 345 },
];

function AccentSwatches({ choice, onChange }: { choice: AccentChoice; onChange: (choice: AccentChoice) => void }) {
  const options = [{ name: "Monochrome", hue: -1 }, ...ACCENTS];
  const current = choice.mono ? "Monochrome" : (ACCENTS.find((a) => a.hue === choice.hue)?.name ?? "");
  return (
    <div className="swatches" role="radiogroup" aria-labelledby="accent-label">
      {options.map((option) => {
        const mono = option.hue < 0;
        const colour = mono ? "" : accentTokens({ hue: option.hue, mono: false })["--ac-b-l"];
        return (
          <label key={option.name} className={`swatch-option${mono ? " swatch-mono" : ""}`} style={mono ? undefined : { background: colour }} title={option.name}>
            <input
              type="radio"
              name="accent"
              checked={current === option.name}
              onChange={() => onChange(mono ? { ...choice, mono: true } : { hue: option.hue, mono: false })}
            />
            <span className="sr-only">{option.name}</span>
          </label>
        );
      })}
      <span className="swatch-name" aria-hidden="true">
        {current || "Custom"}
      </span>
    </div>
  );
}

// Where this copy's source code can be obtained. The licence (AGPL-3.0)
// requires offering the source to everyone who uses the app over a network:
// if you run a modified version for others, point this at your own source.
const SOURCE_URL = "https://github.com/bhadid/calavera";

export function SettingsPage() {
  const { status, notify } = useStore();
  const hasLibrary = useHasLibrary();
  const { saved, draft, set, dirty, undo, save, saving, error } = useSettingsDraft();
  const [accent, saveAccent] = useAccent();
  const setAccent = (choice: AccentChoice) =>
    saveAccent(choice).catch((e) => notify(e instanceof ApiError ? e.message : "The accent colour could not be saved.", "error"));
  const [theme, setTheme] = useTheme();
  const [movingBackdrop, setMovingBackdrop] = useMovingBackdrop();

  return (
    <div className="page">
      <header className="top">
        <h1>Settings</h1>
      </header>
      {error && <Notice tone="bad" role="alert">{error}</Notice>}

      {draft && saved ? (
        <form id="settings-form" className="page-part" onSubmit={save}>
          <h2 className="section-title">Files</h2>
          <div className="bento bento-fit">
            <section className="tile" style={span(2, 4, 6)} aria-label="Files">
              <div>
                <div className="setting">
                  <div className="setting-text">
                    <strong>Highest sample rate</strong>
                    <span>The best version at or below this rate is downloaded.</span>
                  </div>
                  <div className="setting-control">
                    <Segmented label="Highest sample rate" value={draft.max_sample_rate} options={RATES} onChange={(v) => set("max_sample_rate", v)} />
                  </div>
                </div>
                <div className="setting">
                  <div className="setting-text">
                    <strong>Cover art size</strong>
                    <span>Square, in pixels. Larger covers make larger files.</span>
                  </div>
                  <div className="setting-control">
                    <Segmented label="Cover art size" value={draft.cover_size} options={COVERS} onChange={(v) => set("cover_size", v)} />
                  </div>
                </div>
                <div className="setting">
                  <div className="setting-text">
                    <strong id="lyrics-label">Embed lyrics</strong>
                    <span id="lyrics-help">Synced lyrics are stored in each track when Apple has them.</span>
                  </div>
                  <div className="setting-control">
                    <Switch checked={draft.lyrics} onChange={(v) => set("lyrics", v)} labelledBy="lyrics-label" describedBy="lyrics-help" />
                  </div>
                </div>
                <div className="setting">
                  <div className="setting-text">
                    <strong id="flac-label">Convert to FLAC</strong>
                    <span id="flac-help">
                      Each track is converted from Apple Lossless and checked to be identical before the original is deleted. Off
                      keeps Apple Lossless (.m4a).
                    </span>
                  </div>
                  <div className="setting-control">
                    <Switch checked={draft.flac} onChange={(v) => set("flac", v)} labelledBy="flac-label" describedBy="flac-help" />
                  </div>
                </div>
              </div>
            </section>
          </div>

          <h2 className="section-title">Store and language</h2>
          <div className="bento bento-fit">
            <StoreAndLanguage accountStore={status ? (status.wrapper.regions[0] ?? status.storefront) : ""} draft={draft} set={set} />
          </div>

          <h2 className="section-title">Storage</h2>
          {/* How full the disks are: status, so tiles of their own above the settings. */}
          <div className="bento bento-fit">
            {hasLibrary && (
              <section className="tile stat" style={span(1, 2, 3)} aria-label="Library">
                <span className="stat-label">Library</span>
                {!status?.library ? (
                  <span className="stat-value">…</span>
                ) : status.library.ok ? (
                  <DiskSpace free={status.library.free_bytes} total={status.library.total_bytes} />
                ) : (
                  <span className="stat-note bad">{status.library.problem}</span>
                )}
                {status?.library && status.library.leftovers > 0 && (
                  <span className="stat-note warn">
                    {plural(status.library.leftovers, "interrupted import")} left in .calavera-incoming at the library's root; it can be
                    removed by hand.
                  </span>
                )}
              </section>
            )}
            <section className="tile stat" style={span(1, 2, 3)} aria-label="Staging">
              <span className="stat-label">Staging</span>
              {!status ? (
                <span className="stat-value">…</span>
              ) : (
                <DiskSpace free={status.staging.free_bytes} total={status.staging.total_bytes} />
              )}
              {status?.staging.kept_jobs ? (
                <span className="stat-note">
                  {bytes(status.staging.kept_bytes ?? 0)} kept by {plural(status.staging.kept_jobs, "failed or skipped download")} ·{" "}
                  <DiscardKept bytesKept={status.staging.kept_bytes ?? 0} jobs={status.staging.kept_jobs} />
                </span>
              ) : null}
            </section>
          </div>
          <div className="bento bento-fit">
            <section className="tile" style={span(2, 4, 6)} aria-label="Storage settings">
              <div>
                <div className="setting">
                  <div className="setting-text">
                    <strong id="after-download-label">Delete after download</strong>
                    <span id="after-download-help">
                      Deleted from the server 10 minutes after a device has downloaded them.
                    </span>
                  </div>
                  <div className="setting-control">
                    <Switch
                      checked={draft.delete_after_download}
                      onChange={(v) => set("delete_after_download", v)}
                      labelledBy="after-download-label"
                      describedBy="after-download-help"
                    />
                  </div>
                </div>
                <div className="setting">
                  <div className="setting-text">
                    <strong>Not yet downloaded to a device</strong>
                    <span>
                      {draft.delete_after_download
                        ? "Deleted after this time if no device downloads them."
                        : "Deleted after this time, downloaded or not."}
                    </span>
                  </div>
                  <div className="setting-control">
                    <Segmented label="Not yet downloaded to a device" value={draft.keep_ready_hours} options={KEEP} onChange={(v) => set("keep_ready_hours", v)} />
                  </div>
                </div>
                {hasLibrary && draft.keep_files_days !== undefined && (
                <div className="setting">
                  <div className="setting-text">
                    <strong>Failed or skipped downloads</strong>
                    <span>
                      Files from downloads that failed or found the album already in the library. <em>Keep</em> and{" "}
                      <em>Add missing tracks</em> need them.
                    </span>
                  </div>
                  <div className="setting-control">
                    <Segmented label="Failed or skipped downloads" value={draft.keep_files_days} options={KEEP_FILES} onChange={(v) => set("keep_files_days", v)} />
                  </div>
                </div>
                )}
              </div>
              <p className="help">
                {hasLibrary
                  ? "Albums are copied to Artist/Album. Existing folders are never changed: an album whose folder exists is skipped."
                  : status?.in_memory
                    ? "This Calavera keeps nothing: the queue and these settings are reset when it restarts, and a download that fails is deleted at once."
                    : "Without a music library, downloads go to your device. A download that fails is deleted at once."}
              </p>
            </section>
          </div>
        </form>
      ) : (
        !error && <Skeleton tiles={3} lines={3} />
      )}

      {hasLibrary && (
        <>
          <h2 className="section-title">Media server</h2>
          <div className="bento bento-fit">
            <MediaServerTile scanAfterImport={draft?.scan_after_import} onScanAfterImport={(v) => set("scan_after_import", v)} />
          </div>
        </>
      )}

      <h2 className="section-title">Appearance</h2>
      {/* Outside the form above: theme and background are kept in this
          browser and apply at once, the accent is saved as soon as it is
          picked; only the name joins that form (form=). */}
      <div className="bento bento-fit">
        <section className="tile" style={span(2, 4, 6)} aria-label="Appearance">
          <div>
            {draft && (
              <div className="setting">
                <label className="setting-text" htmlFor="instance-name">
                  <strong>Name</strong>
                  <span>Above the navigation and in the browser tab, for every browser. Empty: {DEFAULT_NAME}.</span>
                </label>
                <div className="setting-control">
                  <input id="instance-name" form="settings-form" className="field-input" autoComplete="off" spellCheck={false}
                    maxLength={NAME_MAX} placeholder={DEFAULT_NAME} value={draft.name} onChange={(e) => set("name", e.target.value)} />
                </div>
              </div>
            )}
            <div className="setting">
              <div className="setting-text">
                <strong>Theme</strong>
                <span>Automatic follows the device.</span>
              </div>
              <div className="setting-control">
                <Segmented label="Theme" value={theme} options={THEMES} onChange={setTheme} />
              </div>
            </div>
            <div className="setting">
              <div className="setting-text">
                <strong id="accent-label">Accent colour</strong>
                <span>Monochrome, or a colour for buttons, links and status, in every browser.</span>
              </div>
              <div className="setting-control">
                <AccentSwatches choice={accent} onChange={setAccent} />
              </div>
            </div>
            <div className="setting">
              <div className="setting-text">
                <strong id="backdrop-label">Animated background</strong>
                <span id="backdrop-help">The skulls behind the page drift while downloads run. Kept in this browser.</span>
              </div>
              <div className="setting-control">
                <Switch checked={movingBackdrop} onChange={setMovingBackdrop} labelledBy="backdrop-label" describedBy="backdrop-help" />
              </div>
            </div>
          </div>
        </section>
      </div>

      <h2 className="section-title">About</h2>
      <div className="bento bento-fit">
        <section className="tile" style={span(2, 4, 6)} aria-label="About">
          <dl className="facts-list">
            <dt>Version</dt>
            <dd>{status?.version ?? "…"}</dd>
            <dt>Source</dt>
            <dd>
              <a href={SOURCE_URL} target="_blank" rel="noreferrer">
                {SOURCE_URL.replace("https://", "")}
              </a>{" "}
              · AGPL-3.0
            </dd>
          </dl>
        </section>
      </div>
      {dirty && (
        <div className="savebar">
          <strong>Unsaved changes</strong>
          <div className="actions">
            <button type="button" className="btn btn-gray btn-small" disabled={saving} onClick={undo}>
              Undo
            </button>
            <button form="settings-form" className="btn btn-filled btn-small" disabled={saving}>
              Save
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** "2.1 TB free", a bar of how full the disk is, and "of 5.3 TB". */
function DiskSpace({ free, total }: { free: number | null; total: number | null }) {
  if (free === null) return <span className="stat-note">Free space unknown</span>;
  const used = total ? Math.min(100, Math.max(0, Math.round((1 - free / total) * 100))) : null;
  return (
    <>
      <span className="stat-value num">
        {bytes(free)} <small>free</small>
      </span>
      {used !== null && (
        <div className="meter" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={used} aria-label={`${used} % used`}>
          <i style={{ width: `${used}%` }} />
        </div>
      )}
      {total !== null && <span className="stat-note num">of {bytes(total)}</span>}
    </>
  );
}

/** Discards the kept files of all failed or skipped downloads at once. */
function DiscardKept({ bytesKept, jobs }: { bytesKept: number; jobs: number }) {
  const { notify, refreshStatus } = useStore();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  async function discard() {
    const ok = await confirm({
      title: "Discard kept files?",
      message:
        `Deletes ${bytes(bytesKept)} of files kept by ${plural(jobs, "download")} that failed, were interrupted ` +
        "or found the album already in the library. Downloads waiting for a device stay. Your library stays as it is.",
      action: "Discard",
      destructive: true,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await api.discardKept();
      refreshStatus();
    } catch (e) {
      notify(e instanceof ApiError ? e.message : "That did not work.", "error");
    } finally {
      setBusy(false);
    }
  }
  return (
    <button type="button" className="text-button danger" disabled={busy} onClick={discard}>
      Discard
    </button>
  );
}

/**
 * The media server Calavera asks to scan the library after each import, so
 * that new albums show up at once. Set up here (tested before it is saved),
 * or in .env, which then wins and can't be changed here. The password is
 * taken but never shown again.
 */
function MediaServerTile({
  scanAfterImport,
  onScanAfterImport,
}: {
  /** Undefined while the settings load. */
  scanAfterImport: boolean | undefined;
  onScanAfterImport: (value: boolean) => void;
}) {
  const confirm = useConfirm();
  const [server, setServer] = useState<MediaServer | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const [editing, setEditing] = useState(false);
  const [url, setUrl] = useState("");
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");

  const load = () => api.mediaServer().then(setServer).catch(() => undefined);
  useEffect(() => {
    load();
  }, []);

  async function run(action: () => Promise<{ ok: boolean; text: string } | null>) {
    setBusy(true);
    setResult(null);
    try {
      setResult(await action());
    } catch (e) {
      setResult({ ok: false, text: e instanceof ApiError ? e.message : "No answer from Calavera." });
    } finally {
      setBusy(false);
    }
  }
  const test = () =>
    run(async () => {
      const r = await api.testMediaServer();
      return r.ok
        ? { ok: true, text: `Success. Connected to ${r.server}${r.version ? ` ${r.version}` : ""}.` }
        : { ok: false, text: r.message };
    });
  const scan = () =>
    run(async () => {
      await api.scanMediaServer();
      // The scan runs on its own; its outcome shows below once it is done.
      window.setTimeout(load, 5000);
      return { ok: true, text: "Scan requested." };
    });

  function edit() {
    setUrl(server?.url ?? "");
    setUser(server?.user ?? "");
    setPassword("");
    setResult(null);
    setEditing(true);
  }
  const save = (e: FormEvent) => {
    e.preventDefault();
    run(async () => {
      const r = await api.saveMediaServer(url, user, password);
      setServer(r);
      setEditing(false);
      setPassword("");
      return { ok: true, text: `Saved. Connected to ${r.server}${r.version ? ` ${r.version}` : ""}.` };
    });
  };
  async function remove() {
    const ok = await confirm({
      title: "Remove the media server?",
      message: "Calavera stops asking it to scan the library, and forgets its address, user and password.",
      action: "Remove",
      destructive: true,
    });
    if (!ok) return;
    run(async () => {
      setServer(await api.removeMediaServer());
      setEditing(false);
      return null;
    });
  }

  const form = editing && (
    <form className="setting-body form" onSubmit={save}>
      <div>
        <label className="field-label" htmlFor="media-url">Address</label>
        <input id="media-url" className="field-input" type="url" inputMode="url" autoComplete="off" spellCheck={false}
          placeholder="https://music.home.example" value={url} onChange={(e) => setUrl(e.target.value)} autoFocus required />
      </div>
      <div className="form-two">
        <div>
          <label className="field-label" htmlFor="media-user">User</label>
          <input id="media-user" className="field-input" autoComplete="off" autoCapitalize="off" spellCheck={false}
            value={user} onChange={(e) => setUser(e.target.value)} required />
        </div>
        <div>
          <label className="field-label" htmlFor="media-password">Password</label>
          <PasswordField id="media-password" value={password} onChange={setPassword} autoComplete="off"
            required={!server?.configured} placeholder={server?.configured ? "Unchanged" : undefined} />
        </div>
      </div>
      <p className="help">
        The user must be allowed to start scans (in Navidrome: an admin). Calavera tests the connection before it saves.
      </p>
      <div className="actions">
        <button className="btn btn-filled btn-small" disabled={busy || !url.trim() || !user.trim() || (!server?.configured && !password)}>
          {busy ? "Testing…" : "Test and save"}
        </button>
        <button type="button" className="btn btn-plain btn-small" onClick={() => { setEditing(false); setResult(null); }}>
          Cancel
        </button>
        {server?.configured && (
          <button type="button" className="btn btn-danger btn-small" disabled={busy} onClick={remove}>
            Remove
          </button>
        )}
      </div>
    </form>
  );
  const message = result && (
    <p className="help" role="status">
      <span className={result.ok ? "ok" : "bad"}>{result.text}</span>
    </p>
  );

  return (
    <section className="tile" style={span(2, 4, 6)} aria-label="Media server">
      {!server ? (
        <p className="muted">…</p>
      ) : server.configured ? (
        <div>
          <div className="setting">
            <div className="setting-text">
              <strong id="scan-label">Scan after each import</strong>
              <span id="scan-help">Asks the media server to scan the library, so that new albums show up at once.</span>
            </div>
            {scanAfterImport !== undefined && (
              <div className="setting-control">
                <Switch checked={scanAfterImport} onChange={onScanAfterImport} labelledBy="scan-label" describedBy="scan-help" />
              </div>
            )}
          </div>
          <div className="setting">
            <div className="setting-text">
              <strong>Server</strong>
              <span className="path">
                {server.user} at {server.url}
              </span>
              {server.from_env && <span>Set in .env (SUBSONIC_URL, ...); change it there.</span>}
            </div>
            {!editing && (
              <div className="setting-control actions">
                <button type="button" className="btn btn-gray btn-small" disabled={busy} onClick={test}>
                  Test connection
                </button>
                <button type="button" className="btn btn-gray btn-small" disabled={busy} onClick={scan}>
                  <Icon name="retry" size={16} />
                  Scan now
                </button>
                {!server.from_env && (
                  <button type="button" className="btn btn-gray btn-small" disabled={busy} onClick={edit}>
                    Change…
                  </button>
                )}
              </div>
            )}
            {form}
          </div>
          {message}
          {server.last && (
            <p className="help">
              Last scan {atTime(server.last.at)}: <span className={server.last.ok ? "" : "bad"}>{server.last.message}</span>
            </p>
          )}
        </div>
      ) : server.from_env ? (
        <p className="help bad">
          The media server in <code>.env</code> is incomplete: <code>SUBSONIC_URL</code>, <code>SUBSONIC_USER</code> and{" "}
          <code>SUBSONIC_PASSWORD</code> are all needed. Then run <code>docker compose up -d</code>.
        </p>
      ) : (
        <div>
          <div className="setting">
            <div className="setting-text">
              <strong>Media server</strong>
              <span>
                Calavera can ask a media server that speaks the Subsonic API, such as Navidrome, to scan the library after each
                import, so that new albums show up at once.
              </span>
            </div>
            {!editing && (
              <div className="setting-control">
                <button type="button" className="btn btn-gray btn-small" onClick={edit}>
                  Set up…
                </button>
              </div>
            )}
            {form}
          </div>
          {message}
        </div>
      )}
    </section>
  );
}

/**
 * The store search looks in and the language of the catalogue's titles, as
 * drop-downs of what Apple offers: nothing can be mistyped, and Automatic
 * (empty) is always the first choice. Saved with the other settings.
 */
function StoreAndLanguage({
  accountStore,
  draft,
  set,
}: {
  accountStore: string;
  draft: Settings;
  set: ReturnType<typeof useSettingsDraft>["set"];
}) {
  const [stores, setStores] = useState<Storefront[] | null>(null);
  const [loadError, setLoadError] = useState("");
  useEffect(() => {
    api
      .storefronts()
      .then((r) => setStores(r.storefronts))
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : "Apple's list of stores could not be loaded."));
  }, []);

  const byId = new Map((stores ?? []).map((s) => [s.id, s]));
  const auto = byId.get(accountStore);
  const store = byId.get(draft.storefront || accountStore);
  // A saved value Apple does not list (or a list that did not load) stays a choice.
  const storeIds = (stores ?? []).map((s) => s.id);
  const extraStore = draft.storefront && !storeIds.includes(draft.storefront) ? draft.storefront : "";
  const languages = store?.languages ?? [];
  const extraLanguage = draft.language && !languages.includes(draft.language) ? draft.language : "";
  const notOffered = Boolean(stores && store && extraLanguage);

  return (
    <section className="tile" style={span(2, 4, 6)} aria-label="Store and language">
      {loadError && <p className="help bad">{loadError} The current choices are kept.</p>}
      <div>
        <div className="setting">
          <label className="setting-text" htmlFor="storefront">
            <strong>Store for search</strong>
            <span>
              Where search and album pages look. Leave this on Automatic, the store of your Apple account. Other stores can show
              songs your account cannot download.
            </span>
          </label>
          <div className="setting-control">
            <div className="select">
              <select id="storefront" className="field-input" value={draft.storefront} onChange={(e) => set("storefront", e.target.value)}>
                <option value="">Automatic{auto ? ` (${auto.name})` : accountStore ? ` (${accountStore.toUpperCase()})` : ""}</option>
                {extraStore && <option value={extraStore}>{extraStore.toUpperCase()}</option>}
                {(stores ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
              <Icon name="chevron" size={14} weight={2.4} />
            </div>
          </div>
        </div>
        <div className="setting">
          <label className="setting-text" htmlFor="language">
            <strong>Metadata language</strong>
            <span>
              The language of titles, genres and folder names in new downloads. Many choose English for genres.
            </span>
          </label>
          <div className="setting-control">
            <div className="select">
              <select id="language" className="field-input" value={draft.language} onChange={(e) => set("language", e.target.value)}>
                <option value="">Automatic{store ? ` (${store.default_language})` : ""}</option>
                {extraLanguage && <option value={extraLanguage}>{extraLanguage}</option>}
                {languages.map((tag) => (
                  <option key={tag} value={tag}>
                    {tag}
                  </option>
                ))}
              </select>
              <Icon name="chevron" size={14} weight={2.4} />
            </div>
          </div>
        </div>
        {notOffered && store && (
          <p className="help warn">
            The {store.name} store does not offer {extraLanguage}; Apple answers in {store.default_language} instead.
          </p>
        )}
      </div>
    </section>
  );
}
