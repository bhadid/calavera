import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, type AuthState } from "../lib/api";
import { dayAndTime, duration } from "../lib/format";
import { useSecondsLeft, useSignIn } from "../lib/hooks/signIn";
import { Icon } from "../components/Icon";
import { accountState } from "../components/Layout";
import { Notice, span } from "../components/tiles";

function Countdown({ deadline }: { deadline: number }) {
  return <strong className="num">{duration(useSecondsLeft(deadline) * 1000)} min</strong>;
}

/** Calavera's own login: sign out, and change the password (unless it is set in .env). */
function CalaveraLogin() {
  const [auth, setAuth] = useState<AuthState | null>(null);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.authState().then(setAuth, () => undefined);
  }, []);
  if (!auth?.enabled) return null;

  const change = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      await api.changePassword(current, next);
      setCurrent("");
      setNext("");
      setMessage({ tone: "ok", text: "Password changed. Other browsers have to sign in again." });
    } catch (err) {
      setMessage({ tone: "bad", text: err instanceof ApiError ? err.message : "The password was not changed." });
    }
    setBusy(false);
  };
  const signOut = async () => {
    await api.signOut().catch(() => undefined);
    location.reload();
  };

  return (
    <section className="tile" style={span(2, 4, 6)} aria-labelledby="calavera-login-heading">
      <div className="tile-head" id="calavera-login-heading">
        <Icon name="key" size={16} />
        Calavera password
      </div>
      <p className="muted">
        {auth.from_env
          ? "The password is set in .env (APP_PASSWORD); change it there."
          : "Every browser that opens Calavera signs in with it. A sign-in lasts 30 days from its last use."}
      </p>
      {!auth.from_env && (
        <form className="form" onSubmit={change}>
          <input type="text" name="username" autoComplete="username" value="calavera" readOnly hidden />
          <div>
            <label className="field-label" htmlFor="current-password">Current password</label>
            <input id="current-password" className="field-input" type="password" autoComplete="current-password"
              value={current} onChange={(e) => setCurrent(e.target.value)} required />
          </div>
          <div>
            <label className="field-label" htmlFor="new-password">New password</label>
            <input id="new-password" className="field-input" type="password" autoComplete="new-password" minLength={8}
              value={next} onChange={(e) => setNext(e.target.value)} required />
          </div>
          {message && <Notice tone={message.tone} role={message.tone === "bad" ? "alert" : "status"}>{message.text}</Notice>}
          <div className="actions">
            <button className="btn btn-gray btn-small" disabled={busy || !current || next.length < 8}>Change password</button>
          </div>
        </form>
      )}
      <div className="actions">
        <button className="btn btn-gray btn-small" onClick={signOut}>Sign out of Calavera</button>
      </div>
    </section>
  );
}

