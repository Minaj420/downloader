import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ActivityPanel } from "../features/new-download/ActivityPanel";
import { CollectionProgress } from "../features/new-download/CollectionProgress";
import { QueueJobRow } from "../features/queue/QueueJobRow";
import { findJob, newestSnapshot, QUEUE_STATUS_LABELS } from "../features/queue/queueState";
import {
  findDetail,
  jobsLabel,
  useQueue,
  type ClearHistoryPhase,
  type ClearHistoryView,
  type QueueController,
  type QueueDetail,
  type QueueView,
} from "../features/queue/useQueue";
import { canRetryJob, savedToLabel, type Job } from "../api/jobs";

// Several details can be on the page at once: DOM ids are per job ID (one
// open detail per ID), so every row toggle/Activity toggle controls its own.
const detailDomId = (id: string) => `queue-detail-${id}`;
const activityDomId = (id: string) => `queue-activity-${id}`;

type DetailPlacement = "top" | "history" | "active";

/** Focus that was inside the upper panel at the moment its DOM was being removed. */
interface FocusSnapshot {
  id: string;
  slot: number;
  node: HTMLElement;
  kind: "activity" | "panel";
}

function JobRows({ jobs, view, controller, renderDetail, numbered }: {
  jobs: Job[];
  view: QueueView;
  controller: QueueController;
  /** History: number rows 1..n by their position in this rendered array. */
  numbered?: boolean;
  /** Inline panel for a row (its own card); null when the detail is not shown here. */
  renderDetail?: (job: Job) => ReactNode;
}) {
  return (
    <ul className="queue-list">
      {jobs.map((job, index) => (
        <QueueJobRow
          key={job.id}
          job={job}
          ordinal={numbered ? index + 1 : undefined}
          pendingAction={view.pending[job.id]}
          error={view.errorSurfaces[job.id] === "detail" ? undefined : view.errors[job.id]}
          detailOpen={findDetail(view, job.id) != null}
          detailId={detailDomId(job.id)}
          onCancel={() => controller.cancel(job.id)}
          onRetry={() => controller.retry(job.id, "row")}
          onToggleDetail={() => controller.openDetail(job.id)}
        >
          {renderDetail?.(job)}
        </QueueJobRow>
      ))}
    </ul>
  );
}

function JobDetail({
  detail, view, controller, onRetry, onClose, activityExpanded, onActivityExpandedChange,
  placement, onUnmountFocus,
}: {
  detail: QueueDetail;
  view: QueueView;
  controller: QueueController;
  onRetry: () => void;
  /** Top panel only; inline (History/Active card) details close via the row's Hide details. */
  onClose?: () => void;
  activityExpanded: boolean;
  onActivityExpandedChange: (expanded: boolean) => void;
  placement: DetailPlacement;
  /** Called from the layout cleanup, before this panel's DOM is removed. */
  onUnmountFocus: (snapshot: FocusSnapshot) => void;
}) {
  const sectionRef = useRef<HTMLElement>(null);
  // Pre-removal snapshot: the real document.activeElement while the old DOM is
  // still attached (layout cleanups of a deleted component run before its host
  // node is removed). Only the upper panel reports, and only when focus is inside.
  useLayoutEffect(() => {
    const node = sectionRef.current;
    if (placement !== "top" || node == null) return undefined;
    return () => {
      const active = document.activeElement;
      if (active == null || !node.contains(active)) return;
      onUnmountFocus({
        id: detail.id,
        slot: detail.slot,
        node,
        kind: active.closest(".activity-panel") ? "activity" : "panel",
      });
    };
  }, [placement, detail.id, detail.slot, onUnmountFocus]);
  // Rich, newest-wins snapshot (same one the controller uses for Retry): a
  // stale row never replaces it and `items: null` never drops loaded items.
  const job = newestSnapshot(findJob(view.lists, detail.id), detail.job);
  const pendingAction = view.pending[detail.id];
  // One live alert: the panel shows only Retry errors placed on it.
  const error = view.errorSurfaces[detail.id] === "detail" ? view.errors[detail.id] : undefined;
  return (
    <section
      className="job-progress"
      id={detailDomId(detail.id)}
      aria-label="Job details"
      tabIndex={-1}
      ref={sectionRef}
    >
      <header className="job-progress-header">
        <h2>{job.title}</h2>
        <span className={`badge badge-status badge-status-${job.status}`}>
          {QUEUE_STATUS_LABELS[job.status]}
        </span>
        {canRetryJob(job) && (
          <button
            type="button"
            className="button-secondary"
            onClick={onRetry}
            disabled={pendingAction != null}
          >
            {pendingAction === "retry" ? "Retrying…" : "Retry"}
          </button>
        )}
        {onClose && (
          <button type="button" className="button-quiet" onClick={onClose}>
            Close details
          </button>
        )}
      </header>
      {error && <p className="job-result job-error" role="alert">{error}</p>}
      {job.status === "completed" && (
        <p className="job-result">
          {savedToLabel(job)}
        </p>
      )}
      {job.status === "failed" && job.error && (
        <p className="job-result job-error">{job.error.message}</p>
      )}
      {job.status === "cancelled" && <p className="job-result">Download cancelled.</p>}
      {job.job_type === "collection" && (
        <CollectionProgress job={job} loadStatus={detail.itemsStatus} />
      )}
      <ActivityPanel
        key={detail.slot}
        events={detail.events}
        loadStatus={detail.activityStatus}
        onRefresh={() => controller.refreshActivity(detail.id)}
        expanded={activityExpanded}
        onExpandedChange={onActivityExpandedChange}
        listId={activityDomId(detail.id)}
      />
    </section>
  );
}

