import { ApiRequestError } from "../src/api/client";
import {
  canRetryJob,
  cancelJob,
  CLEAR_PREVIEW_EXPIRED,
  confirmClearHistory,
  DEFAULT_JOB_DESTINATION,
  destinationAcceptsKind,
  getJob,
  previewClearHistory,
  listActiveJobs,
  listHistoryJobs,
  retryJob,
  type Job,
} from "../src/api/jobs";

describe("destinationAcceptsKind", () => {
  it("mirrors the approved destination/media kind rule", () => {
    expect(DEFAULT_JOB_DESTINATION).toBe("app_library");
    expect(destinationAcceptsKind("app_library", "audio")).toBe(true);
    expect(destinationAcceptsKind("app_library", "video")).toBe(true);
    expect(destinationAcceptsKind("app_library", null)).toBe(true);
    expect(destinationAcceptsKind("plex_music", "audio")).toBe(true);
    expect(destinationAcceptsKind("plex_music", "video")).toBe(false);
    expect(destinationAcceptsKind("plex_video", "video")).toBe(true);
    expect(destinationAcceptsKind("plex_video", "audio")).toBe(false);
    // No media kind yet (e.g. collection mode not chosen): no Plex.
    expect(destinationAcceptsKind("plex_music", null)).toBe(false);
    expect(destinationAcceptsKind("plex_video", null)).toBe(false);
  });
});

function makeJob(id: string, overrides: Partial<Job> = {}): Job {
  return {
    id,
    analysis_id: "analysis-1",
    variant_id: "variant-1",
    status: "queued",
    title: `Job ${id}`,
    source_url: "https://example.com/watch",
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
    created_at: "2026-01-01T00:00:00+00:00",
    updated_at: "2026-01-01T00:00:00+00:00",
    started_at: null,
    completed_at: null,
    ...overrides,
  };
}

