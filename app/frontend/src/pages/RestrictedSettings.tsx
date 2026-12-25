import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { About, BackdropSetting, ThemeSetting } from "../components/BrowserSettings";
import { span } from "../components/tiles";

/** Settings with restricted access: how this browser looks, and signing out. */
export function RestrictedSettingsPage() {
  const { status } = useStore();
  const signOut = async () => {
    await api.signOut().catch(() => undefined);
    location.reload();
  };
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
      <h2 className="section-title">This browser</h2>
      <div className="bento bento-fit">
        <section className="tile" style={span(2, 4, 6)} aria-label="This browser">
          <div>
            <div className="setting">
              <div className="setting-text">
                <strong>{status?.session?.name ?? "Signed in"}</strong>
                <span>
                  Restricted access: search, and download to this device. The queue shows what this browser added. Whoever
                  runs this Calavera sees it too. Signing out cancels downloads that still wait.
                </span>
              </div>
              <div className="setting-control">
                <button className="btn btn-gray btn-small" onClick={signOut}>Sign out</button>
              </div>
            </div>
          </div>
        </section>
      </div>
      <About />
    </div>
  );
}
