import { useCallback, useState } from "react";

// Whether the background skulls drift, kept per browser like the theme: a
// browser seen over a remote desktop can stop them without stopping them
// everywhere. Moving is the default: nothing is stored for it.
// public/theme.js applies a stored choice before first paint.
const KEY = "calavera-backdrop";

function read(): boolean {
  try {
    return localStorage.getItem(KEY) !== "still";
  } catch {
    return true;
  }
}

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

/** Whether the background moves, and a function that sets it. */
export function useMovingBackdrop(): [boolean, (moving: boolean) => void] {
  const [moving, setMoving] = useState<boolean>(read);
  const set = useCallback((next: boolean) => {
    apply(next);
    setMoving(next);
  }, []);
  return [moving, set];
}
