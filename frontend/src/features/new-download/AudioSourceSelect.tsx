import type { NormalizedFormat } from "../../api/analysis";
import { BEST_AUDIO_VARIANT_ID } from "../../api/analysis";
import { fileSizeLabel } from "./videoQuality";

/**
 * Compact single-audio source selector (PRODUCT_SPEC §8). Collapsed by
 * default; the summary names the selected codec and, when known, its
 * approximate bitrate. Expanded, the real source choices are grouped by
 * codec. The backend's reserved `audio-best` clone is the automatic choice
 * and never appears in the manual list; the output format stays separate.
 */
interface AudioSourceSelectProps {
  /** Snapshot audio formats in backend order (the clone, if any, last). */
  audioFormats: readonly NormalizedFormat[];
  selectedVariantId: string | null;
  expanded: boolean;
  disabled: boolean;
  onToggleExpanded: () => void;
  onSelectVariant: (variantId: string) => void;
}

// A Map holds only its own keys: source codec text such as "constructor"
// never resolves to an inherited object property.
const CODEC_NAMES = new Map<string, string>([
  ["opus", "Opus"],
  ["aac", "AAC"],
  ["mp3", "MP3"],
  ["vorbis", "Vorbis"],
  ["flac", "FLAC"],
  ["ac3", "AC-3"],
  ["eac3", "E-AC-3"],
  ["dts", "DTS"],
]);

function codecName(codec: string | null): string {
  if (codec == null || codec === "") return "Unknown codec";
  return CODEC_NAMES.get(codec) ?? codec.toUpperCase();
}

function bitrateLabel(format: NormalizedFormat): string | null {
  return format.bitrate_kbps != null ? `~${Math.round(format.bitrate_kbps)} kbps` : null;
}

function sourceSummary(format: NormalizedFormat): string {
  const bitrate = bitrateLabel(format);
  return bitrate != null ? `${codecName(format.audio_codec)} · ${bitrate}` : codecName(format.audio_codec);
}

export function AudioSourceSelect({
  audioFormats,
  selectedVariantId,
  expanded,
  disabled,
  onToggleExpanded,
  onSelectVariant,
}: AudioSourceSelectProps) {
  const automatic = audioFormats.find((format) => format.variant_id === BEST_AUDIO_VARIANT_ID) ?? null;
  const manual = audioFormats.filter((format) => format.variant_id !== BEST_AUDIO_VARIANT_ID);
  const selected = audioFormats.find((format) => format.variant_id === selectedVariantId) ?? null;
  const isAutomatic = automatic != null && selected?.variant_id === BEST_AUDIO_VARIANT_ID;

  // Codec groups in first-appearance order of the backend's manual list.
  const groups: { codec: string; formats: NormalizedFormat[] }[] = [];
  for (const format of manual) {
    const codec = codecName(format.audio_codec);
    const group = groups.find((entry) => entry.codec === codec);
    if (group != null) group.formats.push(format);
    else groups.push({ codec, formats: [format] });
  }

  // Only the backend clone is automatic. Every concrete source is manual,
  // including a legacy snapshot's first-listed fallback (PRODUCT_SPEC §8).
  const mode = selected == null ? null : isAutomatic ? "Automatic" : "Manual";

  return (
    <section
      className="format-group audio-source"
      role="group"
      aria-labelledby="audio-source-heading"
    >
      <h3 id="audio-source-heading">Audio source</h3>
      <div className="audio-source-summary">
        <p className="audio-source-current" id="audio-source-summary" aria-live="polite">
          {`${mode != null ? `${mode}: ` : ""}${
            selected != null ? sourceSummary(selected) : "No source selected"
          }`}
        </p>
        <button
          type="button"
          className="button-quiet audio-source-toggle"
          aria-expanded={expanded}
          aria-controls="audio-source-options"
          aria-describedby="audio-source-summary"
          disabled={disabled}
          onClick={onToggleExpanded}
        >
          {expanded ? "Hide sources" : "Change source"}
        </button>
      </div>
      <div id="audio-source-options" className="audio-source-options" hidden={!expanded}>
        {automatic != null && (
          <label className="format-option audio-source-auto">
            <input
              type="radio"
              name="audio-source"
              value={BEST_AUDIO_VARIANT_ID}
              checked={isAutomatic}
              disabled={disabled}
              onChange={() => onSelectVariant(BEST_AUDIO_VARIANT_ID)}
            />
            <span className="format-label">Automatic (Best Available)</span>
          </label>
        )}
        {groups.map((group) => (
          <fieldset key={group.codec} className="audio-source-codec">
            <legend>{group.codec}</legend>
            <ul>
              {group.formats.map((format) => {
                const size = fileSizeLabel(format);
                const name = [bitrateLabel(format) ?? "Unknown bitrate", size]
                  .filter((part): part is string => part != null)
                  .join(" · ");
                const containerId = `audio-source-${format.variant_id}-container`;
                return (
                  <li key={format.variant_id} className="format-item">
                    <label className="format-option">
                      <input
                        type="radio"
                        name="audio-source"
                        value={format.variant_id}
                        checked={selectedVariantId === format.variant_id}
                        disabled={disabled}
                        aria-describedby={format.ext ? containerId : undefined}
                        onChange={() => onSelectVariant(format.variant_id)}
                      />
                      <span className="format-label">{name}</span>
                    </label>
                    {format.ext && (
                      <span className="audio-source-container" id={containerId}>
                        {format.ext.toUpperCase()}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </fieldset>
        ))}
      </div>
    </section>
  );
}
