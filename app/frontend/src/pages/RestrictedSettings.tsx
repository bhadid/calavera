import { About, BackdropSetting, ThemeSetting } from "../components/BrowserSettings";
import { FilesTile } from "../components/FilesTile";
import { Skeleton } from "../components/Skeleton";
import { span } from "../components/tiles";
import { useFileChoices } from "../lib/files";
import { useStore } from "../lib/store";
import type { FileSettings } from "../lib/types";

function Files({ defaults }: { defaults: FileSettings }) {
  const { files, change } = useFileChoices(defaults);
  return <FilesTile files={files} change={change} note="These choices are kept in this browser and apply to what you add from now on." />;
}

/** Settings with restricted access: what files this browser gets, and how it looks. */
export function RestrictedSettingsPage() {
  const { status } = useStore();
  return (
    <div className="page">
      <header className="top">
        <h1>Settings</h1>
      </header>
      <h2 className="section-title">Files</h2>
      {status ? (
        <div className="bento bento-fit">
          <Files defaults={status.files} />
        </div>
      ) : (
        <Skeleton tiles={1} lines={4} heading={false} />
      )}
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
