import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../src/app/App";
import type { AnalyzeRequest, NormalizedAnalysis } from "../src/api/analysis";
import type { Job } from "../src/api/jobs";
import bandcampIcon from "../src/assets/platforms/bandcamp.svg";
import instagramIcon from "../src/assets/platforms/instagram.svg";
import redditIcon from "../src/assets/platforms/reddit.svg";
import soundcloudIcon from "../src/assets/platforms/soundcloud.svg";
import tiktokIcon from "../src/assets/platforms/tiktok.svg";
import twitchIcon from "../src/assets/platforms/twitch.svg";
import vimeoIcon from "../src/assets/platforms/vimeo.svg";
import xIcon from "../src/assets/platforms/x.svg";
import youtubeIcon from "../src/assets/platforms/youtube.svg";
import youtubeMusicIcon from "../src/assets/platforms/youtubemusic.svg";

type FetchHandler = (url: string, init?: RequestInit) => Promise<Response>;

function stubFetch(handler: FetchHandler) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    handler(String(input), init),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

class FakeEventSource {
  static current: FakeEventSource | null = null;

  readonly url: string;
  onerror: (() => void) | null = null;
  private readonly listeners = new Map<string, EventListener[]>();

  constructor(url: string | URL) {
    this.url = String(url);
    FakeEventSource.current = this;
  }

  addEventListener(type: string, listener: EventListener) {
    const listeners = this.listeners.get(type) ?? [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  emit(type: string, data: unknown) {
    const event = new MessageEvent(type, { data: JSON.stringify(data) });
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }

  close() {}
}

function stubEventSource() {
  FakeEventSource.current = null;
  vi.stubGlobal("EventSource", FakeEventSource);
}

function okHealthHandler(analysisResponse: () => Promise<Response>) {
  return stubFetch((url, init) => {
    if (url === "/api/v1/health") {
      return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
    }
    if (url === "/api/v1/analysis") {
      return analysisResponse();
    }
    return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
  });
}

const singleResult: NormalizedAnalysis = {
  analysis_id: "a".repeat(32),
  original_url: "https://www.youtube.com/watch?v=abc123",
  source_id: "abc123",
  detected_platform: "youtube",
  detected_platform_label: "YouTube",
  extractor: "Youtube",
  title: "Test Video",
  uploader: "Test Channel",
  duration_seconds: 205.4,
  thumbnail_url: null,
  content_type: "single",
  formats: [
    {
      variant_id: "video-best",
      format_id: "137",
      label: "Best Available (1080p)",
      kind: "video_only",
      ext: "mp4",
      resolution_label: "1080p",
      width: 1920,
      height: 1080,
      fps: 30,
      video_codec: "h264",
      audio_codec: null,
      bitrate_kbps: null,
      filesize_bytes: 95_000_000,
      filesize_approx_bytes: null,
    },
    {
      variant_id: "video-1080",
      format_id: "137",
      label: "1080p",
      kind: "video_only",
      ext: "mp4",
      resolution_label: "1080p",
      width: 1920,
      height: 1080,
      fps: 30,
      video_codec: "h264",
      audio_codec: null,
      bitrate_kbps: null,
      filesize_bytes: 95_000_000,
      filesize_approx_bytes: null,
    },
    {
      variant_id: "video-720",
      format_id: "22",
      label: "720p",
      kind: "muxed",
      ext: "mp4",
      resolution_label: "720p",
      width: 1280,
      height: 720,
      fps: 25,
      video_codec: "h264",
      audio_codec: "aac",
      bitrate_kbps: null,
      filesize_bytes: 30_000_000,
      filesize_approx_bytes: null,
    },
    {
      variant_id: "audio-opus-160",
      format_id: "251",
      label: null,
      kind: "audio_only",
      ext: "webm",
      resolution_label: null,
      width: null,
      height: null,
      fps: null,
      video_codec: null,
      audio_codec: "opus",
      bitrate_kbps: 160,
      filesize_bytes: 4_100_000,
      filesize_approx_bytes: null,
    },
  ],
  collection: null,
  platform_hint: null,
  platform_mismatch: false,
};

const collectionResult: NormalizedAnalysis = {
  ...singleResult,
  detected_platform: "soundcloud",
  detected_platform_label: "SoundCloud",
  title: "Test Album",
  uploader: "Test Artist",
  duration_seconds: null,
  content_type: "collection",
  formats: [],
  collection: {
    title: "Test Album",
    total_items: 8,
    truncated: true,
    preview_items: [
      {
        source_id: "t1",
        url: null,
        title: "Track One",
        duration_seconds: 120,
        position: 1,
      },
      {
        source_id: "t2",
        url: null,
        title: "Track Two",
        duration_seconds: 140,
        position: 2,
      },
    ],
    items: [],
    selection_scope: "legacy_preview",
    analysis_window_limit: 25,
    analyzed_items: 0,
    selectable_items: 0,
    selected_item_limit: 200,
    total_items_known: false,
    selection_truncated: true,
    selection_limit_message:
      "v0.1 allows at most 200 selected items per job. Only selectable items in this analysis snapshot are available; unseen items are not included.",
  },
};

const queuedJob: Job = {
  id: "job-1",
  analysis_id: singleResult.analysis_id,
  variant_id: singleResult.formats[0].variant_id,
  status: "queued",
  title: "Test Video",
  source_url: singleResult.original_url,
  destination: "app_library",
  progress: {
    percent: 0,
    downloaded_bytes: null,
    total_bytes: null,
    speed_bytes_per_second: null,
    eta_seconds: null,
  },
  final_path: null,
  error: null,
  created_at: "2026-09-28T12:00:00Z",
  updated_at: "2026-09-28T12:00:00Z",
  started_at: null,
  completed_at: null,
};

const failedRetryJob: Job = {
  ...queuedJob,
  status: "failed",
  error: { code: "download_failed", message: "Download failed on first attempt.", retryable: true },
  updated_at: "2026-09-28T12:00:03.123456Z",
  completed_at: "2026-09-28T12:00:03.123456Z",
};
const retriedJob: Job = {
  ...queuedJob,
  updated_at: "2026-09-28T12:00:03.123457Z",
};

function retryFlowHandler(
  retry: () => Promise<Response>,
  read: () => Promise<Response> = () => Promise.resolve(jsonResponse(failedRetryJob)),
  create: () => Job = () => queuedJob,
  cancel?: () => Promise<Response>,
) {
  stubEventSource();
  return stubFetch((url, init) => {
    if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
    if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(singleResult));
    if (url === "/api/v1/jobs" && init?.method === "POST") return Promise.resolve(jsonResponse(create()));
    if (url === "/api/v1/jobs/job-1/retry") return retry();
    if (url === "/api/v1/jobs/job-1/cancel" && cancel) return cancel();
    if (url === "/api/v1/jobs/job-1") return read();
    if (url.endsWith("/activity")) return Promise.resolve(jsonResponse({ events: [] }));
    return Promise.reject(new Error(`Unexpected fetch: ${url}`));
  });
}

async function showRetryableFailure() {
  const { user } = await renderNewDownload();
  await createQueuedJob(user);
  act(() => FakeEventSource.current?.emit("job.failed", failedRetryJob));
  await screen.findByRole("button", { name: "Retry" });
  return user;
}

function jobFlowHandler(cancelResponse?: Job) {
  stubEventSource();
  return stubFetch((url, init) => {
    if (url === "/api/v1/health") {
      return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
    }
    if (url === "/api/v1/analysis") {
      return Promise.resolve(jsonResponse(singleResult));
    }
    if (url === `/api/v1/jobs/${queuedJob.id}/cancel`) {
      return Promise.resolve(jsonResponse(cancelResponse));
    }
    if (url === "/api/v1/jobs" && init?.method === "POST") {
      return Promise.resolve(jsonResponse(queuedJob));
    }
    return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
  });
}

async function analyzeSingleResult(user: ReturnType<typeof userEvent.setup>) {
  await fillAndSubmit(user, singleResult.original_url);
  await screen.findByText(singleResult.title ?? "Test Video");
}

async function createQueuedJob(user: ReturnType<typeof userEvent.setup>) {
  await analyzeSingleResult(user);
  await user.click(screen.getByRole("button", { name: "Download" }));
  await screen.findByText("Queued");
  await waitFor(() => expect(FakeEventSource.current).not.toBeNull());
}

async function renderNewDownload() {
  render(<App />);
  const user = userEvent.setup();
  return { user };
}

async function fillAndSubmit(user: ReturnType<typeof userEvent.setup>, url: string) {
  await user.type(screen.getByLabelText("URL"), url);
  await user.click(screen.getByRole("button", { name: "Analyze" }));
}

// The visible Audio / Video mode (single and collection share the legend).
const modeRadio = (name: "Audio" | "Video") =>
  within(screen.getByRole("group", { name: "Audio / Video" })).getByRole("radio", { name });
async function chooseMode(user: ReturnType<typeof userEvent.setup>, name: "Audio" | "Video") {
  await user.click(modeRadio(name));
}

// Single Audio source selector: compact summary plus a collapsed disclosure.
const audioSource = () => screen.getByRole("group", { name: "Audio source" });
const audioSourceToggle = () =>
  within(audioSource()).getByRole("button", { name: /Change source|Hide sources/ });
async function openAudioSources(user: ReturnType<typeof userEvent.setup>) {
  await user.click(within(audioSource()).getByRole("button", { name: "Change source" }));
}
const audioCodecRadio = (codec: string, name: RegExp) =>
  within(within(audioSource()).getByRole("group", { name: codec })).getByRole("radio", { name });

// Last selection lives in jsdom localStorage: isolate every test, and make
// the "reset on a new analysis" tests independent of persistence by refusing
// writes (the live reset logic is then the only thing under test).
const STORAGE_KEY = "downloader.new-download.last-selection";
const refuseStorageWrites = () =>
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("denied", "QuotaExceededError");
  });

beforeEach(() => {
  window.localStorage.clear();
});

// Fake clipboard for the URL Paste button. `readText: undefined` models a
// browser without clipboard access; restored after every test.
let restoreClipboard: (() => void) | null = null;
function stubClipboard(readText: (() => Promise<string>) | undefined) {
  const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: readText ? { readText } : undefined,
  });
  restoreClipboard = () => {
    if (original) Object.defineProperty(navigator, "clipboard", original);
    else delete (navigator as unknown as Record<string, unknown>).clipboard;
  };
}

afterEach(() => {
  restoreClipboard?.();
  restoreClipboard = null;
  vi.restoreAllMocks();
});

