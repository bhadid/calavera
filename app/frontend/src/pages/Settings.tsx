import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAccent } from "../lib/accent";
import { api, ApiError } from "../lib/api";
import { accentTokens, type AccentChoice } from "../lib/accentColour";
import { atTime, bytes, plural } from "../lib/format";
import { useSettingsDraft } from "../lib/hooks/settings";
import { useStore } from "../lib/store";
import { useTheme, type Theme } from "../lib/theme";
import type { MediaServer, Settings } from "../lib/types";
import { Segmented, Switch } from "../components/Controls";
import { useConfirm } from "../components/Confirm";
import { Icon } from "../components/Icon";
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
  const { status } = useStore();
  const { saved, draft, set, dirty, undo, save, saving, error } = useSettingsDraft();
  const [accent, setAccent] = useAccent();
  const [theme, setTheme] = useTheme();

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
                    <strong id="flac-label">Convert to FLAC</strong>
                    <span id="flac-help">
                      Each track is converted from Apple Lossless and checked to decode to identical audio; only then is the original
                      deleted. Off keeps Apple Lossless (.m4a).
                    </span>
                  </div>
                  <div className="setting-control">
                    <Switch checked={draft.flac} onChange={(v) => set("flac", v)} labelledBy="flac-label" describedBy="flac-help" />
                  </div>
                </div>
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
              </div>
            </section>
          </div>

          <h2 className="section-title">Apple Music</h2>
          <div className="bento bento-fit">
            <section className="tile" style={span(2, 4, 6)} aria-label="Apple Music">
              <div>
                <div className="setting">
                  <div className="setting-text">
                    <strong>Account</strong>
                    <span>{status ? (status.wrapper.ready ? `Signed in, store ${status.wrapper.regions.join(", ")}` : "Not signed in") : "…"}</span>
                  </div>
                  <div className="setting-control">
                    <Link className="btn btn-gray btn-small" to="/account">
                      Open
                    </Link>
                  </div>
                </div>
                <div className="setting">
                  <label className="setting-text" htmlFor="storefront">
                    <strong>Store for search</strong>
                    <span>Two-letter country code. Empty uses the store of the signed-in account.</span>
                  </label>
                  <div className="setting-control">
                    <input
                      id="storefront"
                      className="field-input"
                      type="text"
                      value={draft.storefront}
                      onChange={(e) => set("storefront", e.target.value.trim().toLowerCase())}
                      placeholder={status ? `Automatic (${status.storefront})` : "Automatic"}
                      maxLength={2}
                      autoCapitalize="off"
                      autoCorrect="off"
                      spellCheck={false}
                    />
                  </div>
                </div>
                <div className="setting">
                  <label className="setting-text" htmlFor="language">
                    <strong>Metadata language</strong>
                    <span>For example en-GB. Must be one your store supports. Empty uses the store's own language.</span>
                  </label>
                  <div className="setting-control">
                    <input
                      id="language"
                      className="field-input"
                      type="text"
                      value={draft.language}
                      onChange={(e) => set("language", e.target.value.trim())}
                      placeholder="Default"
                      autoCapitalize="off"
                      autoCorrect="off"
                      spellCheck={false}
                    />
                  </div>
                </div>
              </div>
            </section>
          </div>

          <h2 className="section-title">Storage</h2>
          <div className="bento bento-fit">
            <section className="tile" style={span(2, 4, 6)} aria-label="Storage">
              <div>
                <div className="setting">
                  <div className="setting-text">
                    <strong>Library</strong>
                    <span>
                      {status ? (status.library.ok ? `Available, ${bytes(status.library.free_bytes)} free` : status.library.problem) : "…"}
                      {status && status.library.leftovers > 0 &&
                        ` · ${plural(status.library.leftovers, "interrupted import")} left in the folder .calavera-incoming at the library's root; it can be removed by hand.`}
                    </span>
                  </div>
                </div>
                <div className="setting">
                  <div className="setting-text">
                    <strong>Staging</strong>
                    <span>
                      {status ? `${bytes(status.staging.free_bytes)} free` : "…"}
                      {status && status.staging.kept_jobs > 0 &&
                        ` · ${bytes(status.staging.kept_bytes)} kept by ${plural(status.staging.kept_jobs, "failed or skipped download")}`}
                    </span>
                  </div>
                  {status && status.staging.kept_jobs > 0 && (
                    <div className="setting-control">
                      <DiscardKept bytesKept={status.staging.kept_bytes} jobs={status.staging.kept_jobs} />
                    </div>
                  )}
                </div>
                <div className="setting">
                  <div className="setting-text">
                    <strong id="after-download-label">Delete after download</strong>
                    <span id="after-download-help">
                      Files downloaded to a device are deleted from the server 10 minutes after they were downloaded completely.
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
                        ? "Downloads for a device that nobody fetched are deleted after this time."
                        : "Downloads for a device are deleted after this time, fetched or not."}
                    </span>
                  </div>
                  <div className="setting-control">
                    <Segmented label="Not yet downloaded to a device" value={draft.keep_ready_hours} options={KEEP} onChange={(v) => set("keep_ready_hours", v)} />
                  </div>
                </div>
                <div className="setting">
                  <div className="setting-text">
                    <strong>Failed or skipped downloads</strong>
                    <span>
                      Files of downloads that failed, were interrupted or found the album already in the library. Keep and Add
                      missing tracks use them until they are deleted.
                    </span>
                  </div>
                  <div className="setting-control">
                    <Segmented label="Failed or skipped downloads" value={draft.keep_files_days} options={KEEP_FILES} onChange={(v) => set("keep_files_days", v)} />
                  </div>
                </div>
              </div>
              <p className="help">
                Albums are copied to Artist/Album. Existing folders are never overwritten, renamed or deleted; an album whose folder already
                exists is skipped.
              </p>
            </section>
          </div>
        </form>
      ) : (
        !error && <p className="empty">Loading…</p>
      )}

      <h2 className="section-title">Appearance</h2>
      {/* Kept in this browser, so outside the form above. */}
      <div className="bento bento-fit">
        <section className="tile" style={span(2, 4, 6)} aria-label="Appearance">
          <div>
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
                <span>Monochrome, or a colour for buttons, links and status. Kept in this browser.</span>
              </div>
              <div className="setting-control">
                <AccentSwatches choice={accent} onChange={setAccent} />
              </div>
            </div>
          </div>
        </section>
      </div>

      <h2 className="section-title">Media server</h2>
      <div className="bento bento-fit">
        <MediaServerTile />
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
    <button type="button" className="btn btn-danger btn-small" disabled={busy} onClick={discard}>
      Discard
    </button>
  );
}

