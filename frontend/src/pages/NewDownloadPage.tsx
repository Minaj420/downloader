import { useCallback, useEffect, useRef, useState } from "react";
import { ApiRequestError } from "../api/client";
import { BEST_AUDIO_VARIANT_ID, useAnalyzeUrl, type NormalizedAnalysis } from "../api/analysis";
import { getJobActivity, type ActivityEvent } from "../api/activity";
import {
  cancelJob as cancelJobRequest,
  canRetryJob,
  getJob,
  isActiveJob,
  retryJob,
  useCreateJob,
  outputProfilesFor,
  DEFAULT_JOB_DESTINATION,
  destinationAcceptsKind,
  type CollectionMode,
  type Job,
  type JobDestination,
  type OutputMediaKind,
  type OutputProfile,
} from "../api/jobs";
import { destinationSelectable, useAppSettings } from "../api/settings";
import type { DestinationOptionState } from "../features/new-download/AnalysisResult";
import { subscribeToJobUpdates } from "../api/events";
import { AnalysisResult } from "../features/new-download/AnalysisResult";
import { AnalyzeForm } from "../features/new-download/AnalyzeForm";
import {
  mergeActivityEvents,
  type ActivityLoadStatus,
} from "../features/new-download/activity";
import { JobProgress } from "../features/new-download/JobProgress";
import type { ItemsLoadStatus } from "../features/new-download/CollectionProgress";
import {
  BEST_VIDEO_QUALITY_KEY,
  buildVideoQualityOptions,
} from "../features/new-download/videoQuality";
import {
  COLLECTION_VIDEO_CEILINGS,
  EMPTY_LAST_SELECTION,
  readLastSelection,
  writeLastSelection,
  type CollectionVideoCeiling,
  type LastSelection,
} from "../features/new-download/lastSelection";

const POLL_INTERVAL_MS = 2000;

// Collection video ceilings are sent as the backend's historical `max_height`
// field; Best Available omits it (PRODUCT_SPEC §9).

/** Collection selection is scoped to one analysis snapshot (PRODUCT_SPEC §10). */
interface CollectionSelectionState {
  analysisId: string;
  /** Snapshot-scoped backend item ids in the snapshot's source order. */
  selectedItemIds: string[];
  /**
   * Explicit user choice, except for a selectable YouTube Music collection,
   * which starts on Audio (PRODUCT_SPEC §6); other collections have no default.
   */
  mode: CollectionMode | null;
  /** True while `mode` is the YouTube Music default, not yet chosen by the user. */
  modeIsDefault: boolean;
}

/**
 * A new analysis snapshot starts from a clean selection: analyzed, selectable
 * items are selected by default within the backend cap (PRODUCT_SPEC §10).
 * The mode is an explicit choice, except that a selectable YouTube Music
 * collection starts on Audio even when its children are videos (PRODUCT_SPEC
 * §6; the backend-detected platform is the only signal). Old item ids and the
 * old mode are never reused across snapshots.
 */
function defaultCollectionSelection(
  result: NormalizedAnalysis,
): CollectionSelectionState | null {
  if (result.content_type !== "collection" || result.collection == null) {
    return null;
  }
  const collection = result.collection;
  const cap = Math.max(0, collection.selected_item_limit);
  const audioDefault =
    result.detected_platform === "youtube_music" &&
    collection.selection_scope === "analysis_window";
  return {
    analysisId: result.analysis_id,
    selectedItemIds: collection.items
      .filter((item) => item.selectable)
      .slice(0, cap)
      .map((item) => item.item_id),
    mode: audioDefault ? "audio" : null,
    modeIsDefault: audioDefault,
  };
}

// Preserve backend sub-millisecond precision (Date.parse alone discards it).
function snapshotTime(job: Job): string {
  const fraction = job.updated_at.match(/\.(\d+)/)?.[1] ?? "";
  return new Date(job.updated_at).toISOString().slice(0, 19) + fraction.padEnd(9, "0");
}

