import { useMutation } from "@tanstack/react-query";
import { apiGet, apiPost } from "./client";

export type JobStatus =
  | "queued"
  | "analyzing"
  | "downloading"
  | "post_processing"
  | "finalizing"
  | "completed"
  | "failed"
  | "cancelled";

export const ACTIVE_JOB_STATUSES: readonly JobStatus[] = [
  "queued",
  "analyzing",
  "downloading",
  "post_processing",
  "finalizing",
];

export function isActiveJob(status: JobStatus): boolean {
  return ACTIVE_JOB_STATUSES.includes(status);
}

export interface JobProgress {
  percent: number;
  downloaded_bytes: number | null;
  total_bytes: number | null;
  speed_bytes_per_second: number | null;
  eta_seconds: number | null;
}

export interface JobErrorBody {
  code: string;
  message: string;
  retryable: boolean;
}

export interface JobItem {
  id: string;
  item_id: string;
  source_order: number;
  source_id: string | null;
  source_url: string;
  title: string | null;
  playlist_index: number | null;
  track_number: number | null;
  disc_number: number | null;
  status: JobStatus;
  progress: JobProgress;
  final_path: string | null;
  error: JobErrorBody | null;
}

export interface Job {
  id: string;
  analysis_id: string;
  variant_id: string;
  status: JobStatus;
  title: string;
  source_url: string;
  destination: string;
  progress: JobProgress;
  final_path: string | null;
  error: JobErrorBody | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  completed_at: string | null;
  // Collection jobs (M5): absent/null on legacy single-job responses.
  job_type?: "single" | "collection";
  collection_mode?: CollectionMode | null;
  collection_profile?: CollectionProfile | null;
  // Absent on responses/fixtures that predate M6.4b; reads as Original.
  output_profile?: OutputProfile;
  total_items?: number | null;
  completed_items?: number | null;
  failed_items?: number | null;
  items?: JobItem[] | null;
}

/**
 * Retry follows the backend's `error.retryable` decision for terminal
 * failed/cancelled jobs, single and collection alike (cancelled single
 * Retry, PRODUCT_SPEC §17 Q2); no business rule is duplicated here.
 */
export function canRetryJob(job: Job): boolean {
  return Boolean(job.error?.retryable && (job.status === "failed" || job.status === "cancelled"));
}

export type CollectionMode = "audio" | "video";

/** Native source-aware preference; not a conversion or quality promise. */
export interface CollectionProfile {
  kind: "original_best_available";
  max_height?: number | null;
}

/**
 * Explicit conversion target of a new job, separate from the source variant
 * and from `CollectionProfile`. The backend accepts the audio set for audio
 * sources/modes and the video set for video sources/modes.
 */
export type OutputProfile =
  | "original"
  | "mp3"
  | "wav"
  | "m4a"
  | "opus"
  | "flac"
  | "mp4";

export type OutputMediaKind = "audio" | "video";

export const AUDIO_OUTPUT_PROFILES: readonly OutputProfile[] = [
  "original",
  "mp3",
  "wav",
  "m4a",
  "opus",
  "flac",
];

export const VIDEO_OUTPUT_PROFILES: readonly OutputProfile[] = ["original", "mp4"];

export function outputProfilesFor(kind: OutputMediaKind): readonly OutputProfile[] {
  return kind === "audio" ? AUDIO_OUTPUT_PROFILES : VIDEO_OUTPUT_PROFILES;
}

/** Download destination ids (PRODUCT_SPEC §11); equal to the catalog storage types. */
export type JobDestination = "app_library" | "plex_music" | "plex_video";

export const DEFAULT_JOB_DESTINATION: JobDestination = "app_library";

const DESTINATION_LABELS: Record<JobDestination, string> = {
  app_library: "App Library",
  plex_music: "Plex Music",
  plex_video: "Plex Videos",
};

/**
 * Shared display label of a job's persisted destination (PRODUCT_SPEC §11
 * names). An unknown value is never presented as App Library.
 */
export function destinationLabel(destination: string): string {
  return Object.hasOwn(DESTINATION_LABELS, destination)
    ? DESTINATION_LABELS[destination as JobDestination]
    : "the selected destination";
}

/** Completion line for a finished job: its real destination plus `final_path`. */
export function savedToLabel(job: Pick<Job, "destination" | "final_path">): string {
  return `Saved to ${destinationLabel(job.destination)}${job.final_path ? ` — ${job.final_path}` : ""}`;
}

