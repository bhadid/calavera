import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError, type AuthState } from "../lib/api";
import { setAccentFromServer } from "../lib/accent";
import { setAccess } from "../lib/access";
import { setInstanceName, useInstanceName } from "../lib/name";
import { Backdrop } from "./Backdrop";
import { DotsLogo } from "./DotsLogo";
import { Icon } from "./Icon";
import { PasswordField } from "./PasswordField";

const MIN_PASSWORD = 8;
const RESET = "docker compose exec app python -m calavera reset-password";
const SETUP_LOG = 'docker compose logs app | grep "setup code"';
// The setup code's letters (auth.py: no 0/O, 1/I/L).
const CODE_CHAR = "[A-HJ-NP-Z2-9]";

/**
 * Calavera's own login, in front of the whole app, as a lock screen: the
 * logo over the drifting skulls and one field. Until the browser is signed
 * in, only this renders, so the app makes no requests that would be refused.
 * The first time it asks for the setup code from the log, then a password.
 * A browser with restricted access is also asked, once, whose it is.
 */
export function Gate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const name = useInstanceName();

  useEffect(() => {
    api.authState().then((s) => {
      setInstanceName(s.name);
      setAccentFromServer(s.accent);
      setAccess(s.access ?? "full");
      setState(s);
    }, (e) => setFailed(e instanceof ApiError ? e.message : "The server could not be reached."));
  }, []);

  // The skulls stop while something is typed in a field here (the
  // password, the setup code), and drift again once it is left or emptied.
  const [typing, setTyping] = useState(false);
  const noteTyping = () =>
    requestAnimationFrame(() => {
      const field = document.activeElement;
      setTyping(field instanceof HTMLInputElement && field.closest(".gate") !== null && field.value !== "");
    });

  if (state?.signed_in && !state.ask_name) return <>{children}</>;
  return (
    <main className="gate" onFocus={noteTyping} onBlur={noteTyping} onInput={noteTyping}>
      <Backdrop active={!typing} />
      <div className="gate-body">
        <DotsLogo size={112} />
        {failed ? (
          <>
            <h1>{name}</h1>
            <p className="gate-error" role="alert">{failed}</p>
          </>
        ) : !state ? (
          <h1>{name}</h1>
        ) : state.ask_name ? (
          <WhoAreYou onDone={() => setState({ ...state, ask_name: false })} />
        ) : state.configured ? (
          <SignIn restrictedOnly={state.restricted_only} />
        ) : (
          <SetUp />
        )}
      </div>
    </main>
  );
}

function useSubmit(action: () => Promise<unknown>, onDone: () => void) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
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
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run();
  };
  return { error, setError, busy, run, submit };
}

/** A shell command with a Copy button (also on plain http, where the clipboard API is missing). */
function Command({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const ref = useRef<HTMLElement>(null);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const range = document.createRange();
      range.selectNodeContents(ref.current!);
      const selection = window.getSelection()!;
      selection.removeAllRanges();
      selection.addRange(range);
      document.execCommand("copy");
      selection.removeAllRanges();
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="cmd">
      <code ref={ref}>{text}</code>
      <button type="button" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
    </div>
  );
}

function SignIn({ restrictedOnly }: { restrictedOnly: boolean }) {
  const [password, setPassword] = useState("");
  const [forgot, setForgot] = useState(false);
  const { error, busy, submit } = useSubmit(() => api.signIn(password), () => location.reload());
  const name = useInstanceName();
  return (
    <form className="gate-form" onSubmit={submit}>
      <h1>{name}</h1>
      {/* A user name, hidden, so that password managers file the password under
          Calavera; always "calavera", so a new name keeps the saved password. */}
      <input type="text" name="username" autoComplete="username" value="calavera" readOnly hidden />
      <PasswordField id="gate-password" value={password} onChange={setPassword} autoComplete="current-password" autoFocus
        label="Password" placeholder="Password" round go="Sign in" canGo={!busy && password.length > 0} />
      {error && <p className="gate-error" role="alert">{error}</p>}
      {forgot && restrictedOnly ? (
        <p className="gate-note" role="status">Ask whoever runs this server.</p>
      ) : forgot ? (
        <>
          <p className="gate-note">To choose a new password, run this on the server, then reload:</p>
          <Command text={RESET} />
        </>
      ) : (
        <button type="button" className="btn btn-plain btn-small" onClick={() => setForgot(true)}>Forgot it?</button>
      )}
    </form>
  );
}