export function NewDownloadPage() {
  const [url, setUrl] = useState("");
  // `quality` is the video quality row key (separate radio identity, since two
  // rows may share one variant); null for an audio variant.
  const [variantSelection, setVariantSelection] = useState<{
    analysisId: string;
    variantId: string;
    quality: string | null;
  } | null>(null);
  const [collectionSelection, setCollectionSelection] =
    useState<CollectionSelectionState | null>(null);
  // Explicit single-item Audio / Video choice for one analysis snapshot. It is
  // never persisted and is cleared on every new analysis (same id included),
  // so the mode returns to its default.
  const [singleModeSelection, setSingleModeSelection] = useState<{
    analysisId: string;
    mode: OutputMediaKind;
  } | null>(null);
  // Single Audio source disclosure, open only for the snapshot it was opened
  // in. Collapsed again on every new analysis (same id included) and on an
  // Audio / Video switch; never persisted.
  const [audioSourceOpenFor, setAudioSourceOpenFor] = useState<string | null>(null);
  // Explicit non-default output choice for one analysis snapshot. It is
  // cleared (not just ignored) whenever the media kind changes or a new
  // analysis succeeds, so an old choice can never come back.
  const [outputSelection, setOutputSelection] = useState<{
    analysisId: string;
    profile: OutputProfile;
  } | null>(null);
  // Explicit collection video ceiling for one analysis snapshot; null means
  // Best Available. Cleared on a switch to audio and on every new analysis.
  const [videoCeilingSelection, setVideoCeilingSelection] = useState<{
    analysisId: string;
    ceiling: CollectionVideoCeiling;
  } | null>(null);
  // Explicit non-default destination for one analysis snapshot. Cleared on a
  // media kind/mode change and on every new analysis, so an invalid choice
  // returns to App Library and never comes back (PRODUCT_SPEC §11).
  const [destinationSelection, setDestinationSelection] = useState<{
    analysisId: string;
    destination: JobDestination;
    // Opt-in extra App Library copy; lives and dies with this selection.
    libraryCopy: boolean;
    // Opt-in Plex Music album folder (audio collections); same lifecycle.
    groupAlbumFolder: boolean;
  } | null>(null);
  // Remembered choices read once per analysis result object (so a repeated
  // analysis id still re-reads). Explicit resets below clear parts of it, so
  // a cleared value can never come back within the same analysis.
  const [remembered, setRemembered] = useState<{
    source: NormalizedAnalysis | null;
    value: LastSelection;
  }>({ source: null, value: EMPTY_LAST_SELECTION });
  const [job, setJob] = useState<Job | null>(null);
  const [itemsLoadStatus, setItemsLoadStatus] = useState<ItemsLoadStatus>("loading");
  const detailRequest = useRef<{ generation: number; key: string } | null>(null);
  const detailWanted = useRef<string | null>(null);
  const [activityEvents, setActivityEvents] = useState<ActivityEvent[]>([]);
  const [activityLoadStatus, setActivityLoadStatus] =
    useState<ActivityLoadStatus>("idle");
  const activityJobIdRef = useRef<string | null>(null);
  const activityRequestGeneration = useRef(0);
  const [isCancelling, setIsCancelling] = useState(false);
  const [isRetrying, setIsRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const trackedJob = useRef<Job | null>(null);
  const trackingGeneration = useRef(0);
  const retryPending = useRef(false);
  const cancelPending = useRef(false);
  // Closes the synchronous re-entry window before React Query's pending
  // render lands (notifyManager schedules state updates asynchronously):
  // two clicks in one tick would otherwise both pass `createJob.isPending`.
  const createPending = useRef(false);
  const retryFloor = useRef<string | null>(null);
  const retryErrorFloor = useRef<string | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      trackingGeneration.current += 1;
      activityRequestGeneration.current += 1;
    };
  }, []);

  const acceptSnapshot = useCallback((updated: Job, rich = false) => {
    const current = trackedJob.current;
    if (!mounted.current || current?.id !== updated.id) return false;
    const time = snapshotTime(updated);
    if (retryFloor.current != null && time <= retryFloor.current) return false;
    if (rich && updated.job_type === "collection" && updated.items != null &&
      time === snapshotTime(current) && updated.status === current.status) {
      // REST may enrich the exact SSE parent, never replace equal-time parent facts.
      const enriched = { ...current, items: updated.items };
      trackedJob.current = enriched;
      setJob(enriched);
      setItemsLoadStatus("loaded");
      return true;
    }
    // Equal timestamps cannot order snapshots: conservatively keep current.
    if (time <= snapshotTime(current)) return false;
    const next = updated.job_type === "collection" && updated.items == null
      ? { ...updated, items: current.items } : updated;
    trackedJob.current = next;
    setJob(next);
    if (updated.job_type === "collection") {
      setItemsLoadStatus(updated.items != null ? "loaded" : "loading");
    }
    // A newer same-ID attempt disproves the mutation alarm, not job.error.
    if (retryErrorFloor.current != null && time > retryErrorFloor.current) {
      retryErrorFloor.current = null;
      setRetryError(null);
    }
    return true;
  }, []);

  // One read per generation in flight; SSE bursts coalesce to the latest key.
  // A failed read does not repeat itself; later SSE/poll/reconnect may recover.
  const refreshCollection = useCallback(async function refresh() {
    const current = trackedJob.current;
    if (!mounted.current || current?.job_type !== "collection") return;
    const generation = trackingGeneration.current;
    const key = `${current.id}:${snapshotTime(current)}`;
    detailWanted.current = key;
    if (detailRequest.current?.generation === generation) return;
    const request = { generation, key };
    detailRequest.current = request;
    try {
      const fresh = await getJob(current.id);
      if (mounted.current && generation === trackingGeneration.current) {
        acceptSnapshot(fresh, true);
      }
    } catch {
      if (mounted.current && generation === trackingGeneration.current &&
        trackedJob.current?.id === current.id) setItemsLoadStatus("error");
    } finally {
      if (detailRequest.current === request) {
        detailRequest.current = null;
        if (mounted.current && generation === trackingGeneration.current &&
          detailWanted.current !== key) void refresh();
      }
    }
  }, [acceptSnapshot]);
  const analyze = useAnalyzeUrl();
  const createJob = useCreateJob();
  // Same shared read-only settings query as the app-wide startup warning:
  // no extra polling or probe; a failed read keeps Plex unavailable.
  const appSettings = useAppSettings();

  // Each new analysis result object starts from the stored preference (or none).
  const analysisSource = analyze.data ?? null;
  const rememberedValue =
    remembered.source === analysisSource ? remembered.value : EMPTY_LAST_SELECTION;
  if (remembered.source !== analysisSource) {
    setRemembered({
      source: analysisSource,
      value: analysisSource == null ? EMPTY_LAST_SELECTION : readLastSelection(),
    });
  }
  const clearRemembered = (patch: Partial<LastSelection>) =>
    setRemembered((current) => ({ ...current, value: { ...current.value, ...patch } }));

  const videoQualityOptions =
    analyze.data == null || analyze.data.content_type === "collection"
      ? []
      : buildVideoQualityOptions(analyze.data.formats);
  const firstAudioFormat =
    analyze.data?.formats.find((format) => format.kind === "audio_only") ?? null;
  // Default audio source: the backend's real `audio-best` clone (modern
  // snapshots); an older snapshot without it falls back to its first listed
  // audio source (PRODUCT_SPEC §8).
  const defaultAudioFormat =
    analyze.data?.formats.find(
      (format) => format.kind === "audio_only" && format.variant_id === BEST_AUDIO_VARIANT_ID,
    ) ?? firstAudioFormat;
  const audioSourceExpanded =
    analyze.data != null && audioSourceOpenFor === analyze.data.analysis_id;
  const firstFormat = analyze.data?.formats[0] ?? null;
  // Single-item Audio / Video mode (PRODUCT_SPEC §6). Default: Audio for a
  // YouTube Music source (even without an audio-only stream: the empty state
  // is shown, never a silent switch); otherwise the kind of the first format
  // (video when it is video and video rows exist, else audio).
  const singleDefaultMode: OutputMediaKind | null =
    analyze.data == null || analyze.data.content_type === "collection"
      ? null
      : analyze.data.detected_platform === "youtube_music"
        ? "audio"
        : firstFormat != null && firstFormat.kind !== "audio_only" &&
            videoQualityOptions.length > 0
          ? "video"
          : "audio";
  const singleMode: OutputMediaKind | null =
    singleDefaultMode == null
      ? null
      : singleModeSelection != null &&
          singleModeSelection.analysisId === analyze.data?.analysis_id
        ? singleModeSelection.mode
        : singleDefaultMode;
  // A live variant choice only counts for the kind it was made in.
  const variantKindOf = (variantId: string): OutputMediaKind | null => {
    const format = analyze.data?.formats.find((entry) => entry.variant_id === variantId);
    return format == null ? null : format.kind === "audio_only" ? "audio" : "video";
  };
  const hasLiveVariantSelection =
    analyze.data != null &&
    variantSelection?.analysisId === analyze.data.analysis_id &&
    variantKindOf(variantSelection.variantId) === singleMode;
  // A remembered quality key only matches a row presented for this analysis
  // and maps to that row's current variant id; otherwise Best Available. It
  // applies only in Video mode with no explicit live choice.
  const rememberedQualityOption =
    !hasLiveVariantSelection && singleMode === "video" && rememberedValue.videoQuality != null
      ? (videoQualityOptions.find((entry) => entry.key === rememberedValue.videoQuality) ?? null)
      : null;
  // Only the selected kind supplies the variant; a kind without a source
  // leaves no variant (and so no job) instead of borrowing the other kind.
  const selectedVariantId =
    analyze.data == null || singleMode == null
      ? null
      : hasLiveVariantSelection && variantSelection != null
        ? variantSelection.variantId
        : singleMode === "video"
          ? (rememberedQualityOption?.variantId ?? videoQualityOptions[0]?.variantId ?? null)
          : (defaultAudioFormat?.variant_id ?? null);
  const selectedQualityKey =
    singleMode !== "video" || selectedVariantId == null
      ? null
      : hasLiveVariantSelection && variantSelection != null
        ? variantSelection.quality
        : rememberedQualityOption != null
          ? rememberedQualityOption.key
          : BEST_VIDEO_QUALITY_KEY;

  // Only the selection bound to the displayed analysis snapshot is live.
  const activeCollectionSelection =
    analyze.data != null &&
    collectionSelection?.analysisId === analyze.data.analysis_id
      ? collectionSelection
      : null;
  const collectionSnapshotMatches = activeCollectionSelection != null;

  // Output kind follows the backend rule: audio_only -> audio, video_only /
  // muxed -> video; collections follow the explicit mode. Legacy previews,
  // an unchosen mode or a missing single variant offer no output choice.
  const singleVariantKind = (variantId: string | null): OutputMediaKind | null =>
    variantId == null ? null : variantKindOf(variantId);
  const outputKind: OutputMediaKind | null =
    analyze.data == null
      ? null
      : analyze.data.content_type === "collection"
        ? analyze.data.collection?.selection_scope === "analysis_window"
          ? (activeCollectionSelection?.mode ?? null)
          : null
        : singleVariantKind(selectedVariantId);
  // An explicit live choice wins (even Original); only without one, the
  // remembered profile applies, limited to the profiles of the current kind.
  const liveOutputSelection =
    outputSelection?.analysisId === analyze.data?.analysis_id ? outputSelection : null;
  const candidateProfile =
    liveOutputSelection != null ? liveOutputSelection.profile : rememberedValue.outputProfile;
  const outputProfile: OutputProfile =
    outputKind != null &&
    candidateProfile != null &&
    outputProfilesFor(outputKind).includes(candidateProfile)
      ? candidateProfile
      : "original";
  // Only a collection in video mode offers (and posts) a quality ceiling.
  const offersVideoCeiling =
    analyze.data?.content_type === "collection" && outputKind === "video";
  const videoCeiling: CollectionVideoCeiling | null = !offersVideoCeiling
    ? null
    : videoCeilingSelection?.analysisId === analyze.data?.analysis_id
      ? (videoCeilingSelection?.ceiling ?? null)
      : rememberedValue.collectionCeiling;

  // A Plex destination is offered only when the backend reports it selectable
  // and it accepts the current media kind; App Library is always offered.
  const destinationOptions: Record<"plex_music" | "plex_video", DestinationOptionState> = {
    plex_music: {
      serverSelectable: destinationSelectable(appSettings.data, "plex_music"),
      available:
        destinationSelectable(appSettings.data, "plex_music") &&
        destinationAcceptsKind("plex_music", outputKind),
    },
    plex_video: {
      serverSelectable: destinationSelectable(appSettings.data, "plex_video"),
      available:
        destinationSelectable(appSettings.data, "plex_video") &&
        destinationAcceptsKind("plex_video", outputKind),
    },
  };
  const destinationAvailable = (target: JobDestination) =>
    target === "app_library" || destinationOptions[target].available;
  const liveDestination =
    destinationSelection?.analysisId === analyze.data?.analysis_id
      ? destinationSelection?.destination ?? null
      : null;
  const destination: JobDestination =
    liveDestination != null && destinationAvailable(liveDestination)
      ? liveDestination
      : DEFAULT_JOB_DESTINATION;
  // Effective opt-in: only for the effective Plex destination, never fallback.
  const libraryCopy =
    destination !== DEFAULT_JOB_DESTINATION &&
    liveDestination === destination &&
    destinationSelection?.libraryCopy === true;
  // `Save selected tracks to one album folder` is offered only for an
  // effective Plex Music destination with an audio collection (PRODUCT_SPEC
  // §11); otherwise it is hidden and never sent.
  const offersGroupAlbumFolder =
    destination === "plex_music" &&
    analyze.data?.content_type === "collection" &&
    outputKind === "audio";
  const groupAlbumFolder =
    offersGroupAlbumFolder &&
    liveDestination === destination &&
    destinationSelection?.groupAlbumFolder === true;

  const handleSelectDestination = (target: JobDestination) => {
    const result = analyze.data;
    if (result == null || analyze.isPending || createJob.isPending || createPending.current ||
      !destinationAvailable(target)) return;
    // Choosing any destination (even the same Plex one) starts without opt-ins.
    setDestinationSelection(
      target === DEFAULT_JOB_DESTINATION
        ? null
        : {
            analysisId: result.analysis_id,
            destination: target,
            libraryCopy: false,
            groupAlbumFolder: false,
          },
    );
  };

  const handleToggleLibraryCopy = (checked: boolean) => {
    const result = analyze.data;
    if (result == null || analyze.isPending || createJob.isPending || createPending.current ||
      destination === DEFAULT_JOB_DESTINATION) return;
    setDestinationSelection({
      analysisId: result.analysis_id,
      destination,
      libraryCopy: checked,
      groupAlbumFolder,
    });
  };

  const handleToggleGroupAlbumFolder = (checked: boolean) => {
    const result = analyze.data;
    if (result == null || analyze.isPending || createJob.isPending || createPending.current ||
      !offersGroupAlbumFolder) return;
    setDestinationSelection({
      analysisId: result.analysis_id,
      destination,
      libraryCopy,
      groupAlbumFolder: checked,
    });
  };

  const handleSelectVideoCeiling = (ceiling: CollectionVideoCeiling | null) => {
    const result = analyze.data;
    if (result == null || !offersVideoCeiling || analyze.isPending || createJob.isPending ||
      createPending.current) return;
    setVideoCeilingSelection(
      ceiling == null ? null : { analysisId: result.analysis_id, ceiling },
    );
    // Explicit Best Available must not let the remembered ceiling come back.
    clearRemembered({ collectionCeiling: null });
    writeLastSelection({ collectionCeiling: ceiling });
  };

  // A kind change (audio <-> video) drops the old live output choice for good.
  // A remembered profile that was never applied (incompatible with the current
  // kind) survives to be applied once to the next compatible kind; one that
  // was applied here, or any explicit live choice, is dropped on leaving.
  const leaveKindFor = (nextKind: OutputMediaKind | null) => {
    if (nextKind === outputKind) return;
    setOutputSelection(null);
    // A kind change returns the destination to App Library for good.
    setDestinationSelection(null);
    const rememberedProfile = rememberedValue.outputProfile;
    const applied =
      liveOutputSelection != null ||
      (outputKind != null &&
        rememberedProfile != null &&
        outputProfilesFor(outputKind).includes(rememberedProfile));
    if (applied) clearRemembered({ outputProfile: null });
  };

  // Switching the single-item Audio / Video mode starts the new kind from its
  // defaults: the old live source choice is dropped, a remembered quality that
  // was applied (or explicitly overridden) while leaving Video never returns,
  // and the output/destination reset follows the usual kind-change rule. The
  // switch alone writes nothing to storage.
  const handleSelectSingleMode = (mode: OutputMediaKind) => {
    const result = analyze.data;
    if (result == null || result.content_type === "collection" || singleMode == null ||
      mode === singleMode || analyze.isPending || createJob.isPending || createPending.current) {
      return;
    }
    const available = mode === "video" ? videoQualityOptions.length > 0 : firstAudioFormat != null;
    if (!available) return;
    leaveKindFor(mode);
    if (singleMode === "video" && (hasLiveVariantSelection || rememberedQualityOption != null)) {
      clearRemembered({ videoQuality: null });
    }
    setVariantSelection(null);
    setAudioSourceOpenFor(null);
    setSingleModeSelection({ analysisId: result.analysis_id, mode });
  };

  const handleToggleAudioSource = () => {
    const result = analyze.data;
    if (result == null || analyze.isPending || createJob.isPending || createPending.current) return;
    setAudioSourceOpenFor(audioSourceExpanded ? null : result.analysis_id);
  };

  const handleSelectVariant = (variantId: string) => {
    const result = analyze.data;
    if (result == null || analyze.isPending || createJob.isPending || createPending.current) return;
    leaveKindFor(singleVariantKind(variantId));
    // Extractor variant ids are never remembered, so nothing is written here.
    setVariantSelection({ analysisId: result.analysis_id, variantId, quality: null });
  };

  const handleSelectVideoQuality = (key: string) => {
    const result = analyze.data;
    const option = videoQualityOptions.find((entry) => entry.key === key);
    if (result == null || option == null || analyze.isPending || createJob.isPending ||
      createPending.current) return;
    leaveKindFor(singleVariantKind(option.variantId));
    setVariantSelection({
      analysisId: result.analysis_id,
      variantId: option.variantId,
      quality: option.key,
    });
    writeLastSelection({ videoQuality: option.key });
  };

  const handleSelectOutputProfile = (profile: OutputProfile) => {
    const result = analyze.data;
    if (result == null || outputKind == null || analyze.isPending || createJob.isPending ||
      createPending.current || !outputProfilesFor(outputKind).includes(profile)) return;
    setOutputSelection({ analysisId: result.analysis_id, profile });
    writeLastSelection({ outputProfile: profile });
  };

  const handleToggleCollectionItem = (itemId: string) => {
    if (!collectionSnapshotMatches || analyze.data?.collection == null) return;
    const collection = analyze.data.collection;
    const item = collection.items.find((entry) => entry.item_id === itemId);
    if (item == null || !item.selectable) return;
    setCollectionSelection((current) => {
      if (current == null) return current;
      const selected = current.selectedItemIds;
      if (selected.includes(itemId)) {
        return { ...current, selectedItemIds: selected.filter((id) => id !== itemId) };
      }
      if (selected.length >= collection.selected_item_limit) return current;
      // Keep the snapshot's source order for the posted item ids.
      const order = collection.items.map((entry) => entry.item_id);
      const next = [...selected, itemId].sort(
        (a, b) => order.indexOf(a) - order.indexOf(b),
      );
      return { ...current, selectedItemIds: next };
    });
  };

  // Select All covers only this snapshot's analyzed, selectable items, within
  // the backend cap; it never includes unseen, unanalyzed or over-cap items.
  const handleSelectAllCollectionItems = () => {
    const collection = analyze.data?.collection;
    if (!collectionSnapshotMatches || collection == null) return;
    const cap = Math.max(0, collection.selected_item_limit);
    setCollectionSelection((current) =>
      current == null
        ? current
        : {
            ...current,
            selectedItemIds: collection.items
              .filter((item) => item.selectable)
              .slice(0, cap)
              .map((item) => item.item_id),
          },
    );
  };

  const handleDeselectAllCollectionItems = () => {
    if (!collectionSnapshotMatches) return;
    setCollectionSelection((current) =>
      current == null ? current : { ...current, selectedItemIds: [] },
    );
  };

  const handleSelectCollectionMode = (mode: CollectionMode) => {
    if (!collectionSnapshotMatches) return;
    const previousMode = activeCollectionSelection?.mode ?? null;
    // The mode decides the audio/video output set and the Plex destination
    // that fits it: a change clears both (destination back to App Library).
    if (mode !== previousMode) {
      setOutputSelection(null);
      setDestinationSelection(null);
    }
    // The first explicit mode keeps the remembered values (applied only where
    // valid for it); a later mode change resets them like any other choice.
    // Leaving a YouTube Music default is the first explicit choice: only a
    // profile that was really applied (live or remembered) is dropped.
    if (previousMode != null && mode !== previousMode) {
      const rememberedProfile = rememberedValue.outputProfile;
      const applied =
        activeCollectionSelection?.modeIsDefault !== true ||
        liveOutputSelection != null ||
        (rememberedProfile != null && outputProfilesFor(previousMode).includes(rememberedProfile));
      if (applied) clearRemembered({ outputProfile: null });
    }
    // Audio has no video ceiling: a stale choice never returns on video.
    if (mode === "audio") {
      setVideoCeilingSelection(null);
      clearRemembered({ collectionCeiling: null });
    }
    setCollectionSelection((current) =>
      current == null ? current : { ...current, mode, modeIsDefault: false },
    );
  };

  // The UI has no manual platform control: the hint is always null and the
  // backend detects the source (PRODUCT_SPEC §4).
  const runAnalysis = (nextUrl: string) => {
    analyze.mutate({ url: nextUrl.trim(), platform_hint: null }, {
      // Snapshot-scoped selection: every successful analysis resets the
      // defaults and the mode so old item ids are never reused.
      onSuccess: (result) => {
        if (!mounted.current) return;
        setCollectionSelection(defaultCollectionSelection(result));
        // The single-item Audio / Video mode returns to its default, even for
        // a repeated analysis id.
        setSingleModeSelection(null);
        // A single-video quality/variant choice never survives a new analysis,
        // even with a repeated analysis id: it restarts at Best Available.
        setVariantSelection(null);
        // The audio source disclosure starts collapsed again.
        setAudioSourceOpenFor(null);
        // Every successful analysis restarts at Original, even for a repeated
        // analysis id.
        setOutputSelection(null);
        setVideoCeilingSelection(null);
        // Every new draft starts at App Library, even for a repeated analysis id.
        setDestinationSelection(null);
      },
    });
  };

  const handleSubmit = () => {
    runAnalysis(url);
  };

  const handleCreated = (created: Job) => {
    if (!mounted.current) return;
    trackingGeneration.current += 1;
    trackedJob.current = created;
    detailWanted.current = null;
    setItemsLoadStatus(created.items != null ? "loaded" : "loading");
    retryFloor.current = null;
    retryErrorFloor.current = null;
    retryPending.current = false;
    cancelPending.current = false;
    setIsRetrying(false);
    setIsCancelling(false);
    setRetryError(null);
    activityRequestGeneration.current += 1;
    activityJobIdRef.current = created.id;
    setJob(created);
    // A new job id means a new activity history.
    setActivityEvents([]);
    setActivityLoadStatus("idle");
  };

  const handleDownload = () => {
    const result = analyze.data;
    // A pending analyze/create must not post a stale snapshot or duplicate
    // the create mutation. The ref rejects a second synchronous create that
    // arrives before the pending state has rendered.
    if (
      result == null ||
      analyze.isPending ||
      createJob.isPending ||
      createPending.current
    ) {
      return;
    }
    // A failed create keeps the selection for an explicit retry; the ref is
    // released by onSettled on both success and error, never before.
    const releaseCreate = () => {
      createPending.current = false;
    };

    if (result.content_type === "collection") {
      const selection = collectionSelection;
      const collection = result.collection;
      if (
        collection == null ||
        selection?.analysisId !== result.analysis_id ||
        selection.mode == null ||
        selection.selectedItemIds.length === 0
      ) {
        return;
      }
      // Project onto the owned snapshot: distinct selectable ids in the
      // snapshot's source order, within the backend cap.
      const chosen = new Set(selection.selectedItemIds);
      const itemIds = collection.items
        .filter((item) => item.selectable && chosen.has(item.item_id))
        .map((item) => item.item_id);
      if (
        itemIds.length === 0 ||
        itemIds.length > collection.selected_item_limit
      ) {
        return;
      }
      createPending.current = true;
      createJob.mutate(
        {
          analysis_id: result.analysis_id,
          item_ids: itemIds,
          collection_mode: selection.mode,
          collection_profile:
            selection.mode === "video" && videoCeiling != null
              ? { kind: "original_best_available", max_height: videoCeiling }
              : { kind: "original_best_available" },
          output_profile: outputProfile,
          destination,
          ...(libraryCopy ? { library_copy: true as const } : {}),
          ...(groupAlbumFolder ? { group_album_folder: true as const } : {}),
        },
        { onSuccess: handleCreated, onSettled: releaseCreate },
      );
      return;
    }
    if (selectedVariantId != null) {
      createPending.current = true;
      createJob.mutate(
        {
          analysis_id: result.analysis_id,
          variant_id: selectedVariantId,
          output_profile: outputProfile,
          destination,
          ...(libraryCopy ? { library_copy: true as const } : {}),
        },
        { onSuccess: handleCreated, onSettled: releaseCreate },
      );
    }
  };

  // Live updates via SSE, with periodic REST polling as the fallback when
  // the event stream drops. One SSE connection per tracked job serves both
  // job state and activity events; the SSE stream replays nothing on first
  // connect, so initial activity history comes from REST after SSE is open,
  // and an SSE drop refreshes it from REST again.
  const jobId = job?.id ?? null;

  const refreshActivity = useCallback(async () => {
    if (jobId == null) {
      return;
    }
    const requestGeneration = ++activityRequestGeneration.current;
    setActivityLoadStatus("loading");
    try {
      const events = await getJobActivity(jobId);
      if (
        activityJobIdRef.current !== jobId ||
        activityRequestGeneration.current !== requestGeneration
      ) {
        return;
      }
      setActivityEvents((previous) => mergeActivityEvents(previous, events));
      setActivityLoadStatus("loaded");
    } catch {
      if (
        activityJobIdRef.current === jobId &&
        activityRequestGeneration.current === requestGeneration
      ) {
        setActivityLoadStatus("error");
      }
    }
  }, [jobId]);

  useEffect(() => {
    if (jobId == null) {
      return;
    }
    let hasOpened = false;
    let disposed = false;
    const unsubscribe = subscribeToJobUpdates(
      (updated) => {
        if (!disposed && updated.id === jobId) {
          if (acceptSnapshot(updated) && updated.job_type === "collection") {
            void refreshCollection();
          }
        }
      },
      () => {
        // The event stream dropped: refresh authoritative REST state.
        if (!disposed && hasOpened) {
          void refreshActivity();
          void refreshCollection();
        }
      },
      (activityEvent) => {
        if (!disposed && activityEvent.job_id === jobId) {
          setActivityEvents((previous) =>
            mergeActivityEvents(previous, [activityEvent]),
          );
        }
      },
      () => {
        if (disposed) return;
        // Subscribe first, then close the history/live race with REST.
        hasOpened = true;
        void refreshActivity();
        void refreshCollection();
      },
    );
    return () => {
      disposed = true;
      unsubscribe();
    };
  }, [jobId, refreshActivity, acceptSnapshot, refreshCollection]);

  const jobActive = job != null && isActiveJob(job.status);
  const pollKey = jobActive ? jobId : null;
  useEffect(() => {
    if (pollKey == null) {
      return;
    }
    let cancelled = false;
    const poll = window.setInterval(async () => {
      if (trackedJob.current?.job_type === "collection") {
        void refreshCollection();
        return;
      }
      const generation = trackingGeneration.current;
      try {
        const fresh = await getJob(pollKey);
        if (!cancelled && generation === trackingGeneration.current) {
          acceptSnapshot(fresh);
        }
      } catch {
        // Transient polling failure: the SSE stream or the next poll recovers.
      }
    }, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(poll);
    };
  }, [pollKey, acceptSnapshot, refreshCollection]);

  const handleCancel = async () => {
    const current = trackedJob.current;
    if (current == null || !isActiveJob(current.status) || cancelPending.current || retryPending.current) return;
    const generation = trackingGeneration.current;
    cancelPending.current = true;
    setIsCancelling(true);
    try {
      const updated = await cancelJobRequest(current.id);
      if (generation === trackingGeneration.current) acceptSnapshot(updated, true);
    } catch {
      // Keep the panel as-is; polling will reflect the outcome.
    } finally {
      if (mounted.current && generation === trackingGeneration.current) {
        cancelPending.current = false;
        setIsCancelling(false);
      }
    }
  };

  const handleRetry = async () => {
    const current = trackedJob.current;
    if (current == null || !canRetryJob(current) || retryPending.current || cancelPending.current) return;
    const generation = ++trackingGeneration.current;
    retryPending.current = true;
    const previousFloor = retryFloor.current;
    retryFloor.current = snapshotTime(current);
    if (current.job_type === "collection") {
      const pending = { ...current, items: null };
      trackedJob.current = pending;
      setJob(pending);
      setItemsLoadStatus("loading");
    }
    setIsRetrying(true);
    retryErrorFloor.current = null;
    setRetryError(null);
    const stillTracked = () => mounted.current && generation === trackingGeneration.current;
    try {
      const updated = await retryJob(current.id);
      if (!stillTracked()) return;
      // SSE may already have observed this attempt progressing or finishing
      // while the queued HTTP response was in flight.
      if (trackedJob.current?.id === current.id &&
        snapshotTime(trackedJob.current) === snapshotTime(current)) acceptSnapshot(updated, true);
      else if (current.job_type === "collection") void refreshCollection();
      void refreshActivity();
    } catch (error) {
      if (!stillTracked()) return;
      const failureTime = snapshotTime(current);
      const newerAttemptObserved = trackedJob.current?.id === current.id
        && snapshotTime(trackedJob.current) > failureTime;
      retryErrorFloor.current = newerAttemptObserved ? null : failureTime;
      setRetryError(newerAttemptObserved ? null : error instanceof ApiRequestError
        ? error.message
        : "Could not retry the download. Check your connection and try again.");
      // A lost response may still mean the server accepted the action. Only
      // read authoritative state; never automatically repeat the mutation.
      try {
        const fresh = await getJob(current.id);
        if (!stillTracked()) return;
        retryFloor.current = previousFloor;
        acceptSnapshot(fresh, true);
        void refreshActivity();
      } catch {
        if (stillTracked()) retryFloor.current = previousFloor;
      }
    } finally {
      if (stillTracked()) {
        retryPending.current = false;
        setIsRetrying(false);
      }
    }
  };

  const analyzeError = analyze.error;
  const analyzeRetryable =
    analyzeError instanceof ApiRequestError && analyzeError.retryable;
  const createError = createJob.error;
  // Rendered by AnalysisResult inside the collection output section.
  const videoCeilingControl = (
    <>
      <fieldset className="destination-group">
        <legend>Video quality</legend>
        <label className="destination-option">
          <input
            type="radio"
            name="collection-video-ceiling"
            value="best"
            checked={videoCeiling == null}
            disabled={analyze.isPending || createJob.isPending}
            onChange={() => handleSelectVideoCeiling(null)}
          />
          Best Available
        </label>
        {COLLECTION_VIDEO_CEILINGS.map((ceiling) => (
          <label key={ceiling} className="destination-option">
            <input
              type="radio"
              name="collection-video-ceiling"
              value={ceiling}
              checked={videoCeiling === ceiling}
              disabled={analyze.isPending || createJob.isPending}
              onChange={() => handleSelectVideoCeiling(ceiling)}
            />
            {`Up to ${ceiling}p`}
          </label>
        ))}
      </fieldset>
      <p className="muted-note">
        A limit prefers each item's best source whose shorter side fits it
        (Up to 1080p covers 1920×1080 and vertical 1080×1920). If an item has no
        source within the limit, its Best Available source is used instead.
        Video is never resized; the output format is chosen separately.
      </p>
    </>
  );

  return (
    <section>
      <h1>New Download</h1>
      <AnalyzeForm
        url={url}
        isPending={analyze.isPending}
        onUrlChange={setUrl}
        onSubmit={handleSubmit}
      />

      {analyzeError && (
        <div className="error-banner" role="alert">
          <p>{analyzeError.message}</p>
          {analyzeRetryable && (
            <button type="button" className="button-secondary" onClick={handleSubmit}>
              Retry
            </button>
          )}
        </div>
      )}

      {createError && (
        <div className="error-banner" role="alert">
          <p>{createError.message}</p>
        </div>
      )}

      {analyze.data && (
        <AnalysisResult
          result={analyze.data}
          selectedVariantId={selectedVariantId}
          videoQualityOptions={videoQualityOptions}
          selectedVideoQualityKey={selectedQualityKey}
          onSelectVideoQuality={handleSelectVideoQuality}
          selectedCollectionItemIds={activeCollectionSelection?.selectedItemIds ?? []}
          collectionMode={activeCollectionSelection?.mode ?? null}
          singleMode={singleMode}
          onSelectSingleMode={handleSelectSingleMode}
          audioSourceExpanded={audioSourceExpanded}
          onToggleAudioSource={handleToggleAudioSource}
          outputKind={outputKind}
          outputProfile={outputProfile}
          collectionQualityControl={offersVideoCeiling ? videoCeilingControl : null}
          isCreatingJob={createJob.isPending}
          isAnalyzing={analyze.isPending}
          onSelectVariant={handleSelectVariant}
          onSelectOutputProfile={handleSelectOutputProfile}
          destination={destination}
          destinationOptions={destinationOptions}
          onSelectDestination={handleSelectDestination}
          libraryCopy={libraryCopy}
          onToggleLibraryCopy={handleToggleLibraryCopy}
          offersGroupAlbumFolder={offersGroupAlbumFolder}
          groupAlbumFolder={groupAlbumFolder}
          onToggleGroupAlbumFolder={handleToggleGroupAlbumFolder}
          onToggleCollectionItem={handleToggleCollectionItem}
          onSelectAllCollectionItems={handleSelectAllCollectionItems}
          onDeselectAllCollectionItems={handleDeselectAllCollectionItems}
          onSelectCollectionMode={handleSelectCollectionMode}
          onDownload={handleDownload}
        />
      )}

      {job && (
        <JobProgress
          job={job}
          itemsLoadStatus={itemsLoadStatus}
          isCancelling={isCancelling}
          onCancel={handleCancel}
          isRetrying={isRetrying}
          retryError={retryError}
          onRetry={handleRetry}
          activityEvents={activityEvents}
          activityLoadStatus={activityLoadStatus}
          onRefreshActivity={() => void refreshActivity()}
        />
      )}
    </section>
  );
}