/**
 * Media kind a Plex destination accepts (Plex Music: audio only, Plex
 * Videos: video only); App Library accepts both. The backend enforces the
 * same rule; this only keeps the UI from offering an invalid choice.
 */
export function destinationAcceptsKind(
  destination: JobDestination,
  kind: OutputMediaKind | null,
): boolean {
  if (destination === "app_library") return true;
  if (kind == null) return false;
  return destination === "plex_music" ? kind === "audio" : kind === "video";
}

/** Existing single-format request: analysis plus one variant id. */
export interface CreateSingleJobRequest {
  analysis_id: string;
  variant_id: string;
  output_profile?: OutputProfile;
  destination: JobDestination;
  /** Opt-in extra App Library copy; sent only as true, omitted otherwise. */
  library_copy?: true;
}

/**
 * Collection request: backend snapshot item ids, an explicit collection-level
 * mode and an optional native profile. Mutually exclusive with `variant_id`
 * on the backend wire; no synthetic ids or URLs are ever sent.
 */
export interface CreateCollectionJobRequest {
  analysis_id: string;
  item_ids: string[];
  collection_mode: CollectionMode;
  collection_profile?: CollectionProfile | null;
  output_profile?: OutputProfile;
  destination: JobDestination;
  /** Opt-in extra App Library copy; sent only as true, omitted otherwise. */
  library_copy?: true;
  /**
   * Opt-in `Save selected tracks to one album folder` (Plex Music audio
   * collections only); sent only as true, omitted otherwise.
   */
  group_album_folder?: true;
}

export type CreateJobRequest = CreateSingleJobRequest | CreateCollectionJobRequest;

export function useCreateJob() {
  return useMutation({
    mutationFn: (request: CreateJobRequest) =>
      apiPost<Job, CreateJobRequest>("/api/v1/jobs", request),
  });
}

/** Scoped listing envelope; `next_cursor` is always null for `scope=active`. */
export interface ScopedJobList {
  jobs: Job[];
  next_cursor: string | null;
}

export async function listActiveJobs(): Promise<ScopedJobList> {
  return apiGet<ScopedJobList>("/api/v1/jobs?scope=active");
}

/** The cursor is server-issued and opaque: it is passed through unchanged. */
export async function listHistoryJobs(
  options: { cursor?: string | null; limit?: number } = {},
): Promise<ScopedJobList> {
  const params = new URLSearchParams({ scope: "history" });
  if (options.limit !== undefined) {
    params.set("limit", String(options.limit));
  }
  if (options.cursor !== null && options.cursor !== undefined) {
    params.set("cursor", options.cursor);
  }
  return apiGet<ScopedJobList>(`/api/v1/jobs?${params.toString()}`);
}

export async function getJob(jobId: string): Promise<Job> {
  return apiGet<Job>(`/api/v1/jobs/${jobId}`);
}

export async function cancelJob(jobId: string): Promise<Job> {
  return apiPost<Job, Record<string, never>>(`/api/v1/jobs/${jobId}/cancel`, {});
}

export async function retryJob(jobId: string): Promise<Job> {
  return apiPost<Job, Record<string, never>>(`/api/v1/jobs/${jobId}/retry`, {});
}

/** Server-issued Clear History snapshot: an opaque token plus its job count only. */
export interface ClearHistoryPreview {
  preview_id: string;
  job_count: number;
}

export interface ClearHistoryResult {
  deleted_count: number;
  failed_count: number;
}

/** Expired, consumed or unknown preview (409); the UI asks for a new preview. */
export const CLEAR_PREVIEW_EXPIRED = "clear_preview_expired";

export async function previewClearHistory(includeCancelled: boolean): Promise<ClearHistoryPreview> {
  return apiPost<ClearHistoryPreview, { include_cancelled: boolean }>(
    "/api/v1/jobs/clear-history/preview",
    { include_cancelled: includeCancelled },
  );
}

/** Sends only the opaque `preview_id`: no job ids, counts or paths. */
export async function confirmClearHistory(previewId: string): Promise<ClearHistoryResult> {
  return apiPost<ClearHistoryResult, { preview_id: string }>(
    "/api/v1/jobs/clear-history/confirm",
    { preview_id: previewId },
  );
}