/**
 * Clear History: one preview (server `job_count` only) and one inline
 * explicit confirm. Clear phases change only through the user's own actions
 * and their responses, so focus moves only when it is inside this group (or
 * lost to the body): to "Keep history" when an attempt starts, back to the
 * trigger when it ends.
 */
function ClearHistory({ clear, controller }: { clear: ClearHistoryView; controller: QueueController }) {
  const groupRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  const previous = useRef<ClearHistoryPhase>(clear.phase);
  const { phase, jobCount, message } = clear;
  const locked = phase !== "idle";

  useEffect(() => {
    const before = previous.current;
    previous.current = phase;
    if (before === phase) return;
    const active = document.activeElement;
    const ours = active == null || active === document.body || groupRef.current?.contains(active) === true;
    if (!ours) return;
    if (before === "idle") keepRef.current?.focus();
    else if (phase === "idle") triggerRef.current?.focus();
  }, [phase]);

  // The count shown is the one bound to the current preview token.
  const count = phase === "ready" || phase === "confirming" ? jobCount : null;
  // One persistent live region: waiting text, then the server count, then a
  // non-error result, updated in place (never inserted per phase).
  const statusText = phase === "previewing"
    ? "Counting history jobs…"
    : count != null
      ? `Clear History will delete ${jobsLabel(count)}. This cannot be undone.`
      : message?.kind === "status" ? message.text : "";
  const error = message?.kind === "error" ? message : null;
  return (
    <div ref={groupRef} role="group" aria-label="Clear History">
      <label className="format-option">
        <input
          type="checkbox"
          checked={clear.includeCancelled}
          disabled={locked}
          onChange={(event) => controller.setClearIncludeCancelled(event.target.checked)}
        />
        Include cancelled jobs
      </label>
      {/* First action row: fixed texts only, so "Keep history" (one DOM
          button from pending to result) never moves when the response
          arrives; variable content and Delete come below it. */}
      <div className="form-actions">
        <button
          ref={triggerRef}
          type="button"
          className="button-secondary"
          onClick={() => controller.startClearHistory()}
          disabled={locked}
        >
          Clear History
        </button>
        {locked && (
          <button
            ref={keepRef}
            type="button"
            className="button-secondary"
            onClick={() => controller.dismissClearHistory()}
            disabled={phase === "confirming"}
          >
            Keep history
          </button>
        )}
      </div>
      <p className="job-result" role="status" id="queue-clear-summary">{statusText}</p>
      {count != null && (
        <div className="form-actions">
          <button
            type="button"
            className="button-danger"
            aria-describedby="queue-clear-summary"
            onClick={() => controller.confirmClearHistory()}
            disabled={phase === "confirming"}
          >
            {phase === "confirming" ? "Deleting…" : `Delete ${jobsLabel(count)}`}
          </button>
        </div>
      )}
      {error && <p className="job-result job-error" role="alert">{error.text}</p>}
      {error?.refresh === true && (
        <div className="form-actions">
          <button
            type="button"
            className="button-secondary"
            onClick={() => controller.requestReconcile("reset")}
          >
            Refresh queue
          </button>
        </div>
      )}
    </div>
  );
}

// Focus is only moved after the user's own Retry inside an inline panel,
// never on background updates.
type FocusRequest = { kind: "panel"; id: string };