/**
 * The media server Calavera asks to scan the library after each import, so
 * that new albums show up at once. Set up in .env only: the UI has no login,
 * so it never shows or takes the password.
 */
function MediaServerTile() {
  const [server, setServer] = useState<MediaServer | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  const load = () => api.mediaServer().then(setServer).catch(() => undefined);
  useEffect(() => {
    load();
  }, []);

  async function run(action: () => Promise<{ ok: boolean; text: string }>) {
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

  return (
    <section className="tile" style={span(2, 4, 6)} aria-label="Media server">
      {!server ? (
        <p className="muted">…</p>
      ) : server.configured ? (
        <div>
          <div className="setting">
            <div className="setting-text">
              <strong>Scan after each import</strong>
              <span className="path">
                {server.user} at {server.url}
              </span>
            </div>
            <div className="setting-control actions">
              <button type="button" className="btn btn-gray btn-small" disabled={busy} onClick={test}>
                Test connection
              </button>
              <button type="button" className="btn btn-gray btn-small" disabled={busy} onClick={scan}>
                <Icon name="retry" size={16} />
                Scan now
              </button>
            </div>
          </div>
          {result && (
            <p className="help" role="status">
              <span className={result.ok ? "ok" : "bad"}>{result.text}</span>
            </p>
          )}
          {server.last && (
            <p className="help">
              Last scan {atTime(server.last.at)}: <span className={server.last.ok ? "" : "bad"}>{server.last.message}</span>
            </p>
          )}
        </div>
      ) : (
        <p className="help">
          Calavera can ask a media server that speaks the Subsonic API, such as Navidrome, to scan the library after each import, so
          that new albums show up at once. Set <code>SUBSONIC_URL</code>, <code>SUBSONIC_USER</code> and <code>SUBSONIC_PASSWORD</code>{" "}
          in <code>.env</code> (the user must be an admin) and run <code>docker compose up -d</code>.
        </p>
      )}
    </section>
  );
}
