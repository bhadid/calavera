import { useSyncExternalStore } from "react";
import { COVER_SIZES, SAMPLE_RATES, type FileSettings } from "./types";

// What files someone with restricted access gets, kept per browser like the
// theme and sent along with each download (api.addJobs). Only what differs
// from this Calavera's own settings is kept: the rest follows those.
const KEY = "calavera-files";

export type FileChoices = Partial<FileSettings>;

/** Only what the server accepts: anything else would have every download refused. */
function valid(stored: unknown): FileChoices {
  const { flac, lyrics, max_sample_rate, cover_size } = (stored ?? {}) as FileChoices;
  return {
    ...(typeof flac === "boolean" && { flac }),
    ...(typeof lyrics === "boolean" && { lyrics }),
    ...(SAMPLE_RATES.some((rate) => rate === max_sample_rate) && { max_sample_rate }),
    ...(COVER_SIZES.some((size) => size === cover_size) && { cover_size }),
  };
}

function read(): FileChoices {
  try {
    return valid(JSON.parse(localStorage.getItem(KEY) ?? "null"));
  } catch {
    return {};
  }
}

let current = read();
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  // Another tab changed them: this one's next download uses them as well.
  const changed = (event: StorageEvent) => {
    if (event.key !== KEY && event.key !== null) return;
    current = read();
    listener();
  };
  listeners.add(listener);
  window.addEventListener("storage", changed);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", changed);
  };
}

function choose(choices: FileChoices) {
  current = choices;
  try {
    if (Object.keys(choices).length) localStorage.setItem(KEY, JSON.stringify(choices));
    else localStorage.removeItem(KEY);
  } catch {
    // Private windows may refuse storage; the choice then lasts for this page only.
  }
  listeners.forEach((listener) => listener());
}

/** This browser's choices, to send with a download. */
export function fileChoices(): FileChoices {
  return current;
}

/** The file settings in effect in this browser, given this Calavera's own, and a function that changes them. */
export function useFileChoices(defaults: FileSettings) {
  const choices = useSyncExternalStore(subscribe, () => current);
  const change = (values: FileChoices) => {
    const differs = ([key, value]: [string, unknown]) => value !== defaults[key as keyof FileSettings];
    choose(valid(Object.fromEntries(Object.entries({ ...current, ...values }).filter(differs))));
  };
  return { files: { ...defaults, ...choices }, change };
}
