import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError, type AuthState } from "../lib/api";
import { DotsLogo } from "./DotsLogo";
import { Notice } from "./tiles";

const MIN_PASSWORD = 8;

/**
 * Calavera's own login, in front of the whole app: until the browser is
 * signed in, only this renders, so the app makes no requests that would be
 * refused. The first time, it asks for the setup code from the log and a
 * new password.
 */
export function Gate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    api.authState().then(setState, (e) => setFailed(e instanceof ApiError ? e.message : "Calavera could not be reached."));
  }, []);

  if (state?.signed_in) return <>{children}</>;
  return (
    <main className="gate">
      <section className="tile gate-card" aria-labelledby="gate-heading">
        <DotsLogo size={44} />
        {failed ? (
          <Notice tone="bad" role="alert">{failed}</Notice>
        ) : !state ? (
          <p className="empty">Loading…</p>
        ) : state.configured ? (
          <SignIn onDone={() => location.reload()} />
        ) : (
          <SetUp onDone={() => location.reload()} />
        )}
      </section>
    </main>
  );
}

function useSubmit(action: () => Promise<unknown>, onDone: () => void) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await action();
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
      setBusy(false);
    }
  };
  return { error, busy, submit };
}

function SignIn({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState("");
  const { error, busy, submit } = useSubmit(() => api.signIn(password), onDone);
  return (
    <form className="form" onSubmit={submit}>
      <h1 id="gate-heading">Calavera</h1>
      {error && <Notice tone="bad" role="alert">{error}</Notice>}
      {/* A user name field, hidden, so that password managers file the password under Calavera. */}
      <input type="text" name="username" autoComplete="username" value="calavera" readOnly hidden />
      <div>
        <label className="field-label" htmlFor="gate-password">Password</label>
        <input
          id="gate-password"
          className="field-input"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoFocus
          required
        />
      </div>
      <div className="actions">
        <button className="btn btn-filled" disabled={busy || !password}>Sign in</button>
      </div>
      <p className="help">
        Forgot it? On the server: <code>docker compose exec app python -m calavera reset-password</code>
      </p>
    </form>
  );
}

function SetUp({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const mismatch = again.length > 0 && again !== password;
  const { error, busy, submit } = useSubmit(() => api.setUp(code, password), onDone);
  return (
    <form className="form" onSubmit={submit}>
      <h1 id="gate-heading">Welcome to Calavera</h1>
      <p className="muted">
        Choose the password that opens Calavera. To show that this is your server, enter the setup code from its log:{" "}
        <code>docker compose logs app</code>
      </p>
      {error && <Notice tone="bad" role="alert">{error}</Notice>}
      <div>
        <label className="field-label" htmlFor="gate-code">Setup code</label>
        <input
          id="gate-code"
          className="field-input code-input"
          autoComplete="one-time-code"
          autoCapitalize="characters"
          spellCheck={false}
          placeholder="ABCD-EFGH"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          autoFocus
          required
        />
      </div>
      <input type="text" name="username" autoComplete="username" value="calavera" readOnly hidden />
      <div>
        <label className="field-label" htmlFor="gate-new">New password</label>
        <input
          id="gate-new"
          className="field-input"
          type="password"
          autoComplete="new-password"
          minLength={MIN_PASSWORD}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
      </div>
      <div>
        <label className="field-label" htmlFor="gate-again">Password again</label>
        <input
          id="gate-again"
          className="field-input"
          type="password"
          autoComplete="new-password"
          value={again}
          onChange={(e) => setAgain(e.target.value)}
          aria-invalid={mismatch}
          required
        />
      </div>
      <div className="actions">
        <button className="btn btn-filled" disabled={busy || !code || password.length < MIN_PASSWORD || again !== password}>
          Set password
        </button>
      </div>
      <p className="help">
        At least {MIN_PASSWORD} characters. Every browser that opens Calavera needs it; one sign-in lasts 30 days from its last use.
      </p>
    </form>
  );
}
