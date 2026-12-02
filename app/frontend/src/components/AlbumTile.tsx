import { useId, useRef } from "react";
import { Link } from "react-router-dom";
import { albumPath, qualityLabel, year } from "../lib/format";
import { useQueueItem } from "../lib/hooks/queueItem";
import { useLibraryProblem } from "../lib/store";
import type { Album } from "../lib/types";
import { Icon } from "./Icon";
import { JobRing } from "./JobRing";
import { Cover } from "./tiles";

/** What a tile tells the album page it opens. */
export interface AlbumLinkState {
  otherRelease?: boolean;
}

/**
 * Adds an item to the library (through the queue), or shows that it is
 * queued, downloading or owned. Without a library (the kiosk edition) it
 * downloads to the device instead: the browser saves the files when they
 * are ready, and until they are sent the button is a Save link to them, for
 * a browser that held the download back. Compact, it is a round icon button, and the
 * states take the same width so that a list of them lines up. `name`: what
 * the item is called, for the compact button's label.
 */
export function QueueButton({ url, appleId, inLibrary, name, compact = false }: {
  url: string; appleId: string; inLibrary?: string | null; name?: string; compact?: boolean;
}) {
  const { state, job, busy, add, hasLibrary, saveUrl } = useQueueItem(url, appleId, inLibrary);
  const libraryProblem = useLibraryProblem();
  const shape = compact ? " owned-compact" : "";
  if ((state === "queued" || state === "running") && job) {
    return (
      <span className={`owned owned-wait${shape}`} title={compact ? (state === "running" ? "Downloading" : "Queued") : undefined}>
        <JobRing job={job} size={18} />
        {compact ? <span className="sr-only">{state === "running" ? "Downloading" : "Queued"}</span> : state === "running" ? "Downloading" : "Queued"}
      </span>
    );
  }
  if (state === "owned") {
    return (
      <span className={`owned${shape}`} title={inLibrary ?? (compact ? "In library" : undefined)}>
        <Icon name="check" size={17} weight={2.6} />
        {compact ? <span className="sr-only">In library</span> : "In library"}
      </span>
    );
  }
  if (state === "ready") {
    const save = name ? `Save ${name}` : "Save";
    return (
      <a href={saveUrl} download className={`btn btn-filled btn-small${compact ? " btn-icon" : " btn-add"}`} aria-label={compact ? save : undefined} title={compact ? save : undefined}>
        <Icon name="download" size={17} weight={2.2} />
        {!compact && "Save"}
      </a>
    );
  }
  const label = hasLibrary ? (name && compact ? `Add ${name} to library` : "Add to library") : name && compact ? `Download ${name}` : "Download";
  return (
    <button
      className={`btn btn-tinted btn-small${compact ? " btn-icon" : " btn-add"}`}
      disabled={busy || Boolean(libraryProblem)}
      onClick={add}
      aria-label={compact ? label : undefined}
      title={libraryProblem ?? (compact ? label : undefined)}
    >
      <Icon name={hasLibrary ? "plus" : "download"} size={17} weight={2.2} />
      {!compact && label}
    </button>
  );
}

/** "Single", "EP" or "Album", from the title Apple gives it. */
export function kindOf(album: Album): string {
  if (album.name.endsWith(" - EP")) return "EP";
  if (album.single || album.name.endsWith(" - Single")) return "Single";
  return "Album";
}
export const shortName = (name: string) => name.replace(/ - (Single|EP)$/, "");

export function QualityPill({ traits }: { traits: string[] }) {
  const quality = qualityLabel(traits);
  if (!quality) return null;
  return <span className={`pill${quality.startsWith("Hi-Res") ? " pill-accent" : ""}`}>{quality}</span>;
}

/** An album as a small tile: cover and title open its page, where songs can be chosen. */
export function AlbumTile({ album, showArtist = true }: { album: Album; showArtist?: boolean }) {
  const to = albumPath(album.url) ?? `/album/${album.id}`;
  // The album page cannot tell an "other release" by itself; it is told.
  const state: AlbumLinkState | undefined = album.other_release ? { otherRelease: true } : undefined;
  return (
    <article className="tile album-tile">
      <Link to={to} state={state} className="cover-link" aria-label={`${album.name}: show songs`}>
        <Cover src={album.artwork} />
      </Link>
      <h3 title={album.name}>
        <Link to={to} state={state}>
          {shortName(album.name)}
        </Link>
      </h3>
      <p className="facts" title={album.artist}>
        {[showArtist ? album.artist : kindOf(album), year(album.release_date)].filter(Boolean).join(" · ")}
      </p>
      <div className="pills">
        <QualityPill traits={album.traits} />
        {album.other_release && <OtherReleasePill />}
        {album.explicit && (
          <span className="pill" title="Explicit">
            E<span className="sr-only">xplicit</span>
          </span>
        )}
      </div>
      <div className="act">
        <QueueButton url={album.url} appleId={album.id} inLibrary={album.in_library} />
      </div>
    </article>
  );
}

// React 18 does not know the popover attribute yet; it is passed through as is.
const POPOVER = { popover: "auto" } as Record<string, string>;

/** Marks a release Apple's grouping leaves out; tapping it says why. */
export function OtherReleasePill() {
  const id = useId();
  const card = useRef<HTMLDivElement>(null);
  const explanation =
    "Apple Music lists this release but leaves it out of its overview of the artist, usually because it counts it as " +
    "another edition of a release shown there: a deluxe or standard edition, a remaster, a re-release on another label, " +
    "or a single next to the EP with the same song.";
  return (
    <>
      <button type="button" className="pill" aria-controls={id} title={explanation} onClick={() => card.current?.togglePopover?.()}>
        Other release <Icon name="info" size={12} />
      </button>
      <div id={id} ref={card} className="popover" role="note" {...POPOVER}>
        {explanation}
      </div>
    </>
  );
}