describe("NewDownloadPage", () => {
  it("only offers Retry for a retryable failed or cancelled job", async () => {
    retryFlowHandler(() => Promise.resolve(jsonResponse(retriedJob)));
    await showRetryableFailure();
    expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
    const statuses = ["queued", "analyzing", "downloading", "post_processing", "finalizing", "completed", "cancelled", "failed"] as const;
    for (const [index, status] of statuses.entries()) {
      const terminalRetry = status === "failed" || status === "cancelled";
      act(() => FakeEventSource.current?.emit("job.updated", {
        ...failedRetryJob, status, error: { ...failedRetryJob.error, retryable: !terminalRetry },
        // Each independent status transition is a strictly newer snapshot.
        updated_at: `2026-09-28T12:00:${String(4 + index).padStart(2, "0")}Z`,
      }));
      expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    }
    // Cancelled single Retry (Q2): the backend's retryable flag alone decides.
    act(() => FakeEventSource.current?.emit("job.cancelled", {
      ...failedRetryJob, status: "cancelled",
      error: { code: "cancelled", message: "The download was cancelled.", retryable: true },
      updated_at: "2026-09-28T12:00:20Z",
    }));
    expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
  });

  it("posts an empty payload to the same id once, preserves Activity and resumes polling", async () => {
    const pending = deferred<Response>();
    const fetchMock = retryFlowHandler(() => pending.promise, () => Promise.resolve(jsonResponse({
      ...retriedJob, status: "downloading", updated_at: "2026-09-28T12:00:04Z",
    })));
    const user = await showRetryableFailure();
    act(() => FakeEventSource.current?.emit("activity.created", {
      id: 1, job_id: queuedJob.id, level: "error", event_type: "job.failed", message: "Historical attempt", created_at: failedRetryJob.updated_at,
    }));
    await user.click(screen.getByRole("button", { name: /Activity/ }));
    expect(screen.getByText("Historical attempt")).toBeInTheDocument();
    const retry = screen.getByRole("button", { name: "Retry" });
    act(() => { retry.click(); retry.click(); });
    expect(screen.getByRole("button", { name: "Retrying…" })).toBeDisabled();
    const calls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"));
    expect(calls).toHaveLength(1);
    expect(calls[0]?.[0]).toBe("/api/v1/jobs/job-1/retry");
    expect(calls[0]?.[1]?.method).toBe("POST");
    expect(JSON.parse(String(calls[0]?.[1]?.body))).toEqual({});
    vi.useFakeTimers();
    try {
      await act(async () => pending.resolve(jsonResponse(retriedJob)));
      expect(screen.getByText("Queued")).toBeInTheDocument();
      expect(screen.getByRole("progressbar")).toBeInTheDocument();
      expect(screen.getByText("Historical attempt")).toBeInTheDocument();
      await act(async () => { await vi.advanceTimersByTimeAsync(2100); });
      expect(screen.getByText("Downloading")).toBeInTheDocument();
    } finally { vi.useRealTimers(); }
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/jobs")).toHaveLength(1);
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(1);
    act(() => FakeEventSource.current?.emit("job.completed", {
      ...retriedJob, status: "completed", updated_at: "2026-09-28T12:00:05Z",
    }));
    expect(screen.getByText("Completed")).toBeInTheDocument();
  });

  it.each(["downloading", "completed", "failed"] as const)("does not let late queued HTTP or old terminal SSE overwrite newer %s", async (status) => {
    const pending = deferred<Response>();
    retryFlowHandler(() => pending.promise);
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    act(() => FakeEventSource.current?.emit("job.failed", failedRetryJob));
    act(() => FakeEventSource.current?.emit("job.updated", {
      ...retriedJob, status, error: status === "failed" ? failedRetryJob.error : null,
      updated_at: "2026-09-28T12:00:03.123458Z",
    }));
    await act(async () => pending.resolve(jsonResponse(retriedJob)));
    expect(screen.getByText(status === "downloading" ? "Downloading" : status === "completed" ? "Completed" : "Failed")).toBeInTheDocument();
    expect(screen.queryByText("Queued")).not.toBeInTheDocument();
  });

  describe.each(["downloading", "completed"] as const)("equal-time snapshots after %s", (status) => {
    it.each(["queued", "failed", "downloading"] as const)("ignores stale %s SSE without contaminating current state", async (staleStatus) => {
      retryFlowHandler(() => Promise.resolve(jsonResponse(retriedJob)));
      await showRetryableFailure();
      const current: Job = { ...retriedJob, status, progress: { ...retriedJob.progress, percent: 64 } };
      act(() => FakeEventSource.current?.emit("job.updated", current));
      act(() => FakeEventSource.current?.emit("job.updated", {
        ...failedRetryJob, status: staleStatus, updated_at: current.updated_at,
      }));
      expect(screen.getByText(status === "downloading" ? "Downloading" : "Completed")).toBeInTheDocument();
      expect(screen.queryByText(failedRetryJob.error!.message)).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
      if (status === "downloading") expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "64");
    });

    it.each(["POST", "GET"])("keeps current state after delayed equal-time retry %s", async (phase) => {
      const post = deferred<Response>();
      const read = deferred<Response>();
      const fetchMock = retryFlowHandler(() => post.promise, () => read.promise);
      const user = await showRetryableFailure();
      await user.click(screen.getByRole("button", { name: "Retry" }));
      if (phase === "GET") {
        await act(async () => post.resolve(jsonResponse({ error: { message: "Retry response lost" } }, 503)));
        await screen.findByText("Retry response lost");
      }
      act(() => FakeEventSource.current?.emit("job.updated", { ...retriedJob, status }));
      await act(async () => {
        if (phase === "POST") post.resolve(jsonResponse(retriedJob));
        else read.resolve(jsonResponse({ ...failedRetryJob, updated_at: retriedJob.updated_at }));
      });
      expect(screen.getByText(status === "downloading" ? "Downloading" : "Completed")).toBeInTheDocument();
      expect(screen.queryByText("Queued")).not.toBeInTheDocument();
      expect(screen.queryByText(failedRetryJob.error!.message)).not.toBeInTheDocument();
      expect(screen.queryByText("Retry response lost")).not.toBeInTheDocument();
      expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(1);
    });
  });

  it.each(["queued", "failed"] as const)("rejects a delayed equal-time %s poll after downloading SSE", async (status) => {
    const poll = deferred<Response>();
    const fetchMock = retryFlowHandler(() => Promise.resolve(jsonResponse(retriedJob)), () => poll.promise);
    const { user } = await renderNewDownload();
    await createQueuedJob(user);
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/jobs/job-1")).toBe(true), { timeout: 3000 });
    act(() => FakeEventSource.current?.emit("job.updated", {
      ...retriedJob, status: "downloading", progress: { ...retriedJob.progress, percent: 64 },
    }));
    await act(async () => poll.resolve(jsonResponse({ ...failedRetryJob, status, updated_at: retriedJob.updated_at })));
    expect(screen.getByText("Downloading")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "64");
    expect(screen.queryByText(failedRetryJob.error!.message)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("ignores repeated equivalent timestamps but accepts strictly newer sub-millisecond snapshots", async () => {
    retryFlowHandler(() => Promise.resolve(jsonResponse(retriedJob)));
    await showRetryableFailure();
    const current: Job = { ...retriedJob, status: "downloading", progress: { ...retriedJob.progress, percent: 64 } };
    act(() => FakeEventSource.current?.emit("job.updated", current));
    for (const updated_at of [current.updated_at, "2026-09-28T12:00:03.1234570Z", current.updated_at]) {
      act(() => FakeEventSource.current?.emit("job.updated", { ...current, updated_at }));
      act(() => FakeEventSource.current?.emit("job.updated", {
        ...current, updated_at, progress: { ...current.progress, percent: 0 },
      }));
      expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "64");
    }
    act(() => FakeEventSource.current?.emit("job.failed", failedRetryJob));
    expect(screen.getByText("Downloading")).toBeInTheDocument();
    act(() => FakeEventSource.current?.emit("job.completed", {
      ...current, status: "completed", updated_at: "2026-09-28T12:00:03.123458Z",
    }));
    expect(screen.getByText("Completed")).toBeInTheDocument();
  });

  it.each(["api", "network"])("shows %s retry failure and permits an explicit reattempt after reconciliation", async (kind) => {
    let attempts = 0;
    const fetchMock = retryFlowHandler(() => {
      attempts += 1;
      if (attempts > 1) return Promise.resolve(jsonResponse(retriedJob));
      return kind === "api"
        ? Promise.resolve(jsonResponse({ error: { message: "Retry is unavailable", code: "job_not_retryable", retryable: false } }, 409))
        : Promise.reject(new TypeError("Failed to fetch"));
    });
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText(kind === "api" ? "Retry is unavailable" : /Could not retry the download/);
    await waitFor(() => expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled());
    expect(attempts).toBe(1);
    expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/jobs/job-1")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Queued");
    expect(attempts).toBe(2);
    expect(screen.queryByText(/Could not retry|Retry is unavailable/)).not.toBeInTheDocument();
  });

  it("reconciles a lost mutation response with the current active job without automatic retry", async () => {
    const fetchMock = retryFlowHandler(() => Promise.reject(new TypeError("network")), () => Promise.resolve(jsonResponse(retriedJob)));
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Queued");
    expect(screen.queryByText(/Could not retry the download/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    act(() => FakeEventSource.current?.emit("job.completed", {
      ...retriedJob, status: "completed", updated_at: "2026-09-28T12:00:05Z",
    }));
    expect(screen.getByText("Completed")).toBeInTheDocument();
    expect(screen.queryByText(/Could not retry the download/)).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(1);
  });

  it("clears a lost-response alarm when GET confirms a completed attempt", async () => {
    const fetchMock = retryFlowHandler(() => Promise.reject(new TypeError("network")),
      () => Promise.resolve(jsonResponse({ ...retriedJob, status: "completed", updated_at: "2026-09-28T12:00:05Z" })));
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Completed");
    expect(screen.queryByText(/Could not retry the download/)).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(1);
  });

  it.each(["api", "network"])("preserves the %s mutation error when reconciliation GET fails", async (kind) => {
    const fetchMock = retryFlowHandler(() => kind === "api"
      ? Promise.resolve(jsonResponse({ error: { message: "Retry is unavailable", code: "job_not_retryable", retryable: false } }, 409))
      : Promise.reject(new TypeError("network")), () => Promise.reject(new TypeError("GET failed")));
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled());
    expect(screen.getByText(kind === "api" ? "Retry is unavailable" : /Could not retry the download/)).toBeInTheDocument();
    expect(screen.getByText(failedRetryJob.error!.message)).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(1);
  });

  describe.each(["POST", "GET"])("newer SSE while %s is delayed", (phase) => {
    it.each(["downloading", "completed", "failed"] as const)("preserves newer %s without a false mutation alarm", async (status) => {
      const post = deferred<Response>();
      const read = deferred<Response>();
      const fetchMock = retryFlowHandler(() => post.promise, () => read.promise);
      const user = await showRetryableFailure();
      await user.click(screen.getByRole("button", { name: "Retry" }));
      if (phase === "GET") {
        await act(async () => post.resolve(jsonResponse({ error: { message: "Retry response lost" } }, 503)));
        await screen.findByText("Retry response lost");
      }
      act(() => FakeEventSource.current?.emit("job.updated", {
        ...retriedJob, status, updated_at: "2026-09-28T12:00:05Z",
        error: status === "failed" ? { code: "download_failed", message: "The new attempt failed.", retryable: true } : null,
      }));
      if (phase === "POST") {
        await act(async () => post.resolve(jsonResponse({ error: { message: "Retry response lost" } }, 503)));
      }
      await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/jobs/job-1")).toBe(true));
      // Even a successful but older reconciliation must not replace the SSE state.
      await act(async () => read.resolve(jsonResponse(retriedJob)));
      expect(screen.getByText(status === "downloading" ? "Downloading" : status === "completed" ? "Completed" : "Failed")).toBeInTheDocument();
      expect(screen.queryByText("Queued")).not.toBeInTheDocument();
      expect(screen.queryByText("Retry response lost")).not.toBeInTheDocument();
      if (status === "failed") expect(screen.getByText("The new attempt failed.")).toBeInTheDocument();
      expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(1);
    });
  });

  it("keeps newer SSE state when reconciliation returns the old failure", async () => {
    const read = deferred<Response>();
    retryFlowHandler(() => Promise.reject(new TypeError("network")), () => read.promise);
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText(/Could not retry the download/);
    act(() => FakeEventSource.current?.emit("job.completed", {
      ...retriedJob, status: "completed", updated_at: "2026-09-28T12:00:05Z",
    }));
    await act(async () => read.resolve(jsonResponse(failedRetryJob)));
    expect(screen.getByText("Completed")).toBeInTheDocument();
    expect(screen.queryByText(/Could not retry the download/)).not.toBeInTheDocument();
  });

  it("does not reinstate the mutation alarm when GET fails after newer SSE", async () => {
    const read = deferred<Response>();
    retryFlowHandler(() => Promise.reject(new TypeError("network")), () => read.promise);
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText(/Could not retry the download/);
    act(() => FakeEventSource.current?.emit("job.updated", retriedJob));
    await act(async () => read.resolve(jsonResponse({ error: { message: "GET failed" } }, 503)));
    expect(screen.getByText("Queued")).toBeInTheDocument();
    expect(screen.queryByText(/Could not retry the download|GET failed/)).not.toBeInTheDocument();
  });

  it.each(["switch", "unmount"])("ignores delayed reconciliation after job %s", async (action) => {
    const read = deferred<Response>();
    let creates = 0;
    const fetchMock = retryFlowHandler(() => Promise.reject(new TypeError("network")), () => read.promise,
      () => ++creates === 1 ? queuedJob : { ...queuedJob, id: "job-2", title: "Another job" });
    const view = render(<App />);
    const user = userEvent.setup();
    await createQueuedJob(user);
    act(() => FakeEventSource.current?.emit("job.failed", failedRetryJob));
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText(/Could not retry the download/);
    if (action === "unmount") view.unmount();
    else {
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Another job");
    }
    const callCount = fetchMock.mock.calls.length;
    await act(async () => read.resolve(jsonResponse({ ...retriedJob, status: "completed", updated_at: "2026-09-28T12:00:05Z" })));
    expect(fetchMock.mock.calls).toHaveLength(callCount);
    if (action === "switch") {
      expect(screen.getByText("Another job")).toBeInTheDocument();
      expect(screen.getByText("Queued")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
      expect(screen.queryByText(/Completed|Could not retry the download/)).not.toBeInTheDocument();
    }
  });

  it.each(["success", "failure"])("ignores old retry %s callbacks when tracking another job", async (outcome) => {
    const pending = deferred<Response>();
    let creates = 0;
    retryFlowHandler(() => pending.promise, undefined, () => ++creates === 1 ? queuedJob : { ...queuedJob, id: "job-2", title: "Another job" });
    const user = await showRetryableFailure();
    const oldSource = FakeEventSource.current;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await user.click(screen.getByRole("button", { name: "Download" }));
    await screen.findByText("Another job");
    await act(async () => pending.resolve(outcome === "success" ? jsonResponse(retriedJob) : jsonResponse({ error: { message: "Old retry error" } }, 409)));
    act(() => oldSource?.emit("job.failed", failedRetryJob));
    expect(screen.getByText("Another job")).toBeInTheDocument();
    expect(screen.getByText("Queued")).toBeInTheDocument();
    expect(screen.queryByText("Old retry error")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retrying…" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
  });

  it("rejects an old in-flight polling response after retry starts", async () => {
    const poll = deferred<Response>();
    const fetchMock = retryFlowHandler(() => Promise.resolve(jsonResponse(retriedJob)), () => poll.promise);
    const { user } = await renderNewDownload();
    await createQueuedJob(user);
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/jobs/job-1")).toBe(true), { timeout: 3000 });
    act(() => FakeEventSource.current?.emit("job.failed", failedRetryJob));
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Queued");
    await act(async () => poll.resolve(jsonResponse(failedRetryJob)));
    expect(screen.getByText("Queued")).toBeInTheDocument();
    expect(screen.queryByText("Failed")).not.toBeInTheDocument();
  });

  it("blocks Cancel while retry is pending despite active SSE, then allows explicit cancellation", async () => {
    const pending = deferred<Response>();
    const fetchMock = retryFlowHandler(() => pending.promise, undefined, undefined,
      () => Promise.resolve(jsonResponse({ ...retriedJob, status: "cancelled", updated_at: "2026-09-28T12:00:05Z" })));
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    act(() => FakeEventSource.current?.emit("job.updated", {
      ...retriedJob, status: "downloading", updated_at: "2026-09-28T12:00:04Z",
    }));
    expect(screen.getByText("Downloading")).toBeInTheDocument();
    const cancel = screen.getByRole<HTMLButtonElement>("button", { name: "Cancel" });
    expect(cancel).toBeDisabled();
    await user.click(cancel);
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/cancel"))).toHaveLength(0);
    // Exercise the handler guard independently of the disabled UI.
    act(() => {
      cancel.disabled = false;
      cancel.click();
      cancel.click();
    });
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/cancel"))).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Cancelling…" })).not.toBeInTheDocument();
    await act(async () => pending.resolve(jsonResponse(retriedJob)));
    expect(screen.getByText("Downloading")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await screen.findByText("Download cancelled.");
    const cancelCalls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/cancel"));
    expect(cancelCalls).toHaveLength(1);
    expect(cancelCalls[0]?.[0]).toBe("/api/v1/jobs/job-1/cancel");
    expect(cancelCalls[0]?.[1]?.method).toBe("POST");
  });

  it.each(["success", "error"])("blocks Retry until pending cancel %s settles, then enables Cancel on the retried job", async (outcome) => {
    const pending = deferred<Response>();
    const fetchMock = retryFlowHandler(() => Promise.resolve(jsonResponse(retriedJob)), undefined, undefined,
      () => pending.promise);
    const { user } = await renderNewDownload();
    await createQueuedJob(user);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Cancelling…" })).toBeDisabled();
    act(() => FakeEventSource.current?.emit("job.failed", failedRetryJob));
    const retry = screen.getByRole<HTMLButtonElement>("button", { name: "Retry" });
    expect(retry).toBeDisabled();
    await user.click(retry);
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(0);
    // Bypass the DOM disable to exercise the synchronous handler guard too:
    // racing events must not mutate tracking generation or start a retry.
    act(() => {
      retry.disabled = false;
      retry.click();
      retry.click();
    });
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(0);
    await act(async () => pending.resolve(outcome === "success"
      ? jsonResponse(failedRetryJob)
      : jsonResponse({ error: { message: "Cancel failed", code: "cancel_failed", retryable: false } }, 409)));
    expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Queued");
    const retryCalls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"));
    expect(retryCalls).toHaveLength(1);
    expect(retryCalls[0]?.[0]).toBe("/api/v1/jobs/job-1/retry");
    expect(retryCalls[0]?.[1]?.method).toBe("POST");
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    act(() => FakeEventSource.current?.emit("job.updated", {
      ...retriedJob, status: "downloading", updated_at: "2026-09-28T12:00:04Z",
    }));
    expect(screen.getByText("Downloading")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Cancelling…" })).not.toBeInTheDocument();
  });

  it("does not let a stale cancel callback contaminate the next tracked job", async () => {
    const pending = deferred<Response>();
    let creates = 0;
    retryFlowHandler(() => Promise.resolve(jsonResponse(retriedJob)), undefined,
      () => ++creates === 1 ? queuedJob : { ...queuedJob, id: "job-2", title: "Another job" },
      () => pending.promise);
    const user = await showRetryableFailure();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Queued");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Cancelling…" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Download" }));
    await screen.findByText("Another job");
    await act(async () => pending.resolve(jsonResponse({ ...retriedJob, status: "cancelled", updated_at: "2026-09-28T12:00:05Z" })));
    expect(screen.getByText("Queued")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(screen.queryByText("Download cancelled.")).not.toBeInTheDocument();
  });

  it("ignores a pending retry response after unmount without starting reconciliation", async () => {
    const pending = deferred<Response>();
    const fetchMock = retryFlowHandler(() => pending.promise);
    const view = render(<App />);
    const user = userEvent.setup();
    await createQueuedJob(user);
    act(() => FakeEventSource.current?.emit("job.failed", failedRetryJob));
    await user.click(screen.getByRole("button", { name: "Retry" }));
    view.unmount();
    const callCount = fetchMock.mock.calls.length;
    await act(async () => pending.resolve(jsonResponse({ error: { message: "Too late" } }, 409)));
    expect(fetchMock.mock.calls).toHaveLength(callCount);
  });

  it("renders the analyze form with only a URL field and Analyze, no platform control", async () => {
    okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
    await renderNewDownload();

    expect(screen.getByLabelText("URL")).toBeInTheDocument();
    expect(screen.queryByLabelText("Platform")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Analyze" })).toBeDisabled();
    expect(await screen.findByText("Backend online")).toBeInTheDocument();
  });

  it("names the form with its Add Media panel heading", async () => {
    okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
    await renderNewDownload();

    expect(screen.getByRole("heading", { name: "Add Media" })).toBeInTheDocument();
    // The form is programmatically bound to the heading via its accessible name.
    expect(screen.getByRole("form", { name: "Add Media" })).toBeInTheDocument();
  });

  it("sends the analyze request with auto platform and renders the result", async () => {
    const fetchMock = okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, "https://www.youtube.com/watch?v=abc123");
    await screen.findByText("Test Video");

    const analysisCall = fetchMock.mock.calls.find(([url]) => url === "/api/v1/analysis");
    expect(analysisCall).toBeDefined();
    const [, init] = analysisCall as [string, RequestInit];
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual<AnalyzeRequest>({
      url: "https://www.youtube.com/watch?v=abc123",
      platform_hint: null,
    });

    expect(screen.getByText("YouTube", { selector: ".badge-platform" })).toBeInTheDocument();
    expect(screen.getByText("Test Channel")).toBeInTheDocument();
    expect(screen.getByText("3:25")).toBeInTheDocument();
    expect(screen.getByText("Best Available")).toBeInTheDocument();
    // Only the selected kind's sources are shown: Video by default here.
    expect(screen.queryByText(/~160 kbps/)).not.toBeInTheDocument();
    await chooseMode(user, "Audio");
    expect(audioSource()).toHaveTextContent("Opus · ~160 kbps");
    expect(screen.queryByText("Best Available")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download" })).toBeEnabled();
  });

  it.each([
    ["youtube", "YouTube", youtubeIcon],
    ["youtube_music", "YouTube Music", youtubeMusicIcon],
    ["soundcloud", "SoundCloud", soundcloudIcon],
    ["bandcamp", "Bandcamp", bandcampIcon],
    ["vimeo", "Vimeo", vimeoIcon],
    ["twitch", "Twitch", twitchIcon],
    ["tiktok", "TikTok", tiktokIcon],
    ["instagram", "Instagram", instagramIcon],
    ["twitter", "X / Twitter", xIcon],
    ["reddit", "Reddit", redditIcon],
  ])("shows a decorative local icon beside the %s label", async (platform, label, expectedSrc) => {
    okHealthHandler(() =>
      Promise.resolve(
        jsonResponse({ ...singleResult, detected_platform: platform, detected_platform_label: label }),
      ),
    );
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, singleResult.original_url);
    await screen.findByText("Test Video");

    const badge = screen.getByText(label, { selector: ".badge-platform" });
    const icon = badge.querySelector("img.platform-icon");
    expect(icon).not.toBeNull();
    expect(icon).toHaveAttribute("alt", "");
    expect(icon).toHaveAttribute("aria-hidden", "true");
    // Strict match against the exact static asset import, independent of
    // the production platform -> icon mapping.
    expect(icon?.getAttribute("src")).toBe(expectedSrc);
    // The text label stays the semantic carrier.
    expect(badge).toHaveTextContent(label);
  });

  it.each([
    ["other", "Other"],
    ["toString", "Unrecognized Source"],
  ])("keeps the %s platform text only", async (platform, label) => {
    okHealthHandler(() =>
      Promise.resolve(
        jsonResponse({ ...singleResult, detected_platform: platform, detected_platform_label: label }),
      ),
    );
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, singleResult.original_url);
    await screen.findByText("Test Video");

    const badge = screen.getByText(label, { selector: ".badge-platform" });
    expect(badge.querySelector("img")).toBeNull();
  });

  it("organizes the result into a Media Preview and a Format & Destination panel", async () => {
    okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, singleResult.original_url);
    await screen.findByText("Test Video");

    // Sequential plates continue the Add Media panel (01) and stay decorative.
    expect(screen.getByText("02")).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByText("03")).toHaveAttribute("aria-hidden", "true");

    const preview = screen.getByRole("region", { name: "Media Preview" });
    expect(
      within(preview).getByRole("heading", { name: "Test Video", level: 3 }),
    ).toBeInTheDocument();
    expect(
      within(preview).getByText("YouTube", { selector: ".badge-platform" }),
    ).toBeInTheDocument();
    expect(within(preview).getByText("Single item")).toBeInTheDocument();
    expect(within(preview).getByText("Test Channel")).toBeInTheDocument();
    // Media Preview only describes the media; no selection controls or
    // download action live there.
    expect(within(preview).queryByRole("radio")).not.toBeInTheDocument();
    expect(within(preview).queryByRole("button")).not.toBeInTheDocument();

    const selection = screen.getByRole("region", { name: "Format & Destination" });
    // The Audio / Video mode leads the panel; only the selected kind's
    // sources follow it.
    const modeGroup = within(selection).getByRole("group", { name: "Audio / Video" });
    expect(
      modeGroup.compareDocumentPosition(
        within(selection).getByRole("heading", { name: "Video formats" }),
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(modeGroup).getByRole("radio", { name: "Video" })).toBeChecked();
    expect(
      within(selection).getByRole("heading", { name: "Video formats" }),
    ).toBeInTheDocument();
    expect(
      within(selection).queryByRole("heading", { name: "Audio source" }),
    ).not.toBeInTheDocument();
    expect(within(selection).getByRole("group", { name: "Save to" })).toBeInTheDocument();

    // Preserved selection semantics: first format selected by default,
    // App Library is the default destination; without a readable settings
    // snapshot no Plex destination is selectable; Download is enabled.
    expect(within(selection).getByRole("radio", { name: /Best Available/ })).toBeChecked();
    expect(within(selection).getByRole("radio", { name: "App Library" })).toBeChecked();
    expect(within(selection).getByRole("radio", { name: "Plex Music" })).toBeDisabled();
    expect(within(selection).getByRole("radio", { name: "Plex Videos" })).toBeDisabled();
    const download = within(selection).getByRole("button", { name: "Download" });
    expect(download).toBeEnabled();
  });

  it("shows a loading state while analyzing", async () => {
    const pending = deferred<Response>();
    okHealthHandler(() => pending.promise);
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, "https://www.youtube.com/watch?v=abc123");

    expect(screen.getByRole("button", { name: "Analyzing…" })).toBeDisabled();
    pending.resolve(jsonResponse(singleResult));
    await screen.findByText("Test Video");
  });

  it("shows a user-friendly error state", async () => {
    okHealthHandler(() =>
      Promise.resolve(
        jsonResponse(
          {
            error: {
              code: "unsupported_url",
              message: "This URL is not supported. The site may not be supported by yt-dlp.",
              retryable: false,
              analysis_id: null,
            },
          },
          422,
        ),
      ),
    );
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, "https://example.com/nope");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "This URL is not supported. The site may not be supported by yt-dlp.",
    );
  });

  it("renders a collection result with a preview list", async () => {
    okHealthHandler(() => Promise.resolve(jsonResponse(collectionResult)));
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, "https://soundcloud.com/artist/sets/test-album");
    await screen.findByText("Test Album");

    expect(screen.getByText("SoundCloud", { selector: ".badge-platform" })).toBeInTheDocument();
    expect(screen.getByText("Playlist")).toBeInTheDocument();
    expect(screen.getByText("8 items")).toBeInTheDocument();
    expect(screen.getByText("Track One")).toBeInTheDocument();
    expect(screen.getByText("Track Two")).toBeInTheDocument();
    expect(screen.getByText("Only a preview is shown.")).toBeInTheDocument();
    // A legacy stored preview is never promoted to choices: it stays
    // read-only and asks for a re-analysis instead of synthesizing ids.
    expect(
      screen.getByText(/This analysis predates selectable items/),
    ).toBeInTheDocument();

    // The collection preview stays read-only: items are plain list rows in
    // the Media Preview panel, never selectable variants.
    const preview = screen.getByRole("region", { name: "Media Preview" });
    const itemList = within(preview).getByRole("list");
    expect(within(itemList).getAllByRole("listitem")).toHaveLength(2);
    expect(within(itemList).queryByRole("radio")).not.toBeInTheDocument();
    expect(within(itemList).queryByRole("checkbox")).not.toBeInTheDocument();

    // With no source-derived formats there is no selectable variant, so the
    // download action stays disabled (existing behaviour).
    expect(screen.getByRole("button", { name: "Download" })).toBeDisabled();
  });

  describe("URL Paste button", () => {
    const pasteButton = () => screen.queryByRole("button", { name: "Paste" });
    const pasted = "https://soundcloud.com/artist/sets/test-album";

    it("is hidden at first and by Tab focus, and opens only on click for an empty or filled field", async () => {
      okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(() => Promise.resolve(pasted));
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      expect(pasteButton()).not.toBeInTheDocument();
      await user.tab();
      await user.tab();
      await user.tab({ shift: true });
      expect(pasteButton()).not.toBeInTheDocument();
      input.focus();
      expect(input).toHaveFocus();
      expect(pasteButton()).not.toBeInTheDocument();

      await user.click(input); // empty
      expect(pasteButton()).toBeInTheDocument();
      expect(pasteButton()).toHaveAttribute("type", "button");

      await user.click(document.body);
      expect(pasteButton()).not.toBeInTheDocument();
      await user.type(input, "https://example.com/a");
      await user.tab();
      await user.click(input); // filled
      expect(pasteButton()).toBeInTheDocument();
    });

    it("replaces the existing URL with the clipboard text without analyzing", async () => {
      const fetchMock = okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      const readText = vi.fn(() => Promise.resolve(`  ${pasted}\n`));
      stubClipboard(readText);
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.type(input, "https://old.example/x");
      await user.click(input);
      expect(readText).not.toHaveBeenCalled(); // click alone never reads
      await user.click(pasteButton()!);
      expect(readText).toHaveBeenCalledTimes(1);
      expect(input).toHaveValue(pasted);
      expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/analysis")).toBe(false);
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
      expect(screen.getByRole("button", { name: "Analyze" })).toBeEnabled();

      // Fills an empty field too.
      await user.clear(input);
      await user.click(input);
      await user.click(pasteButton()!);
      expect(input).toHaveValue(pasted);
    });

    it("keeps the button while focus moves input -> button by keyboard, works with Enter, and hides after leaving", async () => {
      okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(() => Promise.resolve(pasted)); // after setup(): it installs its own stub
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.click(input);
      await user.tab();
      expect(pasteButton()).toHaveFocus();
      await user.keyboard("{Enter}");
      await waitFor(() => expect(input).toHaveValue(pasted));
      expect(pasteButton()).toBeInTheDocument();

      await user.tab(); // to Analyze: outside the group
      expect(pasteButton()).not.toBeInTheDocument();
    });

    it.each([
      ["denied", () => Promise.reject(new DOMException("denied", "NotAllowedError"))],
      ["unavailable", undefined],
    ] as const)("keeps the current URL and shows guidance when the clipboard is %s", async (_kind, readText) => {
      const fetchMock = okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(readText);
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.type(input, "https://keep.example/v");
      await user.click(input);
      await user.click(pasteButton()!);
      expect(input).toHaveValue("https://keep.example/v");
      const hint = await screen.findByRole("status");
      expect(hint).toHaveTextContent(/Ctrl\+V/);
      expect(input).toHaveAccessibleDescription(hint.textContent ?? "");
      expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/analysis")).toBe(false);

      // Leaving the group hides Paste but keeps value and guidance.
      await user.tab();
      await user.tab();
      expect(pasteButton()).not.toBeInTheDocument();
      expect(screen.getByRole("status")).toBe(hint);
      expect(input).toHaveValue("https://keep.example/v");
    });

    it("keeps guidance while Analyze is pressed, then sends one request and clears it", async () => {
      const fetchMock = okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(() => Promise.reject(new DOMException("denied", "NotAllowedError")));
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.type(input, singleResult.original_url);
      await user.click(input);
      await user.click(pasteButton()!);
      await screen.findByRole("status");

      const analyze = screen.getByRole("button", { name: "Analyze" });
      await user.pointer({ keys: "[MouseLeft>]", target: analyze });
      expect(pasteButton()).not.toBeInTheDocument();
      expect(screen.getByRole("status")).toBeInTheDocument();
      expect(input).toHaveValue(singleResult.original_url);
      expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/analysis")).toBe(false);

      await user.pointer({ keys: "[/MouseLeft]", target: analyze });
      await screen.findByText("Test Video");
      const bodies = fetchMock.mock.calls
        .filter(([url]) => url === "/api/v1/analysis")
        .map(([, init]) => JSON.parse(String(init?.body)) as AnalyzeRequest);
      expect(bodies).toEqual<AnalyzeRequest[]>([{ url: singleResult.original_url, platform_hint: null }]);
      expect(screen.queryByText(/Ctrl\+V/)).not.toBeInTheDocument();
    });

    it("clears guidance when the URL really changes", async () => {
      okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(undefined);
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.click(input);
      await user.click(pasteButton()!);
      await screen.findByRole("status");
      await user.type(input, "h");
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
      expect(input).not.toHaveAttribute("aria-describedby");
    });

    it("analyzes the pasted URL only after Enter in the URL input", async () => {
      const fetchMock = okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(() => Promise.resolve(singleResult.original_url));
      const input = screen.getByLabelText<HTMLInputElement>("URL");
      const analysisCalls = () => fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis");

      await user.click(input);
      await user.click(pasteButton()!);
      await waitFor(() => expect(input).toHaveValue(singleResult.original_url));
      expect(analysisCalls()).toHaveLength(0);

      await user.keyboard("{Enter}");
      await screen.findByText("Test Video");
      expect(analysisCalls()).toHaveLength(1);
      expect(JSON.parse(String(analysisCalls()[0]?.[1]?.body))).toEqual<AnalyzeRequest>({
        url: singleResult.original_url,
        platform_hint: null,
      });
    });

    it("does not erase the current URL when the clipboard is empty", async () => {
      okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(() => Promise.resolve("   "));
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.type(input, "https://keep.example/v");
      await user.click(input);
      await user.click(pasteButton()!);
      expect(input).toHaveValue("https://keep.example/v");
    });

    it("ignores a late clipboard answer after the user typed", async () => {
      const pending = deferred<string>();
      okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      stubClipboard(() => pending.promise);
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.click(input);
      await user.click(pasteButton()!);
      await user.type(input, "https://typed.example/z");
      await act(async () => pending.resolve(pasted));
      expect(input).toHaveValue("https://typed.example/z");
    });

    it("keeps select-all on click and native paste working with the button visible", async () => {
      okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      await user.type(input, "not a url");
      await user.click(input);
      expect(pasteButton()).toBeInTheDocument();
      expect(input.selectionStart).toBe(0);
      expect(input.selectionEnd).toBe("not a url".length);
      await user.paste(pasted);
      expect(input).toHaveValue(pasted);
    });
  });

  describe("automatic platform detection", () => {
    const analysisBodies = (fetchMock: ReturnType<typeof stubFetch>) =>
      fetchMock.mock.calls
        .filter(([url]) => url === "/api/v1/analysis")
        .map(([, init]) => JSON.parse(String(init?.body)) as AnalyzeRequest);
    const soundcloudUrl = "https://soundcloud.com/artist/sets/test-album";
    const analysisCount = (fetchMock: ReturnType<typeof stubFetch>) =>
      analysisBodies(fetchMock).length;

    it("selects the whole non-empty URL on a single click and a paste replaces it without analyzing", async () => {
      const fetchMock = okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      const input = screen.getByLabelText<HTMLInputElement>("URL");

      // Empty field: nothing to select, nothing happens.
      await user.click(input);
      expect(input.selectionStart).toBe(input.selectionEnd);

      for (const text of [
        "https://www.youtube.com/watch?v=abc123",
        "https://www.youtube.com/wa",
        "not a url",
      ]) {
        await user.clear(input);
        await user.type(input, text);
        // Move away and click once again into the filled field.
        await user.tab();
        await user.click(input);
        expect(input.selectionStart).toBe(0);
        expect(input.selectionEnd).toBe(text.length);
      }

      // Clicking the already filled, focused field selects it again.
      await user.click(input);
      expect(input.selectionStart).toBe(0);
      expect(input.selectionEnd).toBe("not a url".length);

      await user.paste(soundcloudUrl);
      expect(input).toHaveValue(soundcloudUrl);
      expect(analysisCount(fetchMock)).toBe(0);
      expect(screen.getByRole("button", { name: "Analyze" })).toBeEnabled();
    });

    it("sends nothing before the explicit Analyze action", async () => {
      const fetchMock = okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
      const { user } = await renderNewDownload();
      const input = screen.getByLabelText("URL");

      await user.click(input);
      await user.paste(singleResult.original_url);
      await user.click(input);
      expect(analysisCount(fetchMock)).toBe(0);
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);

      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await screen.findByText("Test Video");
      expect(analysisBodies(fetchMock)).toEqual<AnalyzeRequest[]>([
        { url: singleResult.original_url, platform_hint: null },
      ]);
    });

    it("has no mismatch correction even when the backend reports one", async () => {
      okHealthHandler(() =>
        Promise.resolve(
          jsonResponse({ ...singleResult, platform_hint: "soundcloud", platform_mismatch: true }),
        ),
      );
      const { user } = await renderNewDownload();

      await fillAndSubmit(user, singleResult.original_url);
      await screen.findByText("Test Video");

      expect(screen.queryByRole("status")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Use / })).not.toBeInTheDocument();
      expect(screen.queryByLabelText("Platform")).not.toBeInTheDocument();
    });

    it("sends a null hint for consecutive different sources and shows the matching badge", async () => {
      let call = 0;
      const fetchMock = okHealthHandler(() =>
        Promise.resolve(
          jsonResponse(
            call++ === 0
              ? singleResult
              : { ...collectionResult, original_url: soundcloudUrl },
          ),
        ),
      );
      const { user } = await renderNewDownload();

      await fillAndSubmit(user, singleResult.original_url);
      await screen.findByText("Test Video");
      expect(screen.getByText("YouTube", { selector: ".badge-platform" })).toBeInTheDocument();

      await user.click(screen.getByLabelText("URL"));
      await user.paste(soundcloudUrl);
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await screen.findByText("Test Album");
      expect(screen.getByLabelText("URL")).toHaveValue(soundcloudUrl);
      expect(screen.getByText("SoundCloud", { selector: ".badge-platform" })).toBeInTheDocument();
      expect(screen.queryByText("YouTube", { selector: ".badge-platform" })).not.toBeInTheDocument();

      expect(analysisBodies(fetchMock)).toEqual<AnalyzeRequest[]>([
        { url: singleResult.original_url, platform_hint: null },
        { url: soundcloudUrl, platform_hint: null },
      ]);
    });

    it("keeps a failed analysis visible with its message and a null hint", async () => {
      const fetchMock = okHealthHandler(() =>
        Promise.resolve(
          jsonResponse(
            { error: { code: "unsupported_url", message: "Not supported.", retryable: false, analysis_id: null } },
            422,
          ),
        ),
      );
      const { user } = await renderNewDownload();

      await fillAndSubmit(user, "https://example.com/nope");
      expect(await screen.findByRole("alert")).toHaveTextContent("Not supported.");
      expect(screen.getByLabelText("URL")).toHaveValue("https://example.com/nope");
      expect(analysisBodies(fetchMock)).toEqual<AnalyzeRequest[]>([
        { url: "https://example.com/nope", platform_hint: null },
      ]);
    });
  });

  it("shows concise application-level video choices without stream details", async () => {
    okHealthHandler(() => Promise.resolve(jsonResponse(singleResult)));
    const { user } = await renderNewDownload();

    await fillAndSubmit(user, singleResult.original_url);
    await screen.findByText("Test Video");

    const selection = screen.getByRole("region", { name: "Format & Destination" });
    // Skip the leading Audio / Video mode radios.
    const videoGroup = within(selection).getAllByRole("radio").slice(2, 5);
    // Best Available first, then short-edge ceilings the source supports,
    // highest to lowest; no sizes or raw label text in the rows.
    expect(videoGroup.map((radio) => radio.closest("label")?.textContent)).toEqual([
      "Best Available",
      "Up to 1080p",
      "Up to 720p",
    ]);
    // Secondary file size per concrete row (Best and Up to 1080p share a format).
    expect(within(selection).getAllByText("90.6 MiB")).toHaveLength(2);
    expect(within(selection).getAllByText("28.6 MiB")).toHaveLength(1);
    // Low-level stream details never reach the primary video list.
    for (const radio of videoGroup) {
      const text = radio.closest("label")?.textContent ?? "";
      expect(text).not.toMatch(/video only|video \+ audio/);
      expect(text).not.toMatch(/\b(h264|vp9|av1)\b/i);
      expect(text).not.toMatch(/\b(MP4|WEBM|MKV)\b/);
      expect(text).not.toMatch(/fps/);
    }
    expect(within(selection).queryByText("video only")).not.toBeInTheDocument();
  });

  it("selects a variant and creates a job with the normalized variant id", async () => {
    const fetchMock = jobFlowHandler();
    const { user } = await renderNewDownload();

    await analyzeSingleResult(user);
    const bestVariant = screen.getByRole("radio", { name: /Best Available/ });
    const resolutionVariant = screen.getByRole("radio", { name: "Up to 720p" });
    // The first offered format (Best Available) is the default selection.
    expect(bestVariant).toBeChecked();

    await user.click(resolutionVariant);
    expect(resolutionVariant).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Download" }));
    expect(await screen.findByText("Queued")).toBeInTheDocument();

    const jobCall = fetchMock.mock.calls.find(
      ([url, init]) => url === "/api/v1/jobs" && init?.method === "POST",
    );
    expect(jobCall).toBeDefined();
    expect(JSON.parse(String(jobCall?.[1]?.body))).toEqual({
      analysis_id: singleResult.analysis_id,
      variant_id: "video-720",
      output_profile: "original",
      destination: "app_library",
    });
  });

  it.each([
    ["app_library", "App Library", "video/Test Video.mp4"],
    ["plex_music", "Plex Music", "Test Video.webm"],
    ["plex_video", "Plex Videos", "Test Video.mp4"],
  ])("reports completion with the job's real %s destination and final path", async (destination, label, finalPath) => {
    jobFlowHandler();
    const { user } = await renderNewDownload();
    await createQueuedJob(user);

    act(() => FakeEventSource.current?.emit("job.completed", {
      ...queuedJob, destination, status: "completed", final_path: finalPath,
      updated_at: "2026-09-28T12:00:05Z",
    }));

    const result = await screen.findByText(`Saved to ${label} — ${finalPath}`);
    expect(result).toHaveAttribute("role", "status");
    if (destination !== "app_library") {
      expect(screen.queryByText(/Saved to App Library/)).not.toBeInTheDocument();
    }
  });

  it("reports completion without a final path suffix when none is known", async () => {
    jobFlowHandler();
    const { user } = await renderNewDownload();
    await createQueuedJob(user);

    act(() => FakeEventSource.current?.emit("job.completed", {
      ...queuedJob, destination: "plex_music", status: "completed", final_path: null,
      updated_at: "2026-09-28T12:00:05Z",
    }));

    expect(await screen.findByText("Saved to Plex Music")).toBeInTheDocument();
  });

  describe("Plex destinations", () => {
    const AUDIO_SUMMARY = "Opus · ~160 kbps";

    function settingsFor(music: boolean, video: boolean) {
      return {
        max_concurrent_jobs: 2,
        default_destination: "app_library",
        conflict_policy: "skip",
        destinations: [
          { target: "app_library", configured: true, selectable: true, display_path: null },
          { target: "plex_music", configured: true, selectable: music, display_path: null },
          { target: "plex_video", configured: true, selectable: video, display_path: null },
        ],
        startup_storage_check: { status: "completed", results: [] },
      };
    }

    function plexHandler(music = true, video = true) {
      stubEventSource();
      return stubFetch((url, init) => {
        if (url === "/api/v1/health") {
          return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        }
        if (url === "/api/v1/settings") return Promise.resolve(jsonResponse(settingsFor(music, video)));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(singleResult));
        if (url === "/api/v1/jobs" && init?.method === "POST") {
          return Promise.resolve(jsonResponse(queuedJob));
        }
        if (url.endsWith("/activity")) return Promise.resolve(jsonResponse({ events: [] }));
        return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
      });
    }

    function postedDestination(fetchMock: ReturnType<typeof stubFetch>) {
      const call = fetchMock.mock.calls.find(
        ([url, init]) => url === "/api/v1/jobs" && init?.method === "POST",
      );
      return JSON.parse(String(call?.[1]?.body)).destination;
    }

    const saveTo = () => screen.getByRole("group", { name: "Save to" });
    const radio = (name: string) => within(saveTo()).getByRole("radio", { name });

    it("offers only the Plex destination that fits the media kind and posts it", async () => {
      const fetchMock = plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      // Video default: Plex Videos fits, Plex Music does not.
      await waitFor(() => expect(radio("Plex Videos")).toBeEnabled());
      expect(radio("App Library")).toBeChecked();
      expect(radio("Plex Music")).toBeDisabled();
      expect(radio("Plex Music")).toHaveAccessibleDescription("Audio only");
      expect(radio("Plex Videos")).toHaveAccessibleDescription("Video only");

      await chooseMode(user, "Audio");
      expect(audioSource()).toHaveTextContent(AUDIO_SUMMARY);
      expect(radio("Plex Music")).toBeEnabled();
      expect(radio("Plex Videos")).toBeDisabled();
      await user.click(radio("Plex Music"));
      expect(radio("Plex Music")).toBeChecked();

      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(await screen.findByText("Queued")).toBeInTheDocument();
      expect(postedDestination(fetchMock)).toBe("plex_music");
    });

    it("posts Plex Videos for a video variant", async () => {
      const fetchMock = plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await waitFor(() => expect(radio("Plex Videos")).toBeEnabled());
      await user.click(radio("Plex Videos"));
      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(await screen.findByText("Queued")).toBeInTheDocument();
      expect(postedDestination(fetchMock)).toBe("plex_video");
    });

    it("returns to App Library when the media kind changes and does not restore Plex", async () => {
      const fetchMock = plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await chooseMode(user, "Audio");
      await waitFor(() => expect(radio("Plex Music")).toBeEnabled());
      await user.click(radio("Plex Music"));
      expect(radio("Plex Music")).toBeChecked();

      // Audio -> video: the Plex Music choice no longer fits.
      await chooseMode(user, "Video");
      expect(radio("App Library")).toBeChecked();
      expect(radio("Plex Music")).toBeDisabled();
      // Back to audio: the dropped choice never comes back.
      await chooseMode(user, "Audio");
      expect(radio("App Library")).toBeChecked();
      expect(radio("Plex Music")).not.toBeChecked();

      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(await screen.findByText("Queued")).toBeInTheDocument();
      expect(postedDestination(fetchMock)).toBe("app_library");
    });

    it("returns to App Library on a new analysis of the same draft", async () => {
      plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await waitFor(() => expect(radio("Plex Videos")).toBeEnabled());
      await user.click(radio("Plex Videos"));
      expect(radio("Plex Videos")).toBeChecked();

      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() => expect(radio("App Library")).toBeChecked());
      expect(radio("Plex Videos")).not.toBeChecked();
    });

    const COPY = "Keep a copy in App Library";
    const copyBox = () => within(saveTo()).getByRole("checkbox", { name: COPY });
    const noCopyBox = () =>
      expect(within(saveTo()).queryByRole("checkbox", { name: COPY })).not.toBeInTheDocument();
    const postedBody = (fetchMock: ReturnType<typeof stubFetch>) => {
      const call = fetchMock.mock.calls.find(
        ([url, init]) => url === "/api/v1/jobs" && init?.method === "POST",
      );
      return JSON.parse(String(call?.[1]?.body)) as Record<string, unknown>;
    };

    it("shows the library copy checkbox only for a Plex selection, unchecked", async () => {
      plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await waitFor(() => expect(radio("Plex Videos")).toBeEnabled());
      noCopyBox();

      await user.click(radio("Plex Videos"));
      expect(copyBox()).not.toBeChecked();
      expect(copyBox()).toBeEnabled();
      await user.click(radio("App Library"));
      noCopyBox();

      await chooseMode(user, "Audio");
      await user.click(radio("Plex Music"));
      expect(copyBox()).not.toBeChecked();
    });

    it("hides the checkbox when Plex is unavailable", async () => {
      plexHandler(false, false);
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await waitFor(() => expect(radio("Plex Videos")).toBeDisabled());
      noCopyBox();
    });

    it("posts library_copy true only when checked and omits it otherwise", async () => {
      const fetchMock = plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await waitFor(() => expect(radio("Plex Videos")).toBeEnabled());
      await user.click(radio("Plex Videos"));
      await user.click(copyBox());
      expect(copyBox()).toBeChecked();
      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(await screen.findByText("Queued")).toBeInTheDocument();
      expect(postedBody(fetchMock).library_copy).toBe(true);
      expect(postedBody(fetchMock).destination).toBe("plex_video");
    });

    it("omits library_copy when unchecked", async () => {
      const fetchMock = plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await waitFor(() => expect(radio("Plex Videos")).toBeEnabled());
      await user.click(radio("Plex Videos"));
      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(await screen.findByText("Queued")).toBeInTheDocument();
      expect(postedBody(fetchMock)).not.toHaveProperty("library_copy");
    });

    it("never offers or posts the album folder option for a single Plex Music track", async () => {
      const fetchMock = plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await chooseMode(user, "Audio");
      await waitFor(() => expect(radio("Plex Music")).toBeEnabled());
      await user.click(radio("Plex Music"));
      expect(
        within(saveTo()).queryByRole("checkbox", {
          name: "Save selected tracks to one album folder",
        }),
      ).not.toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(await screen.findByText("Queued")).toBeInTheDocument();
      expect(postedBody(fetchMock).destination).toBe("plex_music");
      expect(postedBody(fetchMock)).not.toHaveProperty("group_album_folder");
    });

    it("clears the opt-in on App Library, re-selecting Plex, kind change and new analysis", async () => {
      plexHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await waitFor(() => expect(radio("Plex Videos")).toBeEnabled());

      await user.click(radio("Plex Videos"));
      await user.click(copyBox());
      await user.click(radio("App Library"));
      await user.click(radio("Plex Videos"));
      expect(copyBox()).not.toBeChecked();

      await user.click(copyBox());
      await chooseMode(user, "Audio");
      await user.click(radio("Plex Music"));
      expect(copyBox()).not.toBeChecked();

      await user.click(copyBox());
      await chooseMode(user, "Video");
      await user.click(radio("Plex Videos"));
      expect(copyBox()).not.toBeChecked();

      await user.click(copyBox());
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() => expect(radio("App Library")).toBeChecked());
      noCopyBox();
      await user.click(radio("Plex Videos"));
      expect(copyBox()).not.toBeChecked();
    });

    it("keeps a Plex destination that is not selectable on the server unavailable", async () => {
      plexHandler(false, false);
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      await chooseMode(user, "Audio");

      await waitFor(() =>
        expect(radio("Plex Music")).toHaveAccessibleDescription("Not available — see Settings"),
      );
      expect(radio("Plex Music")).toBeDisabled();
      expect(radio("Plex Videos")).toBeDisabled();
      expect(radio("App Library")).toBeChecked();
    });
  });

  describe("single video quality ceilings", () => {
    const base = singleResult.formats[0];
    const video = (
      variantId: string,
      width: number | null,
      height: number | null,
      label: string | null = null,
    ): NormalizedAnalysis["formats"][number] => ({
      ...base,
      variant_id: variantId,
      format_id: variantId,
      label,
      resolution_label: label,
      width,
      height,
    });
    const resultWith = (
      ...formats: NormalizedAnalysis["formats"]
    ): NormalizedAnalysis => ({ ...singleResult, formats });
    const flow = (result: NormalizedAnalysis) => {
      stubEventSource();
      return stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(result));
        if (url === "/api/v1/jobs" && init?.method === "POST") return Promise.resolve(jsonResponse(queuedJob));
        return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
      });
    };
    const analyzeWith = async (result: NormalizedAnalysis) => {
      const fetchMock = flow(result);
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      return { fetchMock, user };
    };
    const videoRows = () =>
      within(screen.getByRole("group", { name: "Video formats" }))
        .getAllByRole("radio")
        .map((radio) => radio.closest("label")?.textContent);
    const quality = (name: string) =>
      within(screen.getByRole("group", { name: "Video formats" })).getByRole("radio", { name });
    const postedBodies = (fetchMock: ReturnType<typeof stubFetch>) =>
      fetchMock.mock.calls
        .filter(([url, init]) => url === "/api/v1/jobs" && init?.method === "POST")
        .map(([, init]) => JSON.parse(String(init?.body)) as Record<string, unknown>);

    it("uses the short edge of a vertical source and posts the matching concrete variant", async () => {
      // Backend-style label "1920p" must never be trusted or shown.
      const { fetchMock, user } = await analyzeWith(
        resultWith(
          video("video-best", 1080, 1920, "Best Available (1920p)"),
          video("video-1920", 1080, 1920, "1920p"),
        ),
      );
      expect(videoRows()).toEqual(["Best Available", "Up to 1080p"]);
      expect(screen.queryByText(/1920p/)).not.toBeInTheDocument();
      // Selected row reveals the reliable real source size.
      expect(screen.getByText("Source 1080×1920")).toBeInTheDocument();

      await user.click(quality("Up to 1080p"));
      expect(quality("Up to 1080p")).toBeChecked();
      expect(screen.getByText("Source 1080×1920")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(postedBodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-1920",
          output_profile: "original",
          destination: "app_library",
        },
      ]);
    });

    it("defaults to Best Available and posts the video-best variant", async () => {
      const { fetchMock, user } = await analyzeWith(singleResult);
      expect(quality("Best Available")).toBeChecked();
      expect(quality("Up to 1080p")).not.toBeChecked();
      expect(quality("Up to 720p")).not.toBeChecked();
      // Source facts of the selected row only; small and exact.
      expect(screen.getByText("Source 1920×1080")).toBeInTheDocument();
      expect(screen.queryByText(/Exact/i)).not.toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(postedBodies(fetchMock)[0]).toMatchObject({
        variant_id: "video-best",
        output_profile: "original",
      });
    });

    it("shows a non-standard source maximum under the smallest covering ceiling only", async () => {
      await analyzeWith(
        resultWith(
          video("video-best", 1080, 608),
          video("video-608", 1080, 608),
        ),
      );
      expect(videoRows()).toEqual(["Best Available", "Up to 720p"]);
    });

    it("maps 858 to 1080, never offers a ceiling above it and caps at 2160", async () => {
      await analyzeWith(
        resultWith(video("video-best", 1526, 858), video("video-858", 1526, 858), video("video-480", 854, 480)),
      );
      expect(videoRows()).toEqual(["Best Available", "Up to 1080p", "Up to 720p", "Up to 480p"]);
    });

    it("ends the ceiling list at 2160 for a larger source while Best may be higher", async () => {
      await analyzeWith(
        resultWith(
          video("video-best", 7680, 4320),
          video("video-4320", 7680, 4320),
          video("video-2160", 3840, 2160),
        ),
      );
      expect(videoRows()).toEqual(["Best Available", "Up to 2160p"]);
      expect(screen.getByText("Source 7680×4320")).toBeInTheDocument();
    });

    it("offers only Best Available when no reliable dimension exists", async () => {
      await analyzeWith(
        resultWith(
          video("video-best", null, null, "Best Available (4320p)"),
          video("video-label-8k", null, null, "8K"),
        ),
      );
      expect(videoRows()).toEqual(["Best Available"]);
      // No exact size without both dimensions: no misleading number.
      expect(screen.queryByText(/^Source \d/)).not.toBeInTheDocument();
    });

    it("uses a single known positive dimension as a safe bound without claiming a size", async () => {
      const { user } = await analyzeWith(
        resultWith(video("video-best", null, 720), video("video-720", null, 720)),
      );
      expect(videoRows()).toEqual(["Best Available", "Up to 720p"]);
      await user.click(quality("Up to 720p"));
      expect(screen.queryByText(/^Source \d/)).not.toBeInTheDocument();
    });

    it("keeps separate radios when two ceilings resolve to the same variant", async () => {
      const { fetchMock, user } = await analyzeWith(
        resultWith(
          video("video-best", 1920, 1080),
          video("video-1080", 1920, 1080),
          video("video-480", 854, 480),
        ),
      );
      expect(videoRows()).toEqual(["Best Available", "Up to 1080p", "Up to 720p", "Up to 480p"]);
      await user.click(quality("Up to 720p"));
      expect(quality("Up to 720p")).toBeChecked();
      expect(quality("Up to 480p")).not.toBeChecked();
      expect(quality("Up to 1080p")).not.toBeChecked();
      await user.click(quality("Up to 480p"));
      expect(quality("Up to 480p")).toBeChecked();
      expect(quality("Up to 720p")).not.toBeChecked();
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(postedBodies(fetchMock)[0]).toMatchObject({ variant_id: "video-480" });
    });

    it("never lets the Best Available clone join the ceiling pool and keeps analysis order on ties", async () => {
      // The clone claims 1080 but no concrete format does: no 1080 ceiling.
      const { fetchMock, user } = await analyzeWith(
        resultWith(
          video("video-best", 1920, 1080),
          video("video-first", 1280, 720),
          video("video-second", 1280, 720),
        ),
      );
      expect(videoRows()).toEqual(["Best Available", "Up to 720p"]);
      await user.click(quality("Up to 720p"));
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(postedBodies(fetchMock)[0]).toMatchObject({ variant_id: "video-first" });
    });

    it("shows an approximate size with ~, the same estimate on every ceiling a format represents", async () => {
      const best = { ...video("video-best", 1920, 1080), filesize_bytes: null, filesize_approx_bytes: 5_000_000 };
      const concrete = { ...video("video-1080", 1920, 1080), filesize_bytes: null, filesize_approx_bytes: 5_000_000 };
      const small = { ...video("video-480", 854, 480), filesize_bytes: 30_000_000, filesize_approx_bytes: null };
      await analyzeWith(resultWith(best, concrete, small));
      expect(videoRows()).toEqual(["Best Available", "Up to 1080p", "Up to 720p", "Up to 480p"]);
      // Best + 1080 use the approximate size; 720 and 480 both resolve to the 480 format.
      expect(screen.getAllByText("~4.8 MiB")).toHaveLength(2);
      expect(screen.getAllByText("28.6 MiB")).toHaveLength(2);
      // Size never leaks into the radio's accessible name.
      expect(quality("Up to 720p")).toHaveAccessibleDescription("28.6 MiB");
    });

    it("associates the selected source size with its radio", async () => {
      await analyzeWith(resultWith(video("video-best", 1080, 1920), video("video-v", 1080, 1920)));
      expect(quality("Best Available")).toHaveAccessibleDescription(/Source 1080×1920/);
      expect(quality("Up to 1080p")).not.toHaveAccessibleDescription(/Source/);
    });

    it("offers Best Available only for a single over-2160 variant", async () => {
      await analyzeWith(resultWith(video("video-best", 7680, 4320), video("video-4320", 7680, 4320)));
      expect(videoRows()).toEqual(["Best Available"]);
    });

    it("resets the live quality choice on a new analysis, even with a repeated analysis id (storage refused)", async () => {
      refuseStorageWrites();
      const { fetchMock, user } = await analyzeWith(singleResult);
      await user.click(quality("Up to 720p"));
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() => expect(quality("Up to 720p")).not.toBeChecked());
      expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2);
      expect(quality("Best Available")).toBeChecked();
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(postedBodies(fetchMock)[0]).toMatchObject({ variant_id: "video-best" });
    });

    it("drops the video choice and keeps Original output when switching to audio and back", async () => {
      const { fetchMock, user } = await analyzeWith(singleResult);
      await user.click(quality("Up to 720p"));
      await chooseMode(user, "Audio");
      expect(screen.queryByRole("group", { name: "Video formats" })).not.toBeInTheDocument();
      expect(audioSource()).toHaveTextContent("Opus · ~160 kbps");
      expect(screen.queryByText(/^Source \d/)).not.toBeInTheDocument();
      await chooseMode(user, "Video");
      // The old live 720p choice never returns: back at Best Available.
      expect(quality("Best Available")).toBeChecked();
      expect(quality("Up to 720p")).not.toBeChecked();
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(postedBodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-best",
          output_profile: "original",
          destination: "app_library",
        },
      ]);
    });
  });

  it("creates a job with the audio variant id after selecting it", async () => {
    const fetchMock = jobFlowHandler();
    const { user } = await renderNewDownload();

    await analyzeSingleResult(user);
    await chooseMode(user, "Audio");
    await openAudioSources(user);
    const audioVariant = audioCodecRadio("Opus", /160 kbps/);
    // A snapshot without `audio-best` defaults to its first listed source,
    // a concrete source labelled Manual, never automatic.
    expect(audioVariant).toBeChecked();
    expect(audioSourceToggle()).toHaveAccessibleDescription("Manual: Opus · ~160 kbps");
    expect(within(audioSource()).queryByRole("radio", { name: /Automatic/ })).not.toBeInTheDocument();
    await user.click(audioVariant);
    expect(audioVariant).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Download" }));
    expect(await screen.findByText("Queued")).toBeInTheDocument();

    const jobCall = fetchMock.mock.calls.find(
      ([url, init]) => url === "/api/v1/jobs" && init?.method === "POST",
    );
    expect(jobCall).toBeDefined();
    expect(JSON.parse(String(jobCall?.[1]?.body))).toEqual({
      analysis_id: singleResult.analysis_id,
      variant_id: "audio-opus-160",
      output_profile: "original",
      destination: "app_library",
    });
  });

  describe("output format", () => {
    const outputGroup = () => screen.getByRole("group", { name: "Output format" });
    const outputLabels = () =>
      within(outputGroup())
        .getAllByRole("radio")
        .map((radio) => radio.closest("label")?.textContent);
    const sourceRadio = (group: string, name: RegExp) =>
      within(screen.getByRole("group", { name: group })).getByRole("radio", { name });
    const outputRadio = (name: string) =>
      within(outputGroup()).getByRole("radio", { name });
    const createBodies = (fetchMock: ReturnType<typeof stubFetch>) =>
      fetchMock.mock.calls
        .filter(([url, init]) => url === "/api/v1/jobs" && init?.method === "POST")
        .map(([, init]) => JSON.parse(String(init?.body)) as Record<string, unknown>);

    it("offers the video set by default and the audio set for an audio variant, defaulting to Original", async () => {
      jobFlowHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      expect(outputLabels()).toEqual(["Original", "MP4 (compatible)"]);
      expect(outputRadio("Original")).toBeChecked();
      // Output sits under the variant lists, before the destination.
      expect(
        outputGroup().compareDocumentPosition(screen.getByRole("group", { name: "Save to" })) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();

      await chooseMode(user, "Audio");
      expect(audioSource()).toHaveTextContent("Opus · ~160 kbps");
      expect(outputLabels()).toEqual([
        "Original / Best Available",
        "MP3",
        "WAV",
        "M4A",
        "Opus",
        "FLAC",
      ]);
      expect(outputRadio("Original / Best Available")).toBeChecked();

      // Conversion is framed as compatibility, never as a quality upgrade.
      expect(within(outputGroup()).getByText(/not a quality upgrade/)).toBeInTheDocument();
      expect(within(outputGroup()).getByText(/WAV and FLAC do not restore detail/)).toBeInTheDocument();
      expect(outputGroup().textContent).not.toMatch(/improve|better quality|higher quality|enhance/i);
      expect(screen.queryByText(/come directly from the analyzed source/)).not.toBeInTheDocument();
    });

    it("posts MP3 for an audio variant", async () => {
      const fetchMock = jobFlowHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await chooseMode(user, "Audio");
      await user.click(outputRadio("MP3"));
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");

      expect(createBodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "audio-opus-160",
          output_profile: "mp3",
          destination: "app_library",
        },
      ]);
    });

    it("posts MP4 for a video variant", async () => {
      const fetchMock = jobFlowHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await user.click(outputRadio("MP4 (compatible)"));
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");

      expect(createBodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-best",
          output_profile: "mp4",
          destination: "app_library",
        },
      ]);
    });

    it("keeps the output choice when only the source quality changes within the same kind", async () => {
      const fetchMock = jobFlowHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await user.click(outputRadio("MP4 (compatible)"));
      // 720p is a muxed variant: still video, so the choice survives.
      await user.click(sourceRadio("Video formats", /^Up to 720p/));
      expect(outputRadio("MP4 (compatible)")).toBeChecked();
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");

      expect(createBodies(fetchMock)[0]).toMatchObject({
        variant_id: "video-720",
        output_profile: "mp4",
      });
    });

    it("clears an audio MP3 choice for good across audio -> video -> audio", async () => {
      const fetchMock = jobFlowHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await chooseMode(user, "Audio");
      await user.click(outputRadio("MP3"));
      await chooseMode(user, "Video");
      expect(outputRadio("Original")).toBeChecked();
      await chooseMode(user, "Audio");
      expect(outputRadio("Original / Best Available")).toBeChecked();
      expect(outputRadio("MP3")).not.toBeChecked();

      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(createBodies(fetchMock)[0]).toMatchObject({
        variant_id: "audio-opus-160",
        output_profile: "original",
      });
    });

    it("resets the live output choice on every new analysis, including a repeated analysis id (storage refused)", async () => {
      refuseStorageWrites();
      const fetchMock = jobFlowHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await user.click(outputRadio("MP4 (compatible)"));
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      // The stale MP4 choice is still checked until the new analysis lands.
      await waitFor(() => expect(outputRadio("MP4 (compatible)")).not.toBeChecked());
      expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2);
      expect(outputRadio("Original")).toBeChecked();
      expect(outputRadio("MP4 (compatible)")).not.toBeChecked();

      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
      expect(createBodies(fetchMock)[0]?.output_profile).toBe("original");
    });

    it("disables source and output radios while the create is pending", async () => {
      const pending = deferred<Response>();
      stubEventSource();
      const fetchMock = stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(singleResult));
        if (url === "/api/v1/jobs" && init?.method === "POST") return pending.promise;
        return Promise.reject(new Error(`Unexpected fetch: ${url}`));
      });
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await user.click(outputRadio("MP4 (compatible)"));
      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(screen.getByRole("button", { name: "Starting…" })).toBeDisabled();
      for (const radio of [
        ...within(outputGroup()).getAllByRole("radio"),
        ...within(screen.getByRole("group", { name: "Audio / Video" })).getAllByRole("radio"),
        ...within(screen.getByRole("group", { name: "Video formats" })).getAllByRole("radio"),
      ]) {
        expect(radio).toBeDisabled();
      }
      expect(createBodies(fetchMock)).toHaveLength(1);

      await act(async () => pending.resolve(jsonResponse(queuedJob)));
      await screen.findByText("Queued");
      expect(createBodies(fetchMock)).toHaveLength(1);
    });

    it("hides the stale result and its output choice while a re-analysis is pending", async () => {
      const pending = deferred<Response>();
      let calls = 0;
      okHealthHandler(() => (++calls === 1 ? Promise.resolve(jsonResponse(singleResult)) : pending.promise));
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await user.click(screen.getByRole("button", { name: "Analyze" }));
      expect(screen.getByRole("button", { name: "Analyzing…" })).toBeDisabled();
      expect(screen.queryByRole("group", { name: "Output format" })).not.toBeInTheDocument();
      await act(async () => pending.resolve(jsonResponse(singleResult)));
      await screen.findByRole("group", { name: "Output format" });
    });

    it("keeps the choice visible after a failed create and shows the backend error", async () => {
      stubEventSource();
      const fetchMock = stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(singleResult));
        if (url === "/api/v1/jobs" && init?.method === "POST") {
          return Promise.resolve(jsonResponse({
            error: { code: "invalid_profile", message: "This output is not available for that source.", retryable: false },
          }, 422));
        }
        return Promise.reject(new Error(`Unexpected fetch: ${url}`));
      });
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);

      await user.click(outputRadio("MP4 (compatible)"));
      await user.click(screen.getByRole("button", { name: "Download" }));
      expect(await screen.findByText("This output is not available for that source.")).toBeInTheDocument();
      expect(outputRadio("MP4 (compatible)")).toBeChecked();
      expect(screen.getByRole("button", { name: "Download" })).toBeEnabled();
      expect(createBodies(fetchMock)).toHaveLength(1);
    });
  });

  describe("remember last selection (single)", () => {
    const stored = (
      patch: Partial<{
        version: number;
        videoQuality: string | null;
        collectionCeiling: number | null;
        outputProfile: string | null;
      }> = {},
    ) => ({ version: 1, videoQuality: null, collectionCeiling: null, outputProfile: null, ...patch });
    const seed = (value: unknown) =>
      window.localStorage.setItem(STORAGE_KEY, typeof value === "string" ? value : JSON.stringify(value));
    // Same qualities as singleResult under different extractor variant ids.
    const renamed: NormalizedAnalysis = {
      ...singleResult,
      formats: singleResult.formats.map((format) => ({
        ...format,
        variant_id: `alt-${format.variant_id}`,
      })),
    };
    const withoutVariants = (...drop: string[]): NormalizedAnalysis => ({
      ...singleResult,
      formats: singleResult.formats.filter((format) => !drop.includes(format.variant_id)),
    });
    function flow(...results: NormalizedAnalysis[]) {
      stubEventSource();
      let analyses = 0;
      return stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") {
          const result = results[Math.min(analyses, results.length - 1)];
          analyses += 1;
          return Promise.resolve(jsonResponse(result));
        }
        if (url === "/api/v1/jobs" && init?.method === "POST") return Promise.resolve(jsonResponse(queuedJob));
        return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
      });
    }
    const quality = (name: string) =>
      within(screen.getByRole("group", { name: "Video formats" })).getByRole("radio", { name });
    const output = (name: string) =>
      within(screen.getByRole("group", { name: "Output format" })).getByRole("radio", { name });
    const bodies = (fetchMock: ReturnType<typeof stubFetch>) =>
      fetchMock.mock.calls
        .filter(([url, init]) => url === "/api/v1/jobs" && init?.method === "POST")
        .map(([, init]) => JSON.parse(String(init?.body)) as Record<string, unknown>);
    const open = async () => {
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      return user;
    };
    const download = async (user: ReturnType<typeof userEvent.setup>) => {
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
    };

    it("restores quality and output after a remount and stores no snapshot identity", async () => {
      flow(singleResult);
      let user = await open();
      await user.click(quality("Up to 720p"));
      await user.click(output("MP4 (compatible)"));
      expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual(
        stored({ videoQuality: "ceiling-720", outputProfile: "mp4" }),
      );
      const raw = window.localStorage.getItem(STORAGE_KEY) ?? "";
      for (const forbidden of [singleResult.analysis_id, "youtube", "video-720", "abc123", "Test Video", "http"]) {
        expect(raw).not.toContain(forbidden);
      }

      cleanup();
      const second = flow(singleResult);
      user = await open();
      expect(quality("Up to 720p")).toBeChecked();
      expect(output("MP4 (compatible)")).toBeChecked();
      await download(user);
      expect(bodies(second)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-720",
          output_profile: "mp4",
          destination: "app_library",
        },
      ]);
    });

    it("applies the remembered choice to a new analysis in the same mount, repeated id included", async () => {
      const fetchMock = flow(singleResult);
      const user = await open();
      await user.click(quality("Up to 720p"));
      await user.click(output("MP4 (compatible)"));
      await user.click(quality("Best Available"));
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2));
      await screen.findByRole("group", { name: "Output format" });
      // The latest explicit quality (Best) and profile (MP4) come back.
      expect(quality("Best Available")).toBeChecked();
      expect(output("MP4 (compatible)")).toBeChecked();
      await download(user);
      expect(bodies(fetchMock)[0]).toMatchObject({ variant_id: "video-best", output_profile: "mp4" });
    });

    it("matches the remembered quality row to the current variant id of a different analysis", async () => {
      flow(singleResult);
      let user = await open();
      await user.click(quality("Up to 720p"));

      cleanup();
      const second = flow(renamed);
      user = await open();
      expect(quality("Up to 720p")).toBeChecked();
      await download(user);
      expect(bodies(second)[0]).toMatchObject({ variant_id: "alt-video-720", output_profile: "original" });
    });

    it("falls back to Best and Original when the remembered values do not fit this source", async () => {
      seed(stored({ videoQuality: "ceiling-720", outputProfile: "mp3" }));
      const fetchMock = flow(withoutVariants("video-720"));
      const user = await open();
      expect(quality("Best Available")).toBeChecked();
      expect(output("Original")).toBeChecked();
      await download(user);
      expect(bodies(fetchMock)[0]).toMatchObject({ variant_id: "video-best", output_profile: "original" });
      // Reading and falling back never writes anything back.
      expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual(
        stored({ videoQuality: "ceiling-720", outputProfile: "mp3" }),
      );
    });

    it("keeps an explicit Best Available and Original from letting old values return", async () => {
      seed(stored({ videoQuality: "ceiling-720", outputProfile: "mp4" }));
      const fetchMock = flow(singleResult);
      const user = await open();
      expect(quality("Up to 720p")).toBeChecked();
      expect(output("MP4 (compatible)")).toBeChecked();
      await user.click(quality("Best Available"));
      await user.click(output("Original"));
      expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual(
        stored({ videoQuality: "best", outputProfile: "original" }),
      );
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2));
      await screen.findByRole("group", { name: "Output format" });
      expect(quality("Best Available")).toBeChecked();
      expect(output("Original")).toBeChecked();
    });

    it("applies a remembered MP3 on the first audio selection of a video-default source, then drops it on leaving audio", async () => {
      flow(singleResult);
      let user = await open();
      // The user really selects audio and MP3, which saves MP3.
      await chooseMode(user, "Audio");
      await user.click(output("MP3"));
      expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual(
        stored({ outputProfile: "mp3" }),
      );

      cleanup();
      const fetchMock = flow(singleResult);
      user = await open();
      // Video default: MP3 is incompatible, so Original.
      expect(output("Original")).toBeChecked();
      await chooseMode(user, "Audio");
      expect(output("MP3")).toBeChecked();
      await download(user);
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "audio-opus-160",
          output_profile: "mp3",
          destination: "app_library",
        },
      ]);
    });

    it("does not revive an applied remembered MP3 after leaving and re-entering audio", async () => {
      seed(stored({ outputProfile: "mp3" }));
      const fetchMock = flow(singleResult);
      const user = await open();
      await chooseMode(user, "Audio");
      expect(output("MP3")).toBeChecked();
      await chooseMode(user, "Video");
      expect(output("Original")).toBeChecked();
      await chooseMode(user, "Audio");
      expect(output("Original / Best Available")).toBeChecked();
      expect(output("MP3")).not.toBeChecked();
      await download(user);
      expect(bodies(fetchMock)[0]).toMatchObject({ variant_id: "audio-opus-160", output_profile: "original" });
    });

    it("drops an unapplied remembered MP3 after an explicit live choice and a kind round trip", async () => {
      seed(stored({ outputProfile: "mp3" }));
      flow(singleResult);
      const user = await open();
      // Original is already checked (a click would not be a change): make a
      // real explicit Original choice via MP4 first.
      await user.click(output("MP4 (compatible)"));
      await user.click(output("Original"));
      await chooseMode(user, "Audio");
      expect(output("Original / Best Available")).toBeChecked();
      expect(output("MP3")).not.toBeChecked();
    });

    it("applies a remembered MP4 on the first video selection of an audio-default source, then drops it", async () => {
      seed(stored({ outputProfile: "mp4" }));
      const audioFirst: NormalizedAnalysis = {
        ...singleResult,
        formats: [...singleResult.formats].reverse(),
      };
      const fetchMock = flow(audioFirst);
      const user = await open();
      expect(output("Original / Best Available")).toBeChecked();
      await chooseMode(user, "Video");
      await user.click(quality("Up to 720p"));
      expect(output("MP4 (compatible)")).toBeChecked();
      await chooseMode(user, "Audio");
      expect(output("Original / Best Available")).toBeChecked();
      await chooseMode(user, "Video");
      await user.click(quality("Up to 720p"));
      expect(output("Original")).toBeChecked();
      expect(output("MP4 (compatible)")).not.toBeChecked();
      await download(user);
      expect(bodies(fetchMock)[0]).toMatchObject({ variant_id: "video-720", output_profile: "original" });
    });

    it("never stores an audio variant id; the audio output profile is still remembered", async () => {
      flow(singleResult);
      const user = await open();
      // A mode switch and an audio source choice store nothing (no mode field).
      await chooseMode(user, "Audio");
      await openAudioSources(user);
      await user.click(audioCodecRadio("Opus", /160 kbps/));
      expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
      await user.click(output("MP3"));
      const raw = window.localStorage.getItem(STORAGE_KEY) ?? "";
      expect(JSON.parse(raw)).toEqual(stored({ outputProfile: "mp3" }));
      expect(raw).not.toContain("audio-opus-160");
    });

    it("writes nothing for an analysis alone and restores nothing from an audio-first default", async () => {
      const setItem = vi.spyOn(Storage.prototype, "setItem");
      seed(stored({ videoQuality: "ceiling-720" }));
      setItem.mockClear();
      const audioFirst: NormalizedAnalysis = {
        ...singleResult,
        formats: [...singleResult.formats].reverse(),
      };
      flow(audioFirst);
      await open();
      expect(setItem).not.toHaveBeenCalled();
      // Audio-first sources keep their audio default; no video row is forced.
      expect(audioSource()).toHaveTextContent("Opus · ~160 kbps");
      expect(screen.queryByRole("group", { name: "Video formats" })).not.toBeInTheDocument();
    });

    it.each([
      ["invalid JSON", "{not json"],
      ["a non-object", "[1,2]"],
      ["a future version", JSON.stringify(stored({ version: 2, videoQuality: "ceiling-720" }))],
      ["an unknown quality key", JSON.stringify(stored({ videoQuality: "ceiling-999" }))],
      ["an unknown profile", JSON.stringify(stored({ outputProfile: "ogg" }))],
      ["an unknown extra field", JSON.stringify({ ...stored({ videoQuality: "ceiling-720" }), variantId: "video-720" })],
      ["a missing field", JSON.stringify({ version: 1, videoQuality: "ceiling-720" })],
    ])("treats %s as defaults and still works", async (_name, raw) => {
      seed(raw);
      const fetchMock = flow(singleResult);
      const user = await open();
      expect(quality("Best Available")).toBeChecked();
      expect(output("Original")).toBeChecked();
      await download(user);
      expect(bodies(fetchMock)[0]).toMatchObject({ variant_id: "video-best", output_profile: "original" });
    });

    it("keeps working when storage reads are blocked and when writes are refused", async () => {
      vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
        throw new DOMException("blocked", "SecurityError");
      });
      refuseStorageWrites();
      const fetchMock = flow(singleResult);
      const user = await open();
      expect(quality("Best Available")).toBeChecked();
      await user.click(quality("Up to 720p"));
      await user.click(output("MP4 (compatible)"));
      expect(quality("Up to 720p")).toBeChecked();
      expect(output("MP4 (compatible)")).toBeChecked();
      await download(user);
      expect(bodies(fetchMock)[0]).toMatchObject({ variant_id: "video-720", output_profile: "mp4" });
    });

    it("keeps working when the storage object itself throws on access", async () => {
      vi.spyOn(window, "localStorage", "get").mockImplementation(() => {
        throw new DOMException("blocked", "SecurityError");
      });
      const fetchMock = flow(singleResult);
      const user = await open();
      await user.click(quality("Up to 720p"));
      await download(user);
      expect(bodies(fetchMock)[0]).toMatchObject({ variant_id: "video-720" });
    });
  });

  describe("single Audio / Video mode", () => {
    const ytMusic = (formats = singleResult.formats): NormalizedAnalysis => ({
      ...singleResult,
      original_url: "https://music.youtube.com/watch?v=abc123",
      detected_platform: "youtube_music",
      detected_platform_label: "YouTube Music",
      formats,
    });
    const audioOnly = singleResult.formats.filter((format) => format.kind === "audio_only");
    const videoOnly = singleResult.formats.filter((format) => format.kind !== "audio_only");
    function flow(result: NormalizedAnalysis) {
      stubEventSource();
      return stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(result));
        if (url === "/api/v1/jobs" && init?.method === "POST") return Promise.resolve(jsonResponse(queuedJob));
        return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
      });
    }
    async function open(result: NormalizedAnalysis) {
      const fetchMock = flow(result);
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      return { fetchMock, user };
    }
    const bodies = (fetchMock: ReturnType<typeof stubFetch>) =>
      fetchMock.mock.calls
        .filter(([url, init]) => url === "/api/v1/jobs" && init?.method === "POST")
        .map(([, init]) => JSON.parse(String(init?.body)) as Record<string, unknown>);
    const output = (name: string) =>
      within(screen.getByRole("group", { name: "Output format" })).getByRole("radio", { name });
    const download = () => screen.getByRole("button", { name: "Download" });
    const noSources = () => {
      expect(screen.queryByRole("group", { name: "Video formats" })).not.toBeInTheDocument();
      expect(screen.queryByRole("group", { name: "Audio source" })).not.toBeInTheDocument();
    };

    it("starts a mixed video-first source in Video and shows only the video sources", async () => {
      const { fetchMock, user } = await open(singleResult);
      expect(modeRadio("Video")).toBeChecked();
      expect(modeRadio("Audio")).not.toBeChecked();
      expect(screen.getByRole("group", { name: "Video formats" })).toBeInTheDocument();
      expect(screen.queryByRole("group", { name: "Audio source" })).not.toBeInTheDocument();
      expect(screen.queryByRole("group", { name: "Video quality" })).not.toBeInTheDocument();
      await user.click(download());
      await screen.findByText("Queued");
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-best",
          output_profile: "original",
          destination: "app_library",
        },
      ]);
    });

    it("keeps an audio-first source in Audio and posts the real audio variant with its profile", async () => {
      const audioFirst: NormalizedAnalysis = {
        ...singleResult,
        formats: [...singleResult.formats].reverse(),
      };
      const { fetchMock, user } = await open(audioFirst);
      expect(modeRadio("Audio")).toBeChecked();
      expect(screen.getByRole("group", { name: "Audio source" })).toBeInTheDocument();
      expect(screen.queryByRole("group", { name: "Video formats" })).not.toBeInTheDocument();
      await user.click(output("MP3"));
      await user.click(download());
      await screen.findByText("Queued");
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "audio-opus-160",
          output_profile: "mp3",
          destination: "app_library",
        },
      ]);
    });

    it("shows only the selected kind's output profiles and posts the selected kind's variant and profile", async () => {
      const { fetchMock, user } = await open(singleResult);
      await chooseMode(user, "Audio");
      expect(
        within(screen.getByRole("group", { name: "Output format" })).getAllByRole("radio"),
      ).toHaveLength(6);
      await user.click(output("FLAC"));
      await chooseMode(user, "Video");
      expect(
        within(screen.getByRole("group", { name: "Output format" })).getAllByRole("radio"),
      ).toHaveLength(2);
      await user.click(output("MP4 (compatible)"));
      await user.click(download());
      await screen.findByText("Queued");
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-best",
          output_profile: "mp4",
          destination: "app_library",
        },
      ]);
    });

    it("preselects Audio for a YouTube Music single and posts the audio variant", async () => {
      const result = ytMusic();
      const fetchMock = flow(result);
      const { user } = await renderNewDownload();
      // The real Music URL is analyzed with no platform hint; the backend
      // detection is the only signal.
      await fillAndSubmit(user, result.original_url);
      await screen.findByText(result.title ?? "Test Video");
      const analyzeCall = fetchMock.mock.calls.find(([url]) => url === "/api/v1/analysis");
      expect(JSON.parse(String(analyzeCall?.[1]?.body))).toEqual({
        url: "https://music.youtube.com/watch?v=abc123",
        platform_hint: null,
      });
      expect(modeRadio("Audio")).toBeChecked();
      expect(modeRadio("Video")).toBeEnabled();
      expect(screen.getByRole("group", { name: "Audio source" })).toBeInTheDocument();
      expect(screen.queryByRole("group", { name: "Video formats" })).not.toBeInTheDocument();
      expect(download()).toBeEnabled();
      await user.click(download());
      await screen.findByText("Queued");
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "audio-opus-160",
          output_profile: "original",
          destination: "app_library",
        },
      ]);
    });

    it("lets a YouTube Music single switch to Video, showing and posting video quality only there", async () => {
      const { fetchMock, user } = await open(ytMusic());
      await chooseMode(user, "Video");
      expect(modeRadio("Video")).toBeChecked();
      expect(screen.queryByRole("group", { name: "Audio source" })).not.toBeInTheDocument();
      const video = within(screen.getByRole("group", { name: "Video formats" }));
      expect(video.getByRole("radio", { name: "Best Available" })).toBeChecked();
      await user.click(video.getByRole("radio", { name: "Up to 720p" }));
      await user.click(download());
      await screen.findByText("Queued");
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-720",
          output_profile: "original",
          destination: "app_library",
        },
      ]);
    });

    it("shows an empty Audio state for a YouTube Music single without audio-only streams, never borrowing video", async () => {
      const { fetchMock, user } = await open(ytMusic(videoOnly));
      expect(modeRadio("Audio")).toBeChecked();
      expect(modeRadio("Video")).toBeEnabled();
      expect(screen.getByText(/offers no audio-only stream/)).toBeInTheDocument();
      noSources();
      expect(screen.queryByRole("group", { name: "Output format" })).not.toBeInTheDocument();
      expect(download()).toBeDisabled();
      // Disabled means no job even if the click is forced through.
      await user.click(download());
      expect(bodies(fetchMock)).toHaveLength(0);

      await chooseMode(user, "Video");
      expect(screen.getByRole("group", { name: "Video formats" })).toBeInTheDocument();
      expect(download()).toBeEnabled();
      // A kind without a source is not offered once left; no silent change.
      expect(modeRadio("Audio")).toBeDisabled();
      await user.click(download());
      await screen.findByText("Queued");
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-best",
          output_profile: "original",
          destination: "app_library",
        },
      ]);
    });

    it("does not offer Video for an audio-only YouTube Music source", async () => {
      await open(ytMusic(audioOnly));
      expect(modeRadio("Audio")).toBeChecked();
      expect(modeRadio("Video")).toBeDisabled();
      expect(download()).toBeEnabled();
    });

    it("offers no source and creates no job for a source without formats", async () => {
      const { fetchMock, user } = await open({ ...singleResult, formats: [] });
      expect(modeRadio("Audio")).toBeChecked();
      expect(modeRadio("Video")).toBeDisabled();
      noSources();
      expect(download()).toBeDisabled();
      await user.click(download());
      expect(bodies(fetchMock)).toHaveLength(0);
    });

    it("keeps a video-only non-YouTube-Music source in Video with Audio unavailable", async () => {
      await open({ ...singleResult, formats: videoOnly });
      expect(modeRadio("Video")).toBeChecked();
      expect(modeRadio("Audio")).toBeDisabled();
      expect(download()).toBeEnabled();
    });

    it("resets the mode and every old kind choice on a new analysis, repeated id included (storage refused)", async () => {
      refuseStorageWrites();
      const { fetchMock, user } = await open(ytMusic());
      await chooseMode(user, "Video");
      await user.click(
        within(screen.getByRole("group", { name: "Video formats" })).getByRole("radio", { name: "Up to 720p" }),
      );
      await user.click(output("MP4 (compatible)"));
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() => expect(modeRadio("Audio")).toBeChecked());
      expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2);
      expect(modeRadio("Video")).not.toBeChecked();
      expect(output("Original / Best Available")).toBeChecked();

      await chooseMode(user, "Video");
      expect(
        within(screen.getByRole("group", { name: "Video formats" })).getByRole("radio", { name: "Best Available" }),
      ).toBeChecked();
      expect(output("Original")).toBeChecked();
      await user.click(download());
      await screen.findByText("Queued");
      expect(bodies(fetchMock)).toEqual([
        {
          analysis_id: singleResult.analysis_id,
          variant_id: "video-best",
          output_profile: "original",
          destination: "app_library",
        },
      ]);
    });

    it("writes nothing to storage for a mode switch alone and adds no mode field", async () => {
      const { user } = await open(singleResult);
      const setItem = vi.spyOn(Storage.prototype, "setItem");
      setItem.mockClear();
      await chooseMode(user, "Audio");
      await chooseMode(user, "Video");
      expect(setItem).not.toHaveBeenCalled();
      expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
      await user.click(
        within(screen.getByRole("group", { name: "Video formats" })).getByRole("radio", { name: "Up to 720p" }),
      );
      expect(Object.keys(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "{}")).sort()).toEqual(
        ["collectionCeiling", "outputProfile", "version", "videoQuality"],
      );
    });

    it("does not let a remembered quality come back after leaving Video, but applies it on the first Video", async () => {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ version: 1, videoQuality: "ceiling-720", collectionCeiling: null, outputProfile: null }),
      );
      const { user } = await open(ytMusic());
      // Audio default: the remembered quality waits for Video and applies once.
      await chooseMode(user, "Video");
      expect(
        within(screen.getByRole("group", { name: "Video formats" })).getByRole("radio", { name: "Up to 720p" }),
      ).toBeChecked();
      await chooseMode(user, "Audio");
      await chooseMode(user, "Video");
      expect(
        within(screen.getByRole("group", { name: "Video formats" })).getByRole("radio", { name: "Best Available" }),
      ).toBeChecked();
    });
  });

  describe("single audio source selector", () => {
    const audio = (
      variant_id: string, format_id: string, ext: string, codec: string,
      bitrate: number | null, size: { exact?: number; approx?: number } = {},
    ): NormalizedAnalysis["formats"][number] => ({
      variant_id, format_id, label: null, kind: "audio_only", ext,
      resolution_label: null, width: null, height: null, fps: null,
      video_codec: null, audio_codec: codec, bitrate_kbps: bitrate,
      filesize_bytes: size.exact ?? null, filesize_approx_bytes: size.approx ?? null,
    });
    // Modern snapshot: manual list, then the backend's `audio-best` clone of
    // the extractor's preferred stream (here the 96 kbps Opus, not the
    // highest bitrate).
    const modern: NormalizedAnalysis = {
      ...singleResult,
      detected_platform: "youtube_music",
      detected_platform_label: "YouTube Music",
      formats: [
        ...singleResult.formats.filter((format) => format.kind !== "audio_only"),
        audio("audio-opus-160", "251", "webm", "opus", 160, { exact: 4_100_000 }),
        audio("audio-aac-128", "140", "m4a", "aac", 128, { approx: 3_300_000 }),
        audio("audio-opus-96", "600", "webm", "opus", 96),
        { ...audio("audio-best", "600", "webm", "opus", 96), label: "Best Available" },
      ],
    };
    function flow() {
      stubEventSource();
      return stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(modern));
        if (url === "/api/v1/jobs" && init?.method === "POST") return Promise.resolve(jsonResponse(queuedJob));
        return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
      });
    }
    async function open() {
      const fetchMock = flow();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      return { fetchMock, user };
    }
    const postedVariants = (fetchMock: ReturnType<typeof stubFetch>) =>
      fetchMock.mock.calls
        .filter(([url, init]) => url === "/api/v1/jobs" && init?.method === "POST")
        .map(([, init]) => (JSON.parse(String(init?.body)) as { variant_id: string }).variant_id);
    const automaticRadio = () =>
      within(audioSource()).getByRole("radio", { name: "Automatic (Best Available)" });
    async function download(user: ReturnType<typeof userEvent.setup>) {
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
    }

    it("starts collapsed on the automatic choice and posts the real audio-best id", async () => {
      const { fetchMock, user } = await open();
      expect(modeRadio("Audio")).toBeChecked();
      expect(audioSourceToggle()).toHaveAttribute("aria-expanded", "false");
      expect(audioSourceToggle()).toHaveAccessibleDescription("Automatic: Opus · ~96 kbps");
      expect(within(audioSource()).queryAllByRole("radio")).toHaveLength(0);
      // The output format stays a separate choice.
      expect(screen.getByRole("radio", { name: "Original / Best Available" })).toBeChecked();
      await download(user);
      expect(postedVariants(fetchMock)).toEqual(["audio-best"]);
    });

    it("lists the real variants by codec with bitrate, size and secondary container; the clone stays out", async () => {
      const { user } = await open();
      await openAudioSources(user);
      expect(audioSourceToggle()).toHaveAttribute("aria-expanded", "true");
      expect(audioSourceToggle()).toHaveTextContent("Hide sources");
      expect(automaticRadio()).toBeChecked();
      const groups = within(audioSource()).getAllByRole("group").map((group) =>
        within(group).getAllByRole("radio").map((radio) => radio.getAttribute("value")));
      expect(within(audioSource()).getAllByRole("group").map((group) => group.querySelector("legend")?.textContent))
        .toEqual(["Opus", "AAC"]);
      expect(groups).toEqual([["audio-opus-160", "audio-opus-96"], ["audio-aac-128"]]);
      // Exact size plain, estimated size marked with "~".
      expect(audioCodecRadio("Opus", /^~160 kbps · \d.* MiB$/)).toHaveAccessibleDescription("WEBM");
      expect(audioCodecRadio("AAC", /^~128 kbps · ~\d.* MiB$/)).toHaveAccessibleDescription("M4A");
      expect(audioCodecRadio("Opus", /^~96 kbps$/)).not.toBeChecked();
    });

    it.each([
      ["first Opus", "Opus", /^~160 kbps/, "audio-opus-160", "Manual: Opus · ~160 kbps"],
      ["second, same codec", "Opus", /^~96 kbps/, "audio-opus-96", "Manual: Opus · ~96 kbps"],
      ["different codec", "AAC", /^~128 kbps/, "audio-aac-128", "Manual: AAC · ~128 kbps"],
    ])("posts a manually chosen variant (%s)", async (_name, codec, name, variant, summary) => {
      const { fetchMock, user } = await open();
      const setItem = vi.spyOn(Storage.prototype, "setItem");
      setItem.mockClear();
      await openAudioSources(user);
      await user.click(audioCodecRadio(codec, name));
      expect(audioCodecRadio(codec, name)).toBeChecked();
      expect(automaticRadio()).not.toBeChecked();
      expect(audioSourceToggle()).toHaveAccessibleDescription(summary);
      // A source choice alone is never remembered.
      expect(setItem).not.toHaveBeenCalled();
      await download(user);
      expect(postedVariants(fetchMock)).toEqual([variant]);
    });

    it("returns to the automatic choice", async () => {
      const { fetchMock, user } = await open();
      await openAudioSources(user);
      await user.click(audioCodecRadio("AAC", /^~128 kbps/));
      await user.click(automaticRadio());
      expect(automaticRadio()).toBeChecked();
      expect(audioSourceToggle()).toHaveAccessibleDescription("Automatic: Opus · ~96 kbps");
      await download(user);
      expect(postedVariants(fetchMock)).toEqual(["audio-best"]);
    });

    it("collapses and returns to automatic after an Audio / Video round trip", async () => {
      const { fetchMock, user } = await open();
      await openAudioSources(user);
      await user.click(audioCodecRadio("AAC", /^~128 kbps/));
      await chooseMode(user, "Video");
      expect(screen.queryByRole("group", { name: "Audio source" })).not.toBeInTheDocument();
      await chooseMode(user, "Audio");
      expect(audioSourceToggle()).toHaveAttribute("aria-expanded", "false");
      expect(audioSourceToggle()).toHaveAccessibleDescription("Automatic: Opus · ~96 kbps");
      await download(user);
      expect(postedVariants(fetchMock)).toEqual(["audio-best"]);
    });

    it("labels a legacy snapshot's chosen second source Manual and posts its real variant", async () => {
      const legacy: NormalizedAnalysis = {
        ...modern,
        formats: modern.formats.filter(
          (format) => format.variant_id !== "audio-best" && format.variant_id !== "audio-opus-96",
        ),
      };
      stubEventSource();
      const fetchMock = stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(legacy));
        if (url === "/api/v1/jobs" && init?.method === "POST") return Promise.resolve(jsonResponse(queuedJob));
        return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
      });
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      // Fallback unchanged: the first listed source, labelled Manual.
      expect(audioSourceToggle()).toHaveAccessibleDescription("Manual: Opus · ~160 kbps");
      await openAudioSources(user);
      expect(within(audioSource()).queryByRole("radio", { name: /Automatic/ })).not.toBeInTheDocument();
      await user.click(audioCodecRadio("AAC", /^~128 kbps/));
      await user.click(within(audioSource()).getByRole("button", { name: "Hide sources" }));
      expect(audioSourceToggle()).toHaveAttribute("aria-expanded", "false");
      expect(audioSourceToggle()).toHaveAccessibleDescription("Manual: AAC · ~128 kbps");
      expect(audioSource()).not.toHaveTextContent("Automatic");
      await download(user);
      expect(postedVariants(fetchMock)).toEqual(["audio-aac-128"]);
    });

    it("shows an unknown codec by its own text, never an inherited object property", async () => {
      const unknown: NormalizedAnalysis = {
        ...modern,
        formats: [audio("audio-constructor-64", "77", "webm", "constructor", 64)],
      };
      stubEventSource();
      stubFetch((url) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(unknown));
        return Promise.reject(new Error(`Unexpected fetch: ${url}`));
      });
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      expect(audioSourceToggle()).toHaveAccessibleDescription("Manual: CONSTRUCTOR · ~64 kbps");
      await openAudioSources(user);
      expect(audioCodecRadio("CONSTRUCTOR", /^~64 kbps$/)).toBeChecked();
    });

    it("collapses and returns to automatic on a new analysis, repeated id included (storage refused)", async () => {
      refuseStorageWrites();
      const { fetchMock, user } = await open();
      await openAudioSources(user);
      await user.click(audioCodecRadio("Opus", /^~160 kbps/));
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() =>
        expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2));
      await waitFor(() => expect(audioSourceToggle()).toHaveAttribute("aria-expanded", "false"));
      expect(audioSourceToggle()).toHaveAccessibleDescription("Automatic: Opus · ~96 kbps");
      await download(user);
      expect(postedVariants(fetchMock)).toEqual(["audio-best"]);
    });
  });

  describe("collection video quality", () => {
    const baseCollection =collectionResult.collection as NonNullable<
      NormalizedAnalysis["collection"]
    >;
    const windowResult: NormalizedAnalysis = {
      ...collectionResult,
      collection: {
        ...baseCollection,
        total_items: 2,
        truncated: false,
        preview_items: [],
        items: ["a", "b"].map((key, index) => ({
          item_id: `item-${key}`,
          source_order: index,
          selectable: true,
          unavailable_reason: null,
          source_id: `t${key}`,
          url: `https://soundcloud.com/artist/track-${key}`,
          title: `Track ${key.toUpperCase()}`,
          duration_seconds: null,
          position: index + 1,
        })),
        selection_scope: "analysis_window",
        analyzed_items: 2,
        selectable_items: 2,
        total_items_known: true,
        selection_truncated: false,
      },
    };
    const qualityGroup = () => screen.getByRole("group", { name: "Video quality" });
    const queryQualityGroup = () => screen.queryByRole("group", { name: "Video quality" });
    const qualityRadio = (name: string) => within(qualityGroup()).getByRole("radio", { name });
    const createBodies = (fetchMock: ReturnType<typeof stubFetch>) =>
      fetchMock.mock.calls
        .filter(([url, init]) => url === "/api/v1/jobs" && init?.method === "POST")
        .map(([, init]) => JSON.parse(String(init?.body)) as Record<string, unknown>);

    function collectionHandler() {
      stubEventSource();
      return stubFetch((url, init) => {
        if (url === "/api/v1/health") return Promise.resolve(jsonResponse({ status: "ok", database: "ok" }));
        if (url === "/api/v1/analysis") return Promise.resolve(jsonResponse(windowResult));
        if (url === "/api/v1/jobs" && init?.method === "POST") return Promise.resolve(jsonResponse(queuedJob));
        return Promise.reject(new Error(`Unexpected fetch: ${url} ${init?.method ?? "GET"}`));
      });
    }

    async function analyzeWindow(user: ReturnType<typeof userEvent.setup>) {
      await fillAndSubmit(user, "https://soundcloud.com/artist/sets/test-album");
      await screen.findByRole("radio", { name: "Video" });
    }

    async function download(user: ReturnType<typeof userEvent.setup>) {
      await user.click(screen.getByRole("button", { name: "Download" }));
      await screen.findByText("Queued");
    }

    it("offers the fixed ceilings only for collection video, defaulting to Best Available", async () => {
      collectionHandler();
      const { user } = await renderNewDownload();
      await analyzeWindow(user);

      expect(queryQualityGroup()).not.toBeInTheDocument();
      await user.click(screen.getByRole("radio", { name: "Audio" }));
      expect(queryQualityGroup()).not.toBeInTheDocument();
      await user.click(screen.getByRole("radio", { name: "Video" }));

      expect(
        within(qualityGroup())
          .getAllByRole("radio")
          .map((radio) => radio.closest("label")?.textContent),
      ).toEqual([
        "Best Available",
        "Up to 2160p",
        "Up to 1440p",
        "Up to 1080p",
        "Up to 720p",
        "Up to 480p",
      ]);
      expect(qualityRadio("Best Available")).toBeChecked();
      expect(screen.getByText(/Best Available source is used instead/)).toBeInTheDocument();
      expect(screen.getByText(/shorter side/)).toBeInTheDocument();
      // The output format stays a separate control; Download stays available.
      expect(screen.getByRole("group", { name: "Output format" })).not.toContainElement(qualityGroup());
      expect(screen.getByRole("radio", { name: "Original" })).toBeChecked();
      expect(screen.getByRole("button", { name: "Download" })).toBeEnabled();
    });

    it("places the quality group in the collection output section between mode and output format", async () => {
      collectionHandler();
      const { user } = await renderNewDownload();
      await analyzeWindow(user);
      await user.click(screen.getByRole("radio", { name: "Video" }));

      const modeGroup = screen.getByRole("group", { name: "Audio / Video" });
      const quality = qualityGroup();
      const output = screen.getByRole("group", { name: "Output format" });
      const downloadButton = screen.getByRole("button", { name: "Download" });
      const follows = (a: Element, b: Element) =>
        Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
      expect(follows(modeGroup, quality)).toBe(true);
      expect(follows(quality, output)).toBe(true);
      expect(follows(output, downloadButton)).toBe(true);
      // Same collection output section, distinct from the mode and output groups.
      const section = modeGroup.closest("section");
      expect(section).not.toBeNull();
      expect(section).toContainElement(quality);
      expect(section).toContainElement(output);
      expect(modeGroup).not.toContainElement(quality);
      expect(quality).not.toContainElement(output);
      expect(within(section as HTMLElement).getByRole("heading", { name: "Collection output" }))
        .toBeInTheDocument();
    });

    it("never offers a ceiling for a single source", async () => {
      jobFlowHandler();
      const { user } = await renderNewDownload();
      await analyzeSingleResult(user);
      expect(queryQualityGroup()).not.toBeInTheDocument();
    });

    it("posts the selected ceiling as max_height", async () => {
      const fetchMock = collectionHandler();
      const { user } = await renderNewDownload();
      await analyzeWindow(user);

      await user.click(screen.getByRole("radio", { name: "Video" }));
      await user.click(qualityRadio("Up to 1080p"));
      expect(qualityRadio("Up to 1080p")).toBeChecked();
      await download(user);

      expect(createBodies(fetchMock)).toEqual([{
        analysis_id: windowResult.analysis_id,
        item_ids: ["item-a", "item-b"],
        collection_mode: "video",
        collection_profile: { kind: "original_best_available", max_height: 1080 },
        output_profile: "original",
        destination: "app_library",
      }]);
    });

    it("omits max_height for Best Available", async () => {
      const fetchMock = collectionHandler();
      const { user } = await renderNewDownload();
      await analyzeWindow(user);

      await user.click(screen.getByRole("radio", { name: "Video" }));
      await user.click(qualityRadio("Up to 720p"));
      await user.click(qualityRadio("Best Available"));
      await download(user);

      expect(createBodies(fetchMock)[0]?.collection_profile).toEqual({
        kind: "original_best_available",
      });
    });

    it("clears the ceiling on a switch to audio and never posts it for audio", async () => {
      const fetchMock = collectionHandler();
      const { user } = await renderNewDownload();
      await analyzeWindow(user);

      await user.click(screen.getByRole("radio", { name: "Video" }));
      await user.click(qualityRadio("Up to 720p"));
      await user.click(screen.getByRole("radio", { name: "Audio" }));
      expect(queryQualityGroup()).not.toBeInTheDocument();
      await user.click(screen.getByRole("radio", { name: "Video" }));
      expect(qualityRadio("Best Available")).toBeChecked();
      expect(qualityRadio("Up to 720p")).not.toBeChecked();
      await user.click(qualityRadio("Up to 480p"));
      await user.click(screen.getByRole("radio", { name: "Audio" }));
      await download(user);

      const [body] = createBodies(fetchMock);
      expect(body?.collection_mode).toBe("audio");
      expect(body?.collection_profile).toEqual({ kind: "original_best_available" });
    });

    it("resets the live ceiling on every new analysis, including a repeated analysis id (storage refused)", async () => {
      refuseStorageWrites();
      const fetchMock = collectionHandler();
      const { user } = await renderNewDownload();
      await analyzeWindow(user);

      await user.click(screen.getByRole("radio", { name: "Video" }));
      await user.click(qualityRadio("Up to 2160p"));
      await user.click(screen.getByRole("button", { name: "Analyze" }));
      await waitFor(() => expect(queryQualityGroup()).not.toBeInTheDocument());
      await waitFor(() =>
        expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2),
      );
      await waitFor(() => {
        const video = screen.getByRole("radio", { name: "Video" });
        expect(video).not.toBeChecked();
        expect(video).toBeEnabled();
      });
      await user.click(screen.getByRole("radio", { name: "Video" }));
      expect(qualityRadio("Best Available")).toBeChecked();
      expect(qualityRadio("Up to 2160p")).not.toBeChecked();
      await download(user);

      expect(createBodies(fetchMock)[0]?.collection_profile).toEqual({
        kind: "original_best_available",
      });
    });

    describe("remember last selection (collection)", () => {
      const seed = (value: unknown) => window.localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
      const stored = (collectionCeiling: number | null, outputProfile: string | null) => ({
        version: 1,
        videoQuality: null,
        collectionCeiling,
        outputProfile,
      });
      const outputRadio = (name: string) =>
        within(screen.getByRole("group", { name: "Output format" })).getByRole("radio", { name });

      it("starts without a mode, applies the remembered ceiling and profile on the first explicit Video, and stores no snapshot identity", async () => {
        collectionHandler();
        let { user } = await renderNewDownload();
        await analyzeWindow(user);
        await user.click(screen.getByRole("radio", { name: "Video" }));
        await user.click(qualityRadio("Up to 1080p"));
        await user.click(outputRadio("MP4 (compatible)"));
        const raw = window.localStorage.getItem(STORAGE_KEY) ?? "";
        expect(JSON.parse(raw)).toEqual(stored(1080, "mp4"));
        for (const forbidden of [windowResult.analysis_id, "item-a", "soundcloud", "http", "video\""]) {
          expect(raw).not.toContain(forbidden);
        }

        cleanup();
        const fetchMock = collectionHandler();
        ({ user } = await renderNewDownload());
        await analyzeWindow(user);
        // No remembered mode, ceiling group or output set before the explicit mode.
        expect(screen.getByRole("radio", { name: "Video" })).not.toBeChecked();
        expect(screen.getByRole("radio", { name: "Audio" })).not.toBeChecked();
        expect(queryQualityGroup()).not.toBeInTheDocument();
        await user.click(screen.getByRole("radio", { name: "Video" }));
        expect(qualityRadio("Up to 1080p")).toBeChecked();
        expect(outputRadio("MP4 (compatible)")).toBeChecked();
        await download(user);
        expect(createBodies(fetchMock)).toEqual([{
          analysis_id: windowResult.analysis_id,
          item_ids: ["item-a", "item-b"],
          collection_mode: "video",
          collection_profile: { kind: "original_best_available", max_height: 1080 },
          output_profile: "mp4",
          destination: "app_library",
        }]);
      });

      it("never applies a video ceiling or MP4 to an audio collection", async () => {
        seed(stored(720, "mp4"));
        const fetchMock = collectionHandler();
        const { user } = await renderNewDownload();
        await analyzeWindow(user);
        await user.click(screen.getByRole("radio", { name: "Audio" }));
        expect(queryQualityGroup()).not.toBeInTheDocument();
        expect(outputRadio("Original / Best Available")).toBeChecked();
        await download(user);
        expect(createBodies(fetchMock)[0]).toMatchObject({
          collection_mode: "audio",
          collection_profile: { kind: "original_best_available" },
          output_profile: "original",
        });
      });

      it("applies a remembered audio profile only in audio mode and keeps the mode-change reset", async () => {
        seed(stored(null, "flac"));
        const fetchMock = collectionHandler();
        const { user } = await renderNewDownload();
        await analyzeWindow(user);
        await user.click(screen.getByRole("radio", { name: "Video" }));
        // FLAC is not a video profile.
        expect(outputRadio("Original")).toBeChecked();
        await user.click(screen.getByRole("radio", { name: "Audio" }));
        // A later mode change resets like any explicit change: no late FLAC.
        expect(outputRadio("Original / Best Available")).toBeChecked();
        await download(user);
        expect(createBodies(fetchMock)[0]).toMatchObject({ collection_mode: "audio", output_profile: "original" });
      });

      it("applies a remembered audio profile on a first Audio selection", async () => {
        seed(stored(null, "flac"));
        const fetchMock = collectionHandler();
        const { user } = await renderNewDownload();
        await analyzeWindow(user);
        await user.click(screen.getByRole("radio", { name: "Audio" }));
        expect(outputRadio("FLAC")).toBeChecked();
        await download(user);
        expect(createBodies(fetchMock)[0]).toMatchObject({ collection_mode: "audio", output_profile: "flac" });
      });

      it("keeps explicit Best Available from letting the remembered ceiling return", async () => {
        seed(stored(720, null));
        const fetchMock = collectionHandler();
        const { user } = await renderNewDownload();
        await analyzeWindow(user);
        await user.click(screen.getByRole("radio", { name: "Video" }));
        expect(qualityRadio("Up to 720p")).toBeChecked();
        await user.click(qualityRadio("Best Available"));
        expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null")).toEqual(stored(null, null));
        await user.click(screen.getByRole("button", { name: "Analyze" }));
        await waitFor(() =>
          expect(fetchMock.mock.calls.filter(([url]) => url === "/api/v1/analysis")).toHaveLength(2),
        );
        await waitFor(() => expect(screen.getByRole("radio", { name: "Video" })).toBeEnabled());
        await user.click(screen.getByRole("radio", { name: "Video" }));
        expect(qualityRadio("Best Available")).toBeChecked();
        await download(user);
        expect(createBodies(fetchMock)[0]?.collection_profile).toEqual({ kind: "original_best_available" });
      });

      it("ignores corrupt storage and keeps working with blocked storage", async () => {
        window.localStorage.setItem(STORAGE_KEY, "{broken");
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
          throw new DOMException("denied", "SecurityError");
        });
        const fetchMock = collectionHandler();
        const { user } = await renderNewDownload();
        await analyzeWindow(user);
        await user.click(screen.getByRole("radio", { name: "Video" }));
        expect(qualityRadio("Best Available")).toBeChecked();
        await user.click(qualityRadio("Up to 480p"));
        expect(qualityRadio("Up to 480p")).toBeChecked();
        await download(user);
        expect(createBodies(fetchMock)[0]?.collection_profile).toEqual({
          kind: "original_best_available",
          max_height: 480,
        });
      });
    });
  });

  it("updates active job progress from SSE", async () => {
    jobFlowHandler();
    const { user } = await renderNewDownload();
    await createQueuedJob(user);

    const downloadingJob: Job = {
      ...queuedJob,
      status: "downloading",
      progress: {
        percent: 42.4,
        downloaded_bytes: 42_400_000,
        total_bytes: 100_000_000,
        speed_bytes_per_second: 2_000_000,
        eta_seconds: 29,
      },
      started_at: "2026-09-28T12:00:01Z",
      updated_at: "2026-09-28T12:00:02Z",
    };
    act(() => FakeEventSource.current?.emit("job.updated", downloadingJob));

    expect(await screen.findByText("Downloading")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "42");
    expect(screen.getByText("42%")).toBeInTheDocument();
    expect(screen.getByText("ETA 0:29")).toBeInTheDocument();
  });

  it("shows a failed job received from SSE", async () => {
    jobFlowHandler();
    const { user } = await renderNewDownload();
    await createQueuedJob(user);

    const failedJob: Job = {
      ...queuedJob,
      status: "failed",
      error: {
        code: "download_failed",
        message: "The media download failed.",
        retryable: true,
      },
      updated_at: "2026-09-28T12:00:03Z",
      completed_at: "2026-09-28T12:00:03Z",
    };
    act(() => FakeEventSource.current?.emit("job.failed", failedJob));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The media download failed.",
    );
    expect(screen.getByText("Failed")).toBeInTheDocument();
  });

  it("cancels an active job through the job API", async () => {
    const cancelledJob: Job = {
      ...queuedJob,
      status: "cancelled",
      error: {
        code: "cancelled",
        message: "Download cancelled.",
        retryable: false,
      },
      updated_at: "2026-09-28T12:00:03Z",
      completed_at: "2026-09-28T12:00:03Z",
    };
    const fetchMock = jobFlowHandler(cancelledJob);
    const { user } = await renderNewDownload();
    await createQueuedJob(user);

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Download cancelled.")).toBeInTheDocument();
    expect(screen.getByText("Cancelled")).toBeInTheDocument();
    // The backend decides Retry: without `retryable` no Retry is offered.
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();

    const cancelCall = fetchMock.mock.calls.find(
      ([url]) => url === `/api/v1/jobs/${queuedJob.id}/cancel`,
    );
    expect(cancelCall?.[1]?.method).toBe("POST");
    expect(JSON.parse(String(cancelCall?.[1]?.body))).toEqual({});
  });

  it("offers explicit Retry for a cancelled single job the backend marks retryable", async () => {
    const cancelledRetryable: Job = {
      ...queuedJob,
      status: "cancelled",
      error: { code: "cancelled", message: "The download was cancelled.", retryable: true },
      updated_at: "2026-09-28T12:00:03Z",
      completed_at: "2026-09-28T12:00:03Z",
    };
    const fetchMock = retryFlowHandler(
      () => Promise.resolve(jsonResponse(retriedJob)),
      () => Promise.resolve(jsonResponse(cancelledRetryable)),
      undefined,
      () => Promise.resolve(jsonResponse(cancelledRetryable)),
    );
    const { user } = await renderNewDownload();
    await createQueuedJob(user);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Download cancelled.")).toBeInTheDocument();
    // No automatic resume: nothing is retried until the user clicks Retry.
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"))).toHaveLength(0);
    await user.click(await screen.findByRole("button", { name: "Retry" }));
    await screen.findByText("Queued");
    const retryCalls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/retry"));
    expect(retryCalls).toHaveLength(1);
    expect(retryCalls[0]?.[0]).toBe("/api/v1/jobs/job-1/retry");
    expect(retryCalls[0]?.[1]?.method).toBe("POST");
    expect(screen.queryByText("Download cancelled.")).not.toBeInTheDocument();
  });
});