/** Everyone with restricted access has the same password, and often the same
 *  phone: this tells their browsers apart in the list with full access. */
function WhoAreYou({ onDone }: { onDone: () => void }) {
  const [name, setName] = useState("");
  const { error, busy, submit } = useSubmit(() => api.setPerson(name), onDone);
  return (
    <form className="gate-form" onSubmit={submit}>
      <h1>What’s your name?</h1>
      <p className="gate-note" id="gate-person-note">Shown to whoever runs this server.</p>
      <div className="field-pw has-go round">
        <input id="gate-person" className="field-input" type="text" autoComplete="given-name" autoCapitalize="words" spellCheck={false}
          placeholder="Your name" aria-label="Your name" aria-describedby="gate-person-note" maxLength={40}
          value={name} onChange={(e) => setName(e.target.value)} autoFocus required />
        <button type="submit" className="field-go" aria-label="Continue" disabled={busy || !name.trim()}>
          <Icon name="arrow" size={18} weight={2.4} />
        </button>
      </div>
      {error && <p className="gate-error" role="alert">{error}</p>}
    </form>
  );
}

/** The setup code typed or pasted: a whole log line works too. */
function normalizeCode(raw: string): string {
  const upper = raw.toUpperCase();
  const found = upper.match(new RegExp(`${CODE_CHAR}{4}-${CODE_CHAR}{4}`));
  if (found) return found[0].replace("-", "");
  return upper.replace(new RegExp(`[^${CODE_CHAR.slice(1, -1)}]`, "g"), "").slice(0, 8);
}

/** Eight cells over one real input, like Apple's verification code fields. */
function CodeCells({ value, onChange, disabled }: { value: string; onChange: (v: string) => void; disabled?: boolean }) {
  const [focused, setFocused] = useState(true);
  return (
    <label className={`cells${focused ? " focused" : ""}`}>
      <input
        className="cells-input"
        value={value}
        onChange={(e) => onChange(normalizeCode(e.target.value))}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        aria-label="Setup code"
        autoComplete="one-time-code"
        autoCapitalize="characters"
        autoCorrect="off"
        spellCheck={false}
        disabled={disabled}
        autoFocus
      />
      {Array.from({ length: 8 }, (_, i) => (
        <span key={i} className={`cell${i < value.length ? " filled" : ""}${i === Math.min(value.length, 7) ? " current" : ""}`} aria-hidden="true">
          {value[i] ?? ""}
          {i === 3 && <i className="cells-dash" />}
        </span>
      ))}
    </label>
  );
}

function SetUp() {
  const [code, setCode] = useState("");
  const [step, setStep] = useState<"code" | "password">("code");
  const [password, setPassword] = useState("");
  const check = useSubmit(() => api.checkSetupCode(code), () => setStep("password"));
  const finish = useSubmit(() => api.setUp(code, password), () => location.reload());

  // Eight characters: checked at once, no button needed.
  const { run: runCheck } = check;
  useEffect(() => {
    if (code.length === 8 && step === "code") void runCheck();
  }, [code]);

  if (step === "code")
    return (
      <div className="gate-form">
        <h1>Welcome</h1>
        <p className="gate-note">Setup code from the server log:</p>
        <Command text={SETUP_LOG} />
        <CodeCells value={code} onChange={(v) => { check.setError(null); setCode(v); }} disabled={check.busy} />
        {check.error && <p className="gate-error" role="alert">{check.error}</p>}
      </div>
    );
  return (
    <form className="gate-form" onSubmit={finish.submit}>
      <h1>Choose a password</h1>
      <p className="gate-note">At least {MIN_PASSWORD} characters.</p>
      <input type="text" name="username" autoComplete="username" value="calavera" readOnly hidden />
      <PasswordField id="gate-new" value={password} onChange={setPassword} autoComplete="new-password" autoFocus minLength={MIN_PASSWORD}
        label="New password" placeholder="New password" round go="Set password" canGo={!finish.busy && password.length >= MIN_PASSWORD} />
      {finish.error && <p className="gate-error" role="alert">{finish.error}</p>}
      <button type="button" className="btn btn-plain btn-small" onClick={() => { setStep("code"); setCode(""); }}>Back</button>
    </form>
  );
}
