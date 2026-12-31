import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, type AuthState } from "../lib/api";
import { dayAndTime, duration } from "../lib/format";
import { useSecondsLeft, useSignIn } from "../lib/hooks/signIn";
import { useConfirm } from "../components/Confirm";
import { Icon } from "../components/Icon";
import { accountState } from "../components/Layout";
import { PasswordField } from "../components/PasswordField";
import { RestrictedAccess } from "../components/RestrictedAccess";
import { Sessions } from "../components/Sessions";
import { Skeleton } from "../components/Skeleton";
import { Notice, span } from "../components/tiles";

// Laid out as Settings: a heading above each tile, and rows with the text on
// the left and the control on the right.

/** "de" → "Germany" (in the browser's language), falling back to the code. */
function storeName(code: string): string {
  try {
    return new Intl.DisplayNames(undefined, { type: "region" }).of(code.toUpperCase()) ?? code;
  } catch {
    return code;
  }
}

function Countdown({ deadline }: { deadline: number }) {
  return <strong className="num">{duration(useSecondsLeft(deadline) * 1000)} min</strong>;
}

/** Calavera's own login: the password (unless it is set in .env) and signing out. */
function CalaveraSection() {
  const [auth, setAuth] = useState<AuthState | null>(null);
  const [changing, setChanging] = useState(false);
  // Password changes: each one signs out browsers, so the list is read again.
  const [changes, setChanges] = useState(0);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.authState().then(setAuth, () => undefined);
  }, []);
  if (!auth?.enabled) return null;

  const close = () => {
    setChanging(false);
    setCurrent("");
    setNext("");
  };
  const change = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      await api.changePassword(current, next);
      close();
      setMessage({ tone: "ok", text: "Password changed. Other browsers with full access have to sign in again." });
      setChanges((n) => n + 1);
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
    <>
      <h2 className="section-title">Calavera</h2>
      {message && <Notice tone={message.tone} role={message.tone === "bad" ? "alert" : "status"}>{message.text}</Notice>}
      <div className="bento bento-fit">
        <section className="tile" style={span(2, 4, 6)} aria-label="Calavera">
          <div>
            <div className="setting">
              <div className="setting-text">
                <strong>Password</strong>
                <span>
                  {auth.from_env
                    ? "Set in .env (APP_PASSWORD); change it there."
                    : changing
                      ? "Other browsers with full access have to sign in again after a change."
                      : "Your login with full access."}
                </span>
              </div>
              {!auth.from_env && !changing && (
                <div className="setting-control">
                  <button className="btn btn-gray btn-small" onClick={() => { setMessage(null); setChanging(true); }}>
                    Change…
                  </button>
                </div>
              )}
              {changing && (
                <form className="setting-body form" onSubmit={change}>
                  <input type="text" name="username" autoComplete="username" value="calavera" readOnly hidden />
                  <div className="form-two">
                    <div>
                      <label className="field-label" htmlFor="current-password">Current password</label>
                      <PasswordField id="current-password" value={current} onChange={setCurrent} autoComplete="current-password" autoFocus />
                    </div>
                    <div>
                      <label className="field-label" htmlFor="new-password">New password</label>
                      <PasswordField id="new-password" value={next} onChange={setNext} autoComplete="new-password" minLength={8}
                        placeholder="At least 8 characters" />
                    </div>
                  </div>
                  <div className="actions">
                    <button className="btn btn-filled btn-small" disabled={busy || !current || next.length < 8}>Change password</button>
                    <button type="button" className="btn btn-plain btn-small" onClick={close}>Cancel</button>
                  </div>
                </form>
              )}
            </div>
            <RestrictedAccess onChange={() => setChanges((n) => n + 1)} />
            <div className="setting">
              <div className="setting-text">
                <strong>This browser</strong>
                <span>Signed out after 30 days without use.</span>
              </div>
              <div className="setting-control">
                <button className="btn btn-gray btn-small" onClick={signOut}>Sign out</button>
              </div>
            </div>
          </div>
        </section>
      </div>
      <Sessions key={changes} />
    </>
  );
}

/** The wrapper's log: its last lines, or all of them (always while signing in). */
function WrapperLog({ lines, inProgress }: { lines: string[]; inProgress: boolean }) {
  const [all, setAll] = useState(false);
  const open = all || inProgress;
  return (
    <>
      <h2 className="section-title">
        Wrapper log
        {!inProgress && lines.length > 3 && (
          <button className="btn btn-plain btn-small" onClick={() => setAll(!all)} aria-expanded={open}>
            {all ? "Show less" : "Show all"}
          </button>
        )}
      </h2>
      <div className="bento bento-fit">
        <section className="tile tile-console" style={span(2, 4, 6)} aria-label="Wrapper log">
          <pre className="console" tabIndex={0}>
            {(open ? lines : lines.slice(-3)).join("\n")}
          </pre>
        </section>
      </div>
    </>
  );
}

