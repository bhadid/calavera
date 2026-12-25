import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, type RestrictedState } from "../lib/api";
import { useStore } from "../lib/store";
import { useConfirm } from "./Confirm";
import { PasswordField } from "./PasswordField";
import { Notice } from "./tiles";

/** A row of the Account page: the second password, for restricted access. `onChange`: it signed browsers out. */
export function RestrictedAccess({ onChange }: { onChange: () => void }) {
  const { notify } = useStore();
  const confirm = useConfirm();
  const [state, setState] = useState<RestrictedState | null>(null);
  const [password, setPassword] = useState<string | null>(null); // while choosing one
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.restricted().then(setState, () => undefined);
  }, []);
  if (!state?.available) return null;

  const run = async (action: () => Promise<RestrictedState>, done: string) => {
    setBusy(true);
    setError("");
    try {
      setState(await action());
      setPassword(null);
      notify(done, "success");
      onChange();
    } catch (e) {
      const message = e instanceof ApiError ? e.message : "That did not work.";
      if (password === null) notify(message, "error"); // no form to show it in
      else setError(message);
    }
    setBusy(false);
  };
  const save = (e: FormEvent) => {
    e.preventDefault();
    void run(() => api.setRestricted(password ?? ""), state.on ? "Password for restricted access changed." : "Restricted access is on.");
  };
  const turnOff = async () => {
    const ok = await confirm({
      title: "Turn off restricted access?",
      message: "Browsers that use it are signed out, and their waiting downloads are canceled.",
      action: "Turn off",
      destructive: true,
    });
    if (ok) await run(api.removeRestricted, "Restricted access is off.");
  };

  return (
    <div className="setting">
      <div className="setting-text">
        {/* On: the dot that "Signed in" has. Off: "Set up…" says it. */}
        <strong className={state.on ? "setting-state ok" : undefined}>
          Restricted access{state.on && <span className="sr-only">, on</span>}
        </strong>
        <span>
          A second password that only allows searching and downloading to a device.
          {state.from_env && " Set in .env (RESTRICTED_PASSWORD); change it there."}
          {state.on && !state.from_env && password !== null && " Whoever uses the old password is signed out."}
        </span>
      </div>
      {!state.from_env && password === null && (
        <div className="setting-control">
          {state.on && (
            <button className="btn btn-plain btn-small" disabled={busy} onClick={turnOff}>Turn off</button>
          )}
          <button className="btn btn-gray btn-small" disabled={busy} onClick={() => { setError(""); setPassword(""); }}>
            {state.on ? "Change…" : "Set up…"}
          </button>
        </div>
      )}
      {password !== null && (
        <form className="setting-body form" onSubmit={save}>
          {error && <Notice tone="bad" role="alert">{error}</Notice>}
          {/* Another user name than the main password has, so that a password
              manager does not replace that one. */}
          <input type="text" name="username" autoComplete="username" value="calavera-restricted" readOnly hidden />
          <div>
            <label className="field-label" htmlFor="restricted-password">Password for restricted access</label>
            <PasswordField id="restricted-password" value={password} onChange={setPassword} autoComplete="new-password" minLength={8}
              placeholder="At least 8 characters" autoFocus />
          </div>
          <div className="actions">
            <button className="btn btn-filled btn-small" disabled={busy || password.length < 8}>{state.on ? "Change password" : "Turn on"}</button>
            <button type="button" className="btn btn-plain btn-small" onClick={() => { setError(""); setPassword(null); }}>Cancel</button>
          </div>
        </form>
      )}
    </div>
  );
}
