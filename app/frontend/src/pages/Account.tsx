import { useEffect, useState } from "react";
import { api, ApiError } from "../lib/api";
import { dayAndTime, duration } from "../lib/format";
import { useSettingsDraft } from "../lib/hooks/settings";
import type { Storefront } from "../lib/types";
import { useSecondsLeft, useSignIn } from "../lib/hooks/signIn";
import { Icon } from "../components/Icon";
import { accountState } from "../components/Layout";
import { Notice, span } from "../components/tiles";

/**
 * The store search looks in and the language of the catalogue's titles, as
 * drop-downs of what Apple offers: nothing can be mistyped, and Automatic
 * (empty) is always the first choice. Saved with the other settings.
 */
function StoreAndLanguage({ accountStore, settings }: { accountStore: string; settings: ReturnType<typeof useSettingsDraft> }) {
  const { saved, draft, set, error } = settings;
  const [stores, setStores] = useState<Storefront[] | null>(null);
  const [loadError, setLoadError] = useState("");
  useEffect(() => {
    api
      .storefronts()
      .then((r) => setStores(r.storefronts))
      .catch((e) => setLoadError(e instanceof ApiError ? e.message : "Apple's list of stores could not be loaded."));
  }, []);
  if (!draft || !saved) return null;

  const byId = new Map((stores ?? []).map((s) => [s.id, s]));
  const auto = byId.get(accountStore);
  const store = byId.get(draft.storefront || accountStore);
  // A saved value Apple does not list (or a list that did not load) stays a choice.
  const storeIds = (stores ?? []).map((s) => s.id);
  const extraStore = draft.storefront && !storeIds.includes(draft.storefront) ? draft.storefront : "";
  const languages = store?.languages ?? [];
  const extraLanguage = draft.language && !languages.includes(draft.language) ? draft.language : "";
  const notOffered = Boolean(stores && store && extraLanguage);

  return (
    <section className="tile" style={span(2, 4, 6)} aria-labelledby="store-heading">
        <div className="tile-head" id="store-heading">
          <Icon name="search" size={16} />
          Store and language
        </div>
        {error && <Notice tone="bad" role="alert">{error}</Notice>}
        {loadError && <p className="help bad">{loadError} The current choices are kept.</p>}
        <div>
          <div className="setting">
            <label className="setting-text" htmlFor="storefront">
              <strong>Store for search</strong>
              <span>Where search and album pages look. Automatic uses the store of the signed-in account (recommended): another store can list songs this account cannot download.</span>
            </label>
            <div className="setting-control">
              <div className="select">
              <select id="storefront" className="field-input" value={draft.storefront} onChange={(e) => set("storefront", e.target.value)}>
                <option value="">Automatic ({auto?.name ?? accountStore.toUpperCase()})</option>
                {extraStore && <option value={extraStore}>{extraStore.toUpperCase()}</option>}
                {(stores ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
              <Icon name="chevron" size={14} weight={2.4} />
              </div>
            </div>
          </div>
          <div className="setting">
            <label className="setting-text" htmlFor="language">
              <strong>Metadata language</strong>
              <span>
                The language of titles, genres and folder names in new downloads. Changing it can make an album that is already in
                the library land in a second folder.
              </span>
            </label>
            <div className="setting-control">
              <div className="select">
              <select id="language" className="field-input" value={draft.language} onChange={(e) => set("language", e.target.value)}>
                <option value="">Automatic{store ? ` (${store.default_language})` : ""}</option>
                {extraLanguage && <option value={extraLanguage}>{extraLanguage}</option>}
                {languages.map((tag) => (
                  <option key={tag} value={tag}>
                    {tag}
                  </option>
                ))}
              </select>
              <Icon name="chevron" size={14} weight={2.4} />
              </div>
            </div>
          </div>
          {notOffered && store && (
            <p className="help warn">
              The {store.name} store does not offer {extraLanguage}; Apple answers in {store.default_language} instead.
            </p>
          )}
        </div>
      </section>
  );
}

function Countdown({ deadline }: { deadline: number }) {
  return <strong className="num">{duration(useSecondsLeft(deadline) * 1000)} min</strong>;
}

export function AccountPage() {
  const {
    status, wrapper, login, inProgress, logLines, step,
    email, setEmail, password, setPassword, code, setCode, error, busy, submitLogin, submitCode,
  } = useSignIn();
  const account = accountState(status);
  const settings = useSettingsDraft();
  const { dirty, undo, save, saving } = settings;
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

            <StoreAndLanguage accountStore={wrapper.regions[0] ?? status.storefront} settings={settings} />
          </div>
        </>
      )}
      {dirty && (
        <div className="savebar">
          <strong>Unsaved changes</strong>
          <div className="actions">
            <button type="button" className="btn btn-gray btn-small" disabled={saving} onClick={undo}>
              Undo
            </button>
            <button type="button" className="btn btn-filled btn-small" disabled={saving} onClick={() => save()}>
              Save
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
