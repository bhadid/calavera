import { useSyncExternalStore } from "react";

// The name of this Calavera (Settings, Appearance), for every browser: above
// the navigation, in the browser tab and on the sign-in page. Empty: Calavera.
// It comes from the server (GET /api/auth, the settings); a copy is kept in
// this browser so that head/theme.js can put it in the tab before first paint.
export const DEFAULT_NAME = "Calavera";
/** As NAME_MAX in the backend's settings.py. */
export const NAME_MAX = 30;
const KEY = "calavera-name";

function stored(): string {
  try {
    return localStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
}

let current = stored();
const listeners = new Set<() => void>();

/** Show `name` (from the server) everywhere; empty shows Calavera. */
export function setInstanceName(name: string) {
  const next = name.trim();
  document.title = next || DEFAULT_NAME;
  if (next === current) return;
  current = next;
  try {
    if (next) localStorage.setItem(KEY, next);
    else localStorage.removeItem(KEY);
  } catch {
    // Private windows may refuse storage; the tab then shows Calavera until the name arrives.
  }
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The name to show: this Calavera's own, or Calavera. */
export function useInstanceName(): string {
  return useSyncExternalStore(subscribe, () => current) || DEFAULT_NAME;
}
