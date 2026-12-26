import { useEffect, useRef } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import "../lib/accent"; // applies the saved accent and draws the tab icon
import { isRestricted } from "../lib/access";
import { api, leftReloadedPage } from "../lib/api";
import { bytes, plural } from "../lib/format";
import { useInstanceName } from "../lib/name";
import { useStore } from "../lib/store";
import type { Status } from "../lib/types";
import { Backdrop } from "./Backdrop";
import { useConfirm } from "./Confirm";
import { DotsLogo } from "./DotsLogo";
import { Icon, type IconName } from "./Icon";

// The same four destinations are a sidebar on wide screens and a tab bar on
// phones, as in Apple's own apps.
const PAGES: { to: string; label: string; icon: IconName }[] = [
  { to: "/search", label: "Search", icon: "search" },
  { to: "/queue", label: "Queue", icon: "queue" },
  { to: "/settings", label: "Settings", icon: "settings" },
  { to: "/account", label: "Account", icon: "user" },
];

/** With restricted access there is no Account page: the Apple account is not
 *  theirs. Signing out takes its place in the tab bar. */
const nav = () => PAGES.filter((page) => page.to !== "/account" || !isRestricted());

export type Tone = "ok" | "warn" | "bad";

export function accountState(status: Status | null): { tone: Tone; text: string } {
  if (!status) return { tone: "warn", text: "Checking" };
  const { wrapper } = status;
  if (isRestricted()) {
    if (wrapper.ready) return { tone: "ok", text: "Ready" };
    return wrapper.phase === "starting" ? { tone: "warn", text: "Connecting" } : { tone: "bad", text: "Not available" };
  }
  if (wrapper.ready) return { tone: "ok", text: "Signed in" };
  if (!wrapper.reachable) return { tone: "bad", text: "Wrapper offline" };
  if (wrapper.phase === "needs_fix") return { tone: "bad", text: "Needs a fix" };
  if (wrapper.phase === "waiting_for_clock") return { tone: "warn", text: "Waiting for clock" };
  if (wrapper.phase === "running" && !wrapper.auth.ok) return { tone: "bad", text: "Session expired" };
  if (wrapper.phase === "awaiting_2fa") return { tone: "warn", text: "Code needed" };
  if (wrapper.phase === "starting" || wrapper.phase === "logging_in") return { tone: "warn", text: "Connecting" };
  return { tone: "bad", text: "Not signed in" };
}

/** The library's state for the sidebar; null without one. */
export function libraryState(status: Status | null): { tone: Tone; text: string } | null {
  if (!status) return { tone: "warn", text: "Checking" };
  if (!status.library) return null;
  return status.library.ok ? { tone: "ok", text: `${bytes(status.library.free_bytes)} free` } : { tone: "bad", text: "Unavailable" };
}

function State({ tone, text }: { tone: Tone; text: string }) {
  return (
    <span className={`state ${tone}`}>
      <span className="dot" aria-hidden="true" />
      {text}
    </span>
  );
}

const BANNER_ICON = { success: "check", error: "warning", info: "info" } as const;

