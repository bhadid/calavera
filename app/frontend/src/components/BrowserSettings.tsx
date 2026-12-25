import { useMovingBackdrop } from "../lib/backdrop";
import { useStore } from "../lib/store";
import { useTheme, type Theme } from "../lib/theme";
import { Segmented, Switch } from "./Controls";
import { span } from "./tiles";

// The settings kept in this browser, and what Calavera is: on both the
// Settings page and the small one for restricted access.

const THEMES: { value: Theme; label: string }[] = [
  { value: "system", label: "Automatic" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

/** Where the source of this copy is: the licence asks for it (see README). */
const SOURCE_URL = "https://github.com/bhadid/calavera";

export function ThemeSetting() {
  const [theme, setTheme] = useTheme();
  return (
    <div className="setting">
      <div className="setting-text">
        <strong>Theme</strong>
        <span>Automatic follows the device.</span>
      </div>
      <div className="setting-control">
        <Segmented label="Theme" value={theme} options={THEMES} onChange={setTheme} />
      </div>
    </div>
  );
}

export function BackdropSetting() {
  const [movingBackdrop, setMovingBackdrop] = useMovingBackdrop();
  return (
    <div className="setting">
      <div className="setting-text">
        <strong id="backdrop-label">Animated background</strong>
        <span id="backdrop-help">The skulls behind the page drift while downloads run. Kept in this browser.</span>
      </div>
      <div className="setting-control">
        <Switch checked={movingBackdrop} onChange={setMovingBackdrop} labelledBy="backdrop-label" describedBy="backdrop-help" />
      </div>
    </div>
  );
}

export function About() {
  const { status } = useStore();
  return (
    <>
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
    </>
  );
}
