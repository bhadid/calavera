import { useCallback, useSyncExternalStore } from "react";
import { accentTokens, DEFAULT_ACCENT, type AccentChoice } from "./accentColour";
import { logoSvg } from "../components/DotsLogo";
import { api } from "./api";

// The accent choice is a setting on the server (`accent`: a hue, or null for
// monochrome), for every browser and the sign-in page (GET /api/auth). A
// copy is kept in this browser with the calculated shades, so that
// head/theme.js can apply them before first paint without repeating the
// colour maths. Monochrome is the default: nothing is stored for it, and its
// shades are in styles.css.
const KEY = "calavera-accent";

// The default icon's address as index.html gives it (hashed at build time),
// noted before the first change.
let defaultIcon: string | null = null;

/** The browser-tab icon: head/favicon.svg for the default, else the logo in the chosen shades. */
function paintFavicon(choice: AccentChoice) {
  const link = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
  if (!link) return;
  defaultIcon ??= link.getAttribute("href");
  if (choice.mono) {
    if (defaultIcon) link.href = defaultIcon;
    return;
  }
  const tokens = accentTokens(choice);
  const set = (theme: "l" | "d") => ({
    edge: tokens[`--ac-dot-edge-${theme}`], bone: tokens[`--ac-dot-bone-${theme}`], high: tokens[`--ac-dot-high-${theme}`],
  });
  link.href = `data:image/svg+xml,${encodeURIComponent(logoSvg(set("l"), set("d")))}`;
}

function read(): AccentChoice {
  try {
    const stored = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (stored && Number.isInteger(stored.hue) && stored.hue >= 0 && stored.hue < 360) return { hue: stored.hue, mono: stored.mono === true };
  } catch {
    // Storage unavailable or damaged: use the default.
  }
  return DEFAULT_ACCENT;
}

function apply(choice: AccentChoice) {
  const style = document.documentElement.style;
  const tokens = accentTokens(choice);
  // Shades stored by an earlier version may have other names: clear them all.
  for (const name of [...style].filter((n) => n.startsWith("--ac-"))) style.removeProperty(name);
  if (!choice.mono) for (const [name, value] of Object.entries(tokens)) style.setProperty(name, value);
  try {
    if (choice.mono) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, JSON.stringify({ ...choice, tokens }));
  } catch {
    // Private windows may refuse storage; the choice then lasts for this page only.
  }
  paintFavicon(choice);
}

// Shades stored by an earlier version may lack ones added since: recalculate.
let current = read();
apply(current);
const listeners = new Set<() => void>();

const same = (a: AccentChoice, b: AccentChoice) => a.mono === b.mono && (a.mono || a.hue === b.hue);

function show(next: AccentChoice) {
  if (same(next, current)) return;
  current = next;
  apply(next);
  listeners.forEach((listener) => listener());
}

/** Show the accent the server has (a hue, or null for monochrome). */
export function setAccentFromServer(hue: number | null | undefined) {
  if (hue === undefined) return; // a server older than 0.17.0
  show(hue === null ? { ...current, mono: true } : { hue, mono: false });
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/**
 * The accent choice and a setter that applies it at once and saves it on
 * the server; if saving fails, the choice before comes back and the error
 * is thrown.
 */
export function useAccent(): [AccentChoice, (choice: AccentChoice) => Promise<void>] {
  const choice = useSyncExternalStore(subscribe, () => current);
  const change = useCallback(async (next: AccentChoice) => {
    const before = current;
    show(next);
    try {
      await api.saveSettings({ accent: next.mono ? null : next.hue });
    } catch (e) {
      show(before);
      throw e;
    }
  }, []);
  return [choice, change];
}