export function AccountPage() {
  const {
    status, wrapper, login, inProgress, logLines, step,
    email, setEmail, password, setPassword, code, setCode, error, busy, submitLogin, submitCode, signOut,
  } = useSignIn();
  const confirm = useConfirm();
  const account = accountState(status);
  // Signed in, the form waits behind a button: signing in again is rare.
  const [again, setAgain] = useState(false);
  // A finished sign-in puts the form away again.
  const loginState = login?.state;
  useEffect(() => {
    if (loginState === "succeeded") setAgain(false);
  }, [loginState]);
  // While the wrapper starts with a new session there is nothing to fill in.
  // Nor while it waits for the clock: Apple would not get a sign-in either.
  const showForm = wrapper
    ? again || inProgress || (!wrapper.ready && wrapper.phase !== "starting" && wrapper.phase !== "waiting_for_clock")
    : false;
  const askSignOut = async () => {
    const ok = await confirm({
      title: "Sign out of Apple?",
      message: "The Apple session is deleted from this server. Nothing can be downloaded until someone signs in again. Your music and your settings stay.",
      action: "Sign out",
      destructive: true,
    });
    if (!ok) return;
    setAgain(false);
    await signOut();
  };
  const expired = wrapper?.phase === "running" && !wrapper.auth.ok && !inProgress;

  return (
    <div className="page">
      <header className="top">
        <h1>Account</h1>
      </header>
      {!status || !wrapper || !login ? (
        <Skeleton tiles={2} lines={2} />
      ) : (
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
          {wrapper.phase === "waiting_for_clock" && (
            <Notice tone="warn" role="alert">
              <strong>Waiting for the server's clock.</strong> Apple would refuse a session started now: {wrapper.clock}.
              The wrapper starts by itself once the clock is right (NTP).
            </Notice>
          )}
          {expired && (
            <Notice tone="bad" role="alert">
              <strong>Apple no longer accepts this session.</strong> {wrapper.auth.problem}
              {wrapper.auth.since && ` Since ${dayAndTime(wrapper.auth.since)}.`} The queue waits until you sign in again.
            </Notice>
          )}
          {login.state === "failed" && <Notice tone="bad" role="alert">{login.message}</Notice>}
          {error && <Notice tone="bad" role="alert">{error}</Notice>}

          <h2 className="section-title">Apple Music</h2>
          <div className="bento bento-fit">
            <section className="tile" style={span(2, 4, 6)} aria-label="Apple Music">
              <div>
                <div className="setting">
                  <div className="setting-text">
                    <strong className={`setting-state ${account.tone}`}>{account.text}</strong>
                    <span>
                      {wrapper.ready
                        ? "Downloads are ready. The session is kept unless Apple ends it."
                        : expired
                          ? "The session has expired. Sign in again to keep downloading."
                          : wrapper.phase === "starting"
                            ? "A session exists; the wrapper is starting."
                            : wrapper.phase === "waiting_for_clock"
                              ? "The wrapper starts once the server's clock is right."
                            : inProgress
                              ? "Signing in…"
                              : "Sign in once; the session is kept unless Apple ends it."}
                    </span>
                  </div>
                  {wrapper.ready && !showForm && (
                    <div className="setting-control">
                      <button className="btn btn-gray btn-small" onClick={() => setAgain(true)}>
                        Sign in again
                      </button>
                    </div>
                  )}
                </div>
                {wrapper.ready && wrapper.regions.length > 0 && (
                  <div className="setting">
                    <div className="setting-text">
                      <strong>Store</strong>
                      <span>The catalogue that search and downloads use.</span>
                    </div>
                    <div className="setting-control setting-value">{wrapper.regions.map(storeName).join(", ")}</div>
                  </div>
                )}

                {wrapper.reachable && wrapper.session && !inProgress && (
                  <div className="setting">
                    <div className="setting-text">
                      <strong>Sign out of Apple</strong>
                      <span>
                        Deletes the session from this server. Apple may still list the device: you can remove it at account.apple.com.
                      </span>
                    </div>
                    <div className="setting-control">
                      <button className="btn btn-gray btn-small" onClick={askSignOut} disabled={busy}>Sign out…</button>
                    </div>
                  </div>
                )}

                {showForm && (
                  <div className="setting">
                    <div className="setting-body">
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
                            If a device only shows Allow / Don't Allow, tap Allow to see the code, or get one under Settings, then your name,
                            then Sign-In &amp; Security, then Get Verification Code.
                          </p>
                        </form>
                      ) : login.state === "running" ? (
                        <p role="status" className="muted">
                          {login.message || "Contacting Apple…"}
                        </p>
                      ) : (
                        <form className="form" onSubmit={submitLogin}>
                          <div className="form-two">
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
                              <PasswordField id="password" value={password} onChange={setPassword} autoComplete="current-password" />
                            </div>
                          </div>
                          <div className="actions">
                            <button className="btn btn-filled btn-small" disabled={busy}>
                              Sign in
                            </button>
                            {again && (
                              <button type="button" className="btn btn-plain btn-small" onClick={() => setAgain(false)}>
                                Cancel
                              </button>
                            )}
                          </div>
                          <p className="help">
                            Use an Apple ID with an active Apple Music subscription. The password is passed to the sign-in process once and
                            is not stored; only Apple's session tokens are kept. This page is served without encryption, so sign in from a
                            network you trust.
                            {wrapper.session && " Signing in again replaces the current session and pauses downloads while it runs."}
                          </p>
                        </form>
                      )}
                    </div>
                  </div>
                )}
              </div>
            </section>
          </div>

          <CalaveraSection />

          {logLines.length > 0 && <WrapperLog lines={logLines} inProgress={inProgress} />}
        </>
      )}
    </div>
  );
}
