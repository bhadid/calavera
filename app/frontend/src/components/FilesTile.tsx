import type { FileSettings } from "../lib/types";
import { Segmented, Switch } from "./Controls";
import { span } from "./tiles";

const RATES: { value: FileSettings["max_sample_rate"]; label: string }[] = [
  { value: 44100, label: "44.1" },
  { value: 48000, label: "48" },
  { value: 96000, label: "96" },
  { value: 192000, label: "192 kHz" },
];
const COVERS: { value: FileSettings["cover_size"]; label: string }[] = [
  { value: 1400, label: "1400" },
  { value: 3000, label: "3000" },
  { value: 5000, label: "5000 px" },
];

/** What the downloaded files are like: for everyone on the Settings page, for
 * this browser's downloads on the one for restricted access. */
export function FilesTile({ files, change, note }: {
  files: FileSettings;
  change: (values: Partial<FileSettings>) => void;
  note?: string;
}) {
  return (
    <section className="tile" style={span(2, 4, 6)} aria-label="Files">
      <div>
        <div className="setting">
          <div className="setting-text">
            <strong>Highest sample rate</strong>
            <span>The best version at or below this rate is downloaded.</span>
          </div>
          <div className="setting-control">
            <Segmented label="Highest sample rate" value={files.max_sample_rate} options={RATES} onChange={(v) => change({ max_sample_rate: v })} />
          </div>
        </div>
        <div className="setting">
          <div className="setting-text">
            <strong>Cover art size</strong>
            <span>Larger covers make larger files.</span>
          </div>
          <div className="setting-control">
            <Segmented label="Cover art size" value={files.cover_size} options={COVERS} onChange={(v) => change({ cover_size: v })} />
          </div>
        </div>
        <div className="setting">
          <div className="setting-text">
            <strong id="lyrics-label">Embed lyrics</strong>
            <span id="lyrics-help">Synced lyrics are stored in each track when Apple has them.</span>
          </div>
          <div className="setting-control">
            <Switch checked={files.lyrics} onChange={(v) => change({ lyrics: v })} labelledBy="lyrics-label" describedBy="lyrics-help" />
          </div>
        </div>
        <div className="setting">
          <div className="setting-text">
            <strong id="flac-label">Convert to FLAC</strong>
            <span id="flac-help">
              Each track is converted from Apple Lossless and checked to be identical before the original is deleted. Off
              keeps Apple Lossless (.m4a).
            </span>
          </div>
          <div className="setting-control">
            <Switch checked={files.flac} onChange={(v) => change({ flac: v })} labelledBy="flac-label" describedBy="flac-help" />
          </div>
        </div>
      </div>
      {note && <p className="help">{note}</p>}
    </section>
  );
}
