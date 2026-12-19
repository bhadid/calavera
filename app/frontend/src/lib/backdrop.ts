import { useSyncExternalStore } from "react";

// Whether the background skulls may drift, kept per browser like the theme:
// a browser seen over a remote desktop can stop them without stopping them
// everywhere. Moving is the default: nothing is stored for it.
// head/theme.js applies a stored choice before first paint; from then on
// components/Backdrop.tsx starts and stops the drift itself.
const KEY = "calavera-backdrop";

function read(): boolean {
  try {
    return localStorage.getItem(KEY) !== "still";
  } catch {
    return true;
  }
}

let current = read();
const listeners = new Set<() => void>();

function apply(moving: boolean) {
  if (moving) delete document.documentElement.dataset.backdrop;
  else document.documentElement.dataset.backdrop = "still";
  try {
    if (moving) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, "still");
  } catch {
    // Private windows may refuse storage; the choice then lasts for this page only.
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function set(moving: boolean) {
  if (moving === current) return;
  current = moving;
  apply(moving);
  listeners.forEach((listener) => listener());
}

/** Whether the background may move (Settings → Appearance), and a function that sets it. */
export function useMovingBackdrop(): [boolean, (moving: boolean) => void] {
  return [useSyncExternalStore(subscribe, () => current), set];
}
