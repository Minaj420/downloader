import { useEffect, useRef, useState } from "react";

interface AnalyzeFormProps {
  url: string;
  isPending: boolean;
  onUrlChange: (url: string) => void;
  onSubmit: () => void;
}

const PASTE_HINT_ID = "url-paste-hint";
const CLIPBOARD_UNAVAILABLE_HINT =
  "Clipboard access is unavailable. Paste with Ctrl+V (Cmd+V on Mac) or your browser's paste menu.";
const CLIPBOARD_EMPTY_HINT = "The clipboard has no text. Your URL was left as it is.";

export function AnalyzeForm({ url, isPending, onUrlChange, onSubmit }: AnalyzeFormProps) {
  // The Paste button is hidden until the URL input is clicked or tapped (never
  // by focus alone) and stays while focus is anywhere inside the field group.
  const [pasteVisible, setPasteVisible] = useState(false);
  const [pasteHint, setPasteHint] = useState<string | null>(null);
  // Bumped by typing, pasting, submitting and unmount: an older clipboard read
  // that resolves afterwards is discarded instead of overwriting newer input.
  const inputGeneration = useRef(0);

  useEffect(
    () => () => {
      inputGeneration.current += 1;
    },
    [],
  );

  const readClipboard = async () => {
    const generation = ++inputGeneration.current;
    const clipboard = typeof navigator === "undefined" ? undefined : navigator.clipboard;
    if (!clipboard || typeof clipboard.readText !== "function") {
      setPasteHint(CLIPBOARD_UNAVAILABLE_HINT);
      return;
    }
    let text: string;
    try {
      text = await clipboard.readText();
    } catch {
      if (generation === inputGeneration.current) setPasteHint(CLIPBOARD_UNAVAILABLE_HINT);
      return;
    }
    if (generation !== inputGeneration.current) return;
    const pasted = text.trim();
    if (pasted.length === 0) {
      setPasteHint(CLIPBOARD_EMPTY_HINT);
      return;
    }
    setPasteHint(null);
    onUrlChange(pasted);
  };

  return (
    <form
      className="analyze-form"
      aria-labelledby="add-media-heading"
      onSubmit={(event) => {
        event.preventDefault();
        inputGeneration.current += 1;
        setPasteHint(null);
        onSubmit();
      }}
    >
      <header className="analyze-form-header">
        <span className="analyze-form-step" aria-hidden="true">
          01
        </span>
        <div className="analyze-form-heading">
          <h2 id="add-media-heading">Add Media</h2>
          <p className="analyze-form-subtitle">
            Paste a URL and analyze it to see the formats the source actually
            offers.
          </p>
        </div>
      </header>
      <div className="analyze-form-controls">
        <div className="field">
          <label htmlFor="url">URL</label>
          <div
            className="url-input-group"
            onBlur={(event) => {
              // Leaving the group (not moving between input and button) hides
              // only the button. The guidance stays: removing it on blur would
              // shift the layout under a pointer that is pressing Analyze and
              // could lose that click. It clears on a real URL change, submit
              // or a successful paste.
              if (!event.currentTarget.contains(event.relatedTarget)) {
                setPasteVisible(false);
              }
            }}
          >
            <input
              id="url"
              type="url"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              placeholder="https://…"
              value={url}
              aria-describedby={pasteHint ? PASTE_HINT_ID : undefined}
              className={pasteVisible ? "has-paste-button" : undefined}
              onChange={(event) => {
                inputGeneration.current += 1;
                setPasteHint(null);
                onUrlChange(event.target.value);
              }}
              // A click on a non-empty field selects the whole text so a pasted
              // link replaces it. Selection only: it never starts an analysis.
              onClick={(event) => {
                setPasteVisible(true);
                if (event.currentTarget.value.length > 0) {
                  event.currentTarget.select();
                }
              }}
            />
            {pasteVisible ? (
              <button
                type="button"
                className="button-secondary paste-button"
                disabled={isPending}
                // Keep focus in the input so the group does not lose focus
                // before the click lands (also in browsers that do not focus
                // buttons on click).
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => void readClipboard()}
              >
                Paste
              </button>
            ) : null}
          </div>
          {pasteHint ? (
            <p id={PASTE_HINT_ID} className="field-hint" role="status">
              {pasteHint}
            </p>
          ) : null}
        </div>
        <div className="form-actions">
          <button type="submit" className="button-primary" disabled={isPending || url.trim().length === 0}>
            {isPending ? "Analyzing…" : "Analyze"}
          </button>
        </div>
      </div>
    </form>
  );
}