export function Layout() {
  const { toasts, dismiss, jobs, status, connected, signedOut, jobsLoaded } = useStore();
  const active = jobs.filter((j) => j.status === "queued" || j.status === "running").length;
  const account = accountState(status);
  const library = isRestricted() ? null : libraryState(status);
  const link: { tone: Tone; text: string } = signedOut
    ? { tone: "bad", text: "Signed out" }
    : connected
      ? { tone: "ok", text: "Live" }
      : { tone: jobsLoaded ? "bad" : "warn", text: jobsLoaded ? "Reconnecting" : "Connecting" };

  // A reloaded page asks Apple afresh (lib/api.ts); that ends on leaving it.
  const location = useLocation();
  const arrived = useRef(true);
  useEffect(() => {
    if (arrived.current) arrived.current = false;
    else leftReloadedPage();
  }, [location.pathname]);

  const confirm = useConfirm();
  /** With restricted access. Asks first if downloads would be lost, and in the
   *  tab bar always: there a tap beside the next tab must not sign out. */
  const signOut = async (alwaysAsk: boolean) => {
    const waiting = jobs.filter((job) => job.status === "queued").length;
    if (alwaysAsk || waiting > 0) {
      const ok = await confirm({
        title: "Sign out?",
        message:
          waiting > 0
            ? `${plural(waiting, "waiting download")} will be canceled.`
            : "To use Calavera again on this device, you need the password.",
        action: "Sign out",
        destructive: true,
      });
      if (!ok) return;
    }
    await api.signOut().catch(() => undefined);
    window.location.reload();
  };

  const name = useInstanceName();
  // The background drifts while downloads are queued or running.
  const queueWorking = jobs.some((job) => job.status === "queued" || job.status === "running");

  return (
    <div className="app">
      <Backdrop active={queueWorking} />
      <aside className="sidebar">
        <NavLink to="/search" className="brand" aria-label={`${name}, go to search`} title={name}>
          <DotsLogo size={34} />
          <span className="brand-name">{name}</span>
        </NavLink>
        <nav className="nav" aria-label="Main">
          {nav().map((item) => (
            <NavLink key={item.to} to={item.to} className={({ isActive }) => (isActive ? "active" : "")}>
              <Icon name={item.icon} size={22} />
              <span>{item.label}</span>
              {item.to === "/queue" && active > 0 && (
                <span className="count">
                  {active}
                  <span className="sr-only"> in the queue</span>
                </span>
              )}
              {item.to === "/account" && account.tone !== "ok" && (
                <span className="count warn">
                  <span aria-hidden="true">●</span>
                  <span className="sr-only">{account.text}</span>
                </span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="side-status" role="status">
          {isRestricted() ? (
            // Only when they do not work, like the connection below.
            account.tone === "bad" && (
              <div>
                <span className="muted">Downloads</span>
                <State {...account} />
              </div>
            )
          ) : (
            <NavLink to="/account">
              <span className="muted">Apple Music</span>
              <State {...account} />
            </NavLink>
          )}
          {library && (
            <NavLink to="/settings">
              <span className="muted">Library</span>
              <State {...library} />
            </NavLink>
          )}
          {/* Only when something is wrong: a live connection needs no line. */}
          {link.tone !== "ok" && (
            <div>
              <span className="muted">Connection</span>
              <State {...link} />
            </div>
          )}
        </div>
        {isRestricted() && (
          <button type="button" className="side-sign-out" onClick={() => signOut(false)}>
            Sign out
          </button>
        )}
      </aside>

      <main className="main">
        <div className="content">
          <Outlet />
        </div>
      </main>

      <nav className="tabbar" aria-label="Main">
        {nav().map((item) => (
          <NavLink key={item.to} to={item.to} className={({ isActive }) => `tab${isActive ? " active" : ""}`}>
            <Icon name={item.icon} size={25} />
            <span>{item.label}</span>
            {item.to === "/queue" && active > 0 && (
              <span className="badge">
                {active}
                <span className="sr-only"> in the queue</span>
              </span>
            )}
            {item.to === "/account" && account.tone !== "ok" && (
              <span className="dot-warn">
                <span className="sr-only">{account.text}</span>
              </span>
            )}
          </NavLink>
        ))}
        {isRestricted() && (
          <button type="button" className="tab" onClick={() => signOut(true)}>
            <Icon name="signOut" size={25} />
            <span>Sign out</span>
          </button>
        )}
      </nav>

      {/* The app's own messages, as capsules over the page: a lasting state
          (signed out, reconnecting) first, then the short ones (toasts). */}
      <div className="banners" role="status" aria-live="polite">
        {signedOut ? (
          <div className="banner banner-alert" role="alert">
            <span className="banner-icon"><Icon name="lock" size={16} /></span>
            <span className="banner-text">You were signed out.</span>
            <button type="button" className="btn btn-filled" onClick={() => window.location.reload()}>
              Sign in
            </button>
          </div>
        ) : (
          jobsLoaded &&
          !connected && (
            <div className="banner banner-alert">
              <span className="banner-icon"><span className="spinner" aria-hidden="true" /></span>
              <span className="banner-text">Connection lost. Reconnecting…</span>
            </div>
          )
        )}
        {toasts.map((t) => (
          <button key={t.id} className={`banner banner-${t.kind}`} onClick={() => dismiss(t.id)} aria-label={`${t.message} Dismiss.`}>
            <span className="banner-icon"><Icon name={BANNER_ICON[t.kind]} size={16} /></span>
            <span className="banner-text">{t.message}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** Back to where the user came from; a directly opened link has no history. */
export function BackBar({ fallback = "/search", label = "Back" }: { fallback?: string; label?: string }) {
  return (
    <div className="backbar">
      <BackButton fallback={fallback} label={label} />
    </div>
  );
}

function BackButton({ fallback, label }: { fallback: string; label: string }) {
  const navigate = useNavigate();
  return (
    <button className="back" onClick={() => (window.history.length > 1 ? navigate(-1) : navigate(fallback))}>
      <Icon name="back" size={22} weight={2.4} />
      {label}
    </button>
  );
}
