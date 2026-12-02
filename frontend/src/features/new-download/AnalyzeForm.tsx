interface AnalyzeFormProps {
  url: string;
  isPending: boolean;
  onUrlChange: (url: string) => void;
  onSubmit: () => void;
}

export function AnalyzeForm({ url, isPending, onUrlChange, onSubmit }: AnalyzeFormProps) {
  return (
    <form
      className="analyze-form"
      aria-labelledby="add-media-heading"
      onSubmit={(event) => {
        event.preventDefault();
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
          <input
            id="url"
            type="url"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            placeholder="https://…"
            value={url}
            onChange={(event) => onUrlChange(event.target.value)}
            // A click on a non-empty field selects the whole text so a pasted
            // link replaces it. Selection only: it never starts an analysis.
            onClick={(event) => {
              if (event.currentTarget.value.length > 0) {
                event.currentTarget.select();
              }
            }}
          />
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
