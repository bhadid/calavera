import { About, BackdropSetting, ThemeSetting } from "../components/BrowserSettings";
import { span } from "../components/tiles";

/** Settings with restricted access: how this browser looks. */
export function RestrictedSettingsPage() {
  return (
    <div className="page">
      <header className="top">
        <h1>Settings</h1>
      </header>
      <h2 className="section-title">Appearance</h2>
      <div className="bento bento-fit">
        <section className="tile" style={span(2, 4, 6)} aria-label="Appearance">
          <div>
            <ThemeSetting />
            <BackdropSetting />
          </div>
        </section>
      </div>
      <About />
    </div>
  );
}