export function QueuePage() {
  const { view, controller } = useQueue();
  const { lists } = view;
  const loading = view.listStatus === "loading";
  const focusRequest = useRef<FocusRequest | null>(null);
  // Activity expanded is UI state of one opening (detail slot): it survives
  // the panel moving between inline/top, and is collapsed again on any new
  // opening (toggle, panel close, 404, same ID reopen). Each detail is
  // independent of the others.
  const [expandedSlots, setExpandedSlots] = useState<ReadonlySet<number>>(() => new Set());

  // The controller keeps the top invariant (never a History-row detail).
  const top = view.topId == null ? undefined : findDetail(view, view.topId);

  useEffect(() => {
    const request = focusRequest.current;
    if (!request) return;
    const inline = lists.history.some((job) => job.id === request.id);
    if (findDetail(view, request.id) == null) {
      focusRequest.current = null;
    } else if (!inline) {
      focusRequest.current = null;
      // Retry relocated the panel to the top or to its Active card: its
      // History copy (and focus) is gone; only take focus when nothing else
      // holds it, so a control the user moved to meanwhile is kept.
      const active = document.activeElement;
      const shown = view.topId === request.id || lists.active.some((job) => job.id === request.id);
      if (shown && (active == null || active === document.body)) {
        document.getElementById(detailDomId(request.id))?.focus();
      }
    } else if (view.pending[request.id] == null) {
      focusRequest.current = null;
    }
  });

  // Upper panel -> its listed Active card: the old DOM is removed, so focus
  // that was genuinely inside it (snapshotted from document.activeElement
  // right before the removal, see JobDetail) is carried over to the same
  // opening's new panel. Nothing else qualifies: no snapshot (focus was
  // elsewhere, or already lost, e.g. the Activity Retry removed itself earlier),
  // another opening, another destination, or something else holding focus now.
  const unmountFocus = useRef<FocusSnapshot | null>(null);
  const rememberUnmountFocus = useCallback((snapshot: FocusSnapshot) => {
    unmountFocus.current = snapshot;
  }, []);

  useEffect(() => {
    const snapshot = unmountFocus.current;
    if (!snapshot) return;
    unmountFocus.current = null;
    if (snapshot.node.isConnected) return;
    const detail = findDetail(view, snapshot.id);
    if (detail == null || detail.slot !== snapshot.slot) return;
    if (view.topId === snapshot.id || !lists.active.some((job) => job.id === snapshot.id)) return;
    const active = document.activeElement;
    if (active != null && active !== document.body) return;
    const next = document.getElementById(detailDomId(snapshot.id));
    if (next == null) return;
    const target = snapshot.kind === "activity"
      ? next.querySelector<HTMLElement>(".activity-toggle") ?? next
      : next;
    target.focus();
  });

  // Event handler only (panel Retry click); never called during render.
  const retryFromPanel = useCallback((id: string, inline: boolean) => {
    if (inline) focusRequest.current = { kind: "panel", id };
    controller.retry(id, "detail");
  }, [controller]);

  function setActivityExpanded(slot: number, expanded: boolean) {
    const open = new Set(view.details.map((detail) => detail.slot));
    setExpandedSlots((previous) => {
      const next = new Set([...previous].filter((entry) => open.has(entry) && entry !== slot));
      if (expanded) next.add(slot);
      return next;
    });
  }

  // Inline in the row's own card unless that detail is the upper panel
  // (one surface per ID: no duplicate).
  function inlineDetail(job: Job, placement: "history" | "active") {
    const detail = findDetail(view, job.id);
    return detail && view.topId !== job.id ? renderDetail(detail, placement) : null;
  }

  function renderDetail(detail: QueueDetail, placement: DetailPlacement) {
    const inline = placement !== "top";
    return (
      <JobDetail
        key={detail.slot}
        detail={detail}
        view={view}
        controller={controller}
        activityExpanded={expandedSlots.has(detail.slot)}
        onActivityExpandedChange={(expanded) => setActivityExpanded(detail.slot, expanded)}
        placement={placement}
        onUnmountFocus={rememberUnmountFocus}
        onRetry={() => retryFromPanel(detail.id, placement === "history")}
        onClose={inline ? undefined : () => controller.closeDetail(detail.id)}
      />
    );
  }

  return (
    <section className="queue-page">
      <h1>Queue</h1>
      {view.listError && (
        <div className="error-banner" role="alert">
          <p>{view.listError}</p>
          <button
            type="button"
            className="button-secondary"
            onClick={() => controller.requestReconcile("reset")}
          >
            Try again
          </button>
        </div>
      )}
      {loading && !view.listError && <p role="status">Loading queue…</p>}

      {top && renderDetail(top, "top")}

      <section className="queue-section" aria-label="Active and queued">
        <h2>Active and queued</h2>
        {lists.active.length > 0
          ? (
            <JobRows
              jobs={lists.active}
              view={view}
              controller={controller}
              renderDetail={(job) => inlineDetail(job, "active")}
            />
          )
          : !loading && <p className="queue-empty">No active or queued downloads.</p>}
      </section>

      <section className="queue-section" aria-label="History">
        <h2>History</h2>
        <ClearHistory clear={view.clear} controller={controller} />
        {lists.history.length > 0
          ? (
            <JobRows
              jobs={lists.history}
              numbered
              view={view}
              controller={controller}
              renderDetail={(job) => inlineDetail(job, "history")}
            />
          )
          : !loading && <p className="queue-empty">No finished downloads yet.</p>}
        {view.loadMoreStatus === "error" && (
          <p className="job-result job-error" role="alert">Could not load more history.</p>
        )}
        {lists.nextCursor != null && (
          <button
            type="button"
            className="button-secondary queue-load-more"
            onClick={() => controller.loadMore()}
            disabled={view.loadMoreStatus === "loading"}
          >
            {view.loadMoreStatus === "loading" ? "Loading…" : "Load more"}
          </button>
        )}
      </section>
    </section>
  );
}
