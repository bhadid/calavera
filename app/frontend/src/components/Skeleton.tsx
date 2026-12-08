import { span } from "./tiles";

/**
 * The shape of a page's tiles while it loads, shimmering, instead of the
 * word "Loading…". `tiles`: how many rows of full-width tiles, each with
 * `lines` lines of text. Screen readers hear "Loading".
 */
export function Skeleton({ tiles = 2, lines = 3, heading = true }: { tiles?: number; lines?: number; heading?: boolean }) {
  return (
    <div className="skeleton" role="status" aria-label="Loading">
      {Array.from({ length: tiles }, (_, t) => (
        <div key={t} className="skeleton-part">
          {heading && <i className="skeleton-heading" />}
          <div className="tile skeleton-tile" style={span(2, 4, 6)}>
            {Array.from({ length: lines }, (_, l) => (
              <i key={l} style={{ width: `${[45, 85, 65, 75][l % 4]}%` }} />
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
