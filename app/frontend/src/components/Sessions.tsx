import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../lib/api";
import { dayAndTime, plural } from "../lib/format";
import { useStore } from "../lib/store";
import type { SessionInfo } from "../lib/types";
import { useConfirm } from "./Confirm";
import { span } from "./tiles";

/** "Anna · Safari on iPhone"; without the person where it is not known. */
const labelOf = (s: SessionInfo) => [s.person, s.name].filter(Boolean).join(" · ");

/** The browsers signed in to Calavera: rename them, or sign them out. */
export function Sessions() {
  const { notify } = useStore();
  const confirm = useConfirm();
  const [sessions, setSessions] = useState<SessionInfo[] | null>(null);
  const load = useCallback(() => api.sessions().then(setSessions, () => undefined), []);
  useEffect(() => {
    void load();
  }, [load]);
  if (!sessions?.length) return null;
  const others = sessions.filter((s) => !s.current).length;

  /** Do it, then show the list as it is now, also when it failed (signed out meanwhile, say). */
  const run = async (action: () => Promise<unknown>, done: string) => {
    try {
      await action();
      notify(done, "success");
    } catch (e) {
      notify(e instanceof ApiError ? e.message : "That did not work.", "error");
    }
    await load();
  };
  const end = async (s: SessionInfo) => {
    const ok = await confirm({
      title: `Sign out ${labelOf(s)}?`,
      message:
        s.access === "restricted"
          ? "Its waiting downloads are canceled. It can sign in again with the password for restricted access; to keep someone out, change that as well."
          : "It can sign in again with the password. To keep someone out, change the password as well.",
      action: "Sign out",
      destructive: true,
    });
    if (ok) await run(() => api.endSession(s.id), `${labelOf(s)} is signed out.`);
  };
  const endOthers = async () => {
    const ok = await confirm({
      title: `Sign out ${plural(others, "other browser")}?`,
      message: "Only this browser stays signed in. Waiting downloads of browsers with restricted access are canceled.",
      action: "Sign out",
      destructive: true,
    });
    if (ok) await run(api.endOtherSessions, "Every other browser is signed out.");
  };

  return (
    <>
      <h2 className="section-title">
        Signed-in browsers
        {others > 0 && (
          <button className="btn btn-plain" onClick={endOthers}>
            Sign out others
          </button>
        )}
      </h2>
      <div className="bento bento-fit">
        <section className="tile" style={span(2, 4, 6)} aria-label="Signed-in browsers">
          <div>
            {sessions.map((s) => (
              <SessionRow key={s.id} session={s} onRename={(name, person) => run(() => api.renameSession(s.id, name, person), "Renamed.")} onEnd={() => end(s)} />
            ))}
          </div>
        </section>
      </div>
    </>
  );
}

function SessionRow({ session, onRename, onEnd }: { session: SessionInfo; onRename: (name: string, person?: string) => Promise<void>; onEnd: () => void }) {
  const [name, setName] = useState<string | null>(null); // while renaming
  const [person, setPerson] = useState("");
  const [busy, setBusy] = useState(false);
  const restricted = session.access === "restricted";
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    await onRename(name ?? "", restricted ? person : undefined);
    setBusy(false);
    setName(null);
  };
  if (name !== null)
    return (
      <div className="setting">
        <form className="setting-body form" onSubmit={save}>
          {restricted && (
            <div>
              <label className="field-label" htmlFor={`person-${session.id}`}>Whose browser it is</label>
              <input id={`person-${session.id}`} className="field-input" value={person} maxLength={40} autoComplete="off"
                placeholder="Empty: asked on the next visit" onChange={(e) => setPerson(e.target.value)} autoFocus />
            </div>
          )}
          <div>
            <label className="field-label" htmlFor={`session-${session.id}`}>Name of this browser</label>
            <input id={`session-${session.id}`} className="field-input" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} autoFocus={!restricted} />
          </div>
          <div className="actions">
            <button className="btn btn-filled btn-small" disabled={busy || !name.trim()}>Save</button>
            <button type="button" className="btn btn-plain btn-small" onClick={() => setName(null)}>Cancel</button>
          </div>
        </form>
      </div>
    );
  return (
    <div className="setting">
      <div className="setting-text">
        <strong>{labelOf(session)}</strong>
        <span>
          {restricted && "Restricted access · "}
          {session.current ? "This browser" : `Last used ${dayAndTime(session.seen_at)}`} · signed in {dayAndTime(session.created_at)}
        </span>
      </div>
      <div className="setting-control">
        <button className="btn btn-plain btn-small" onClick={() => { setName(session.name); setPerson(session.person); }} aria-label={`Rename ${labelOf(session)}`}>
          Rename
        </button>
        {!session.current && (
          <button className="btn btn-gray btn-small" onClick={onEnd} aria-label={`Sign out ${labelOf(session)}`}>
            Sign out
          </button>
        )}
      </div>
    </div>
  );
}