export function AccountPage() {
  const {
    status, wrapper, login, inProgress, logLines, step,
    email, setEmail, password, setPassword, code, setCode, error, busy, submitLogin, submitCode,
  } = useSignIn();
  const account = accountState(status);
  // Signed in, the form waits behind a button: signing in again is rare.
  const [again, setAgain] = useState(false);
  // A finished sign-in puts the form away again.
  const loginState = login?.state;
  useEffect(() => {
    if (loginState === "succeeded") setAgain(false);
  }, [loginState]);
  // While the wrapper starts with a new session there is nothing to fill in.
  const showForm = wrapper ? again || inProgress || (!wrapper.ready && wrapper.phase !== "starting") : false;
  const expired = wrapper?.phase === "running" && !wrapper.auth.ok && !inProgress;

  return (
    <div className="page">
      <header className="top">
        <h1>Account</h1>
      </header>
      {!status || !wrapper || !login ? (
        <p className="empty">Loading…</p>
      ) : (
        <>
          {(login.state === "failed" || error || !wrapper.reachable || wrapper.phase === "needs_fix" || expired) && (
            <>
              {!wrapper.reachable && (
                <Notice tone="bad" role="alert">
                  The wrapper container is not answering. Check <code>docker compose ps</code> and <code>docker compose logs wrapper</code>.
                </Notice>
              )}
              {wrapper.reachable && wrapper.phase === "needs_fix" && (
                <Notice tone="bad" role="alert">
                  <strong>The wrapper cannot use its volumes.</strong> {wrapper.problem}
                </Notice>
              )}
              {expired && (
                <Notice tone="bad" role="alert">
                  <strong>Apple no longer accepts this session.</strong> {wrapper.auth.problem}
                  {wrapper.auth.since && ` Since ${dayAndTime(wrapper.auth.since)}.`} Downloads fail until you sign in again.
                </Notice>
              )}
              {login.state === "failed" && <Notice tone="bad" role="alert">{login.message}</Notice>}
              {error && <Notice tone="bad" role="alert">{error}</Notice>}
            </>
          )}

          <div className="bento">
            <section className="tile" style={span(2, 4, 6)} aria-labelledby="signin-heading">
              <div className="tile-head">
                <Icon name="note" size={16} />
                Apple Music
              </div>
              <p className={`big ${account.tone === "ok" ? "ok" : account.tone}`} id="signin-heading">
                {account.text}
              </p>
              <p className="muted">
                {wrapper.ready
                  ? `Store: ${wrapper.regions.join(", ")}. Downloads are ready.`
                  : expired
                    ? "The session has expired. Sign in again to keep downloading."
                    : wrapper.phase === "starting"
                      ? "A session exists; the wrapper is starting."
                      : inProgress
                        ? "Signing in…"
                        : "Sign in once; the session is kept until Apple ends it."}
              </p>
              {!showForm ? (
                wrapper.ready && (
                  <div className="actions">
                    <button className="btn btn-gray btn-small" onClick={() => setAgain(true)}>
                      Sign in again
                    </button>
                  </div>
                )
              ) : (
              <>
              <div className="tile-bar" style={{ marginTop: 8 }}>
                <h2>{wrapper.session ? "Sign in again" : "Sign in"}</h2>
                <ol className="steps" aria-label="Sign-in steps">
                  {["Apple ID", "Code", "Done"].map((label, index) => (
                    <li
                      key={label}
                      className={`pill${index === step ? " pill-accent" : index < step ? " pill-ok" : ""}`}
                      aria-current={index === step ? "step" : undefined}
                    >
                      {index < step && <Icon name="check" size={12} weight={3} />}
                      {index + 1}. {label}
                    </li>
                  ))}
                </ol>
              </div>

              {login.state === "awaiting_2fa" ? (
                <form className="form" onSubmit={submitCode}>
                  <p>
                    Apple sent a 6-digit code to your trusted devices. Enter it within{" "}
                    {login.twofa_deadline ? <Countdown deadline={login.twofa_deadline} /> : "ten minutes"}.
                  </p>
                  <div>
                    <label className="field-label" htmlFor="code">
                      Verification code
                    </label>
                    <input
                      id="code"
                      className="field-input code-input"
                      inputMode="numeric"
                      autoComplete="one-time-code"
                      pattern="\d{6}"
                      maxLength={6}
                      value={code}
                      onChange={(e) => setCode(e.target.value)}
                      autoFocus
                      required
                    />
                  </div>
                  <div className="actions">
                    <button className="btn btn-filled" disabled={busy || code.length !== 6}>
                      Verify
                    </button>
                  </div>
                  <p className="help">
                    If a device only shows Allow / Don't Allow, tap Allow to see the code, or get one under Settings, then your name, then
                    Sign-In &amp; Security, then Get Verification Code.
                  </p>
                </form>
              ) : login.state === "running" ? (
                <p role="status" className="muted">
                  {login.message || "Contacting Apple…"}
                </p>
              ) : (
                <form className="form" onSubmit={submitLogin}>
                  <p className="muted">Use an Apple ID with an active Apple Music subscription.</p>
                  <div>
                    <label className="field-label" htmlFor="apple-id">
                      Apple ID
                    </label>
                    <input
                      id="apple-id"
                      className="field-input"
                      type="email"
                      autoComplete="username"
                      autoCapitalize="off"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      required
                    />
                  </div>
                  <div>
                    <label className="field-label" htmlFor="password">
                      Password
                    </label>
                    <input
                      id="password"
                      className="field-input"
                      type="password"
                      autoComplete="current-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      required
                    />
                  </div>
                  <div className="actions">
                    <button className="btn btn-filled" disabled={busy}>
                      Sign in
                    </button>
                  </div>
                  <p className="help">
                    The password is passed to the sign-in process once and is not stored; only Apple's session tokens are kept. This page is
                    served without encryption, so sign in from a network you trust.
                    {wrapper.session && " Signing in again replaces the current session and pauses downloads while it runs."}
                  </p>
                </form>
              )}
              </>
              )}
            </section>

            <CalaveraLogin />

            {logLines.length > 0 && (
              <section className="tile tile-console" style={span(2, 4, 6)} aria-labelledby="log-heading">
                <div className="tile-head" id="log-heading">
                  <Icon name="terminal" size={16} />
                  Wrapper log
                </div>
                <pre className="console" tabIndex={0} aria-label="Wrapper log">
                  {logLines.join("\n")}
                </pre>
              </section>
            )}
          </div>
        </>
      )}
    </div>
  );
}