function stubFetch(body: unknown, status = 200) {
  const fetchMock = vi.fn<(input: string, init?: RequestInit) => Promise<Response>>(
    async () =>
      new Response(JSON.stringify(body), {
        status,
        headers: { "content-type": "application/json" },
      }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function requestedUrl(fetchMock: ReturnType<typeof stubFetch>): URL {
  expect(fetchMock).toHaveBeenCalledTimes(1);
  return new URL(fetchMock.mock.calls[0][0], "http://localhost");
}

describe("listActiveJobs", () => {
  it("calls only scope=active with a GET and returns the envelope", async () => {
    const fetchMock = stubFetch({ jobs: [makeJob("a")], next_cursor: null });

    const result = await listActiveJobs();

    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/jobs?scope=active");
    const init = fetchMock.mock.calls[0][1];
    expect(init?.method).toBeUndefined();
    expect(init?.body).toBeUndefined();
    expect(result.jobs.map((job) => job.id)).toEqual(["a"]);
    expect(result.next_cursor).toBeNull();
  });

  it("keeps null collection items untouched", async () => {
    stubFetch({
      jobs: [makeJob("c", { job_type: "collection", items: null })],
      next_cursor: null,
    });

    const result = await listActiveJobs();

    expect(result.jobs[0].items).toBeNull();
  });
});

describe("listHistoryJobs", () => {
  it("sends only scope=history by default", async () => {
    const fetchMock = stubFetch({ jobs: [], next_cursor: null });

    await listHistoryJobs();

    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/jobs?scope=history");
    expect(fetchMock.mock.calls[0][1]?.method).toBeUndefined();
  });

  it("sends the limit as a string", async () => {
    const fetchMock = stubFetch({ jobs: [], next_cursor: null });

    await listHistoryJobs({ limit: 25 });

    const url = requestedUrl(fetchMock);
    expect(url.searchParams.get("scope")).toBe("history");
    expect(url.searchParams.get("limit")).toBe("25");
    expect(url.searchParams.has("cursor")).toBe(false);
  });

  it("round-trips an opaque cursor with special characters", async () => {
    const fetchMock = stubFetch({ jobs: [], next_cursor: null });
    const cursor = "ab-_=+/ &?#%é";

    await listHistoryJobs({ cursor, limit: 10 });

    const url = requestedUrl(fetchMock);
    expect(url.searchParams.get("cursor")).toBe(cursor);
    expect(url.searchParams.get("limit")).toBe("10");
    expect(url.searchParams.getAll("cursor")).toHaveLength(1);
  });

  it("omits a null cursor but forwards an empty one unchanged", async () => {
    const nullFetch = stubFetch({ jobs: [], next_cursor: null });
    await listHistoryJobs({ cursor: null });
    expect(requestedUrl(nullFetch).searchParams.has("cursor")).toBe(false);

    const emptyFetch = stubFetch({ jobs: [], next_cursor: null });
    await listHistoryJobs({ cursor: "" });
    const url = requestedUrl(emptyFetch);
    expect(url.searchParams.has("cursor")).toBe(true);
    expect(url.searchParams.get("cursor")).toBe("");
  });

  it("returns a non-null next_cursor verbatim", async () => {
    stubFetch({ jobs: [makeJob("h", { status: "completed" })], next_cursor: "Zm9v-_" });

    const result = await listHistoryJobs();

    expect(result.next_cursor).toBe("Zm9v-_");
    expect(result.jobs).toHaveLength(1);
  });

  it("preserves the backend 422 error fields", async () => {
    stubFetch(
      {
        error: {
          code: "invalid_request",
          message: "The request payload is invalid.",
          retryable: false,
          analysis_id: null,
        },
      },
      422,
    );

    const error = await listHistoryJobs({ limit: 0 }).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiRequestError);
    const requestError = error as ApiRequestError;
    expect(requestError.status).toBe(422);
    expect(requestError.code).toBe("invalid_request");
    expect(requestError.message).toBe("The request payload is invalid.");
    expect(requestError.retryable).toBe(false);
    expect(requestError.analysisId).toBeNull();
  });
});

describe("existing job calls", () => {
  it("getJob reads the job by id", async () => {
    const fetchMock = stubFetch(makeJob("j1"));

    const job = await getJob("j1");

    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/jobs/j1");
    expect(job.id).toBe("j1");
  });

  it("cancelJob and retryJob post to their endpoints", async () => {
    const cancelFetch = stubFetch(makeJob("j2", { status: "cancelled" }));
    await cancelJob("j2");
    expect(cancelFetch.mock.calls[0][0]).toBe("/api/v1/jobs/j2/cancel");
    expect(cancelFetch.mock.calls[0][1]?.method).toBe("POST");

    const retryFetch = stubFetch(makeJob("j2"));
    await retryJob("j2");
    expect(retryFetch.mock.calls[0][0]).toBe("/api/v1/jobs/j2/retry");
    expect(retryFetch.mock.calls[0][1]?.method).toBe("POST");
  });
});

describe("Clear History calls", () => {
  const sent = (fetchMock: ReturnType<typeof stubFetch>) => {
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [path, init] = fetchMock.mock.calls[0];
    return { path, method: init?.method, body: String(init?.body) };
  };

  it.each([false, true])("previews with the exact include_cancelled=%s boolean only", async (flag) => {
    const fetchMock = stubFetch({ preview_id: "opaque-1", job_count: 4 });

    const preview = await previewClearHistory(flag);

    expect(sent(fetchMock)).toEqual({
      path: "/api/v1/jobs/clear-history/preview",
      method: "POST",
      body: JSON.stringify({ include_cancelled: flag }),
    });
    expect(preview).toEqual({ preview_id: "opaque-1", job_count: 4 });
  });

  it("confirms with only the opaque preview_id, passed through unchanged", async () => {
    const token = "ab-_=+/ &?#%é";
    const fetchMock = stubFetch({ deleted_count: 2, failed_count: 1 });

    const result = await confirmClearHistory(token);

    expect(sent(fetchMock)).toEqual({
      path: "/api/v1/jobs/clear-history/confirm",
      method: "POST",
      body: JSON.stringify({ preview_id: token }),
    });
    expect(result).toEqual({ deleted_count: 2, failed_count: 1 });
  });

  it("keeps the 409 expiry code distinct", async () => {
    stubFetch({
      error: {
        code: "clear_preview_expired",
        message: "This Clear History preview has expired. Preview again.",
        retryable: false,
        job_id: null,
      },
    }, 409);

    const error = await confirmClearHistory("gone").catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiRequestError);
    expect((error as ApiRequestError).status).toBe(409);
    expect((error as ApiRequestError).code).toBe(CLEAR_PREVIEW_EXPIRED);
  });
});

describe("canRetryJob", () => {
  const error = (retryable: boolean) => ({ code: "cancelled", message: "m", retryable });

  it.each([
    ["single cancelled, retryable", { status: "cancelled", job_type: "single", error: error(true) }, true],
    ["legacy single cancelled (no job_type), retryable", { status: "cancelled", error: error(true) }, true],
    ["single cancelled, not retryable", { status: "cancelled", job_type: "single", error: error(false) }, false],
    ["single cancelled, no error body", { status: "cancelled", job_type: "single", error: null }, false],
    ["single failed, retryable", { status: "failed", error: error(true) }, true],
    ["single failed, not retryable", { status: "failed", error: error(false) }, false],
    ["collection cancelled, retryable", { status: "cancelled", job_type: "collection", error: error(true) }, true],
    ["collection cancelled, not retryable", { status: "cancelled", job_type: "collection", error: error(false) }, false],
    ["completed with a stale retryable body", { status: "completed", error: error(true) }, false],
    ["active with a stale retryable body", { status: "downloading", error: error(true) }, false],
  ] as const)("follows the backend decision: %s", (_label, overrides, expected) => {
    expect(canRetryJob(makeJob("j", overrides as Partial<Job>))).toBe(expected);
  });
});
