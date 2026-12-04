# Smoke testing

Most automated tests use fake binaries and fixtures. They do not prove real
`yt-dlp`/FFmpeg/ffprobe behaviour or network access. Focused real-FFmpeg/ffprobe
tests in a suitable environment are separate and do not count as Compose or
network evidence. For the default Compose setup, start with the app health
endpoint <http://localhost:8080/api/v1/health>. For an isolated setup, use the
effective configured host port. A successful health response checks the
application/API and database, not a media download.

For any real-source test, use only a small, permitted, non-DRM public sample you
are allowed to download. Never include credentials or tokens in a run record.
Historical user-reported results are in [STATE.md](../STATE.md); they are not a
fresh acceptance result.

## Manual isolated smoke checklist

This checklist is for a separate development setup or isolated Docker
deployment, not the existing production/data-bearing mounts. It is manual and
optional; it is not a release acceptance gate. For Docker, use a distinct
Compose project name and a different `container_name` from the existing
`downloader`. Configure a verified free host port (or an available dynamically
assigned port), and determine the resulting app/health URL from that effective
configuration. Disable Plex destinations: omit the Plex bind mounts and
destination environment variables. Use three distinct, empty, throwaway host
bind sources for state, staging, and Library, mounted respectively at
`/data/state`, `/data/staging`, and `/data/library`; verify all three effective
sources are different, empty, and correct before startup. For development, set
`DOWNLOADER_STATE_DIR`, `DOWNLOADER_STAGING_DIR`, and
`DOWNLOADER_LIBRARY_DIR` to separate empty throwaway directories before
migrations or application startup.

In Docker, host `DOWNLOADER_*` directory variables do not override Compose's
fixed `./data/state`, `./data/staging`, and `./data/library` bind sources.
Prepare a separate smoke Compose configuration with the distinct project and
container identity, free host port, Plex disabled, and the three verified
binds; do not run this checklist against existing data mounts. If isolation
cannot be verified, mark the run **BLOCKED**.

The container runs only as the numeric non-root `DOWNLOADER_UID`/
`DOWNLOADER_GID` (README "Runtime user and permissions"). Create the throwaway
bind sources yourself, owned by that ID, before startup; Docker would create
missing ones as root and the container then refuses to start. Every Compose
command, including the ones below and `scripts/smoke.sh` (run with `sudo`),
needs both values, so keep them in the project `.env` file rather than the
shell environment.

1. **Runtime binaries** — in the runtime actually under test (development
   virtualenv or container), check `yt-dlp --version` and `ffmpeg -version`.
   Both must resolve to the real binaries used by the pipeline.
2. **Single audio happy path** — analyze a small public audio URL, start an
   audio download, watch live progress finish, and confirm the file appears in
   the Library and plays.
3. **Video requiring FFmpeg** — choose a video whose selected quality arrives
   as separate video-only and audio streams. Download in video mode and confirm
   FFmpeg stream-copy merge and playable audio/video. A muxed source does not
   demonstrate a merge.
4. **Small collection** — analyze a small playlist/album, select 2–3 items and
   exclude at least one. Start with one collection-level mode/profile. Verify
   children run sequentially in source order, per-child results and truthful
   completed/failed/total counters, and completed outputs in the Library.
5. **Parent Cancel + Retry** — after one child completes and another is active,
   cancel the parent. Verify active processes stop, no next child starts, and
   the completed child's record/file remain intact. Retry the cancelled parent:
   incomplete children rerun, completed children and files remain intact and
   are not downloaded again. If a failed child is present, check eligibility
   from its persisted error code. A failed child that is not eligible for
   Retry must retain its state and reason. If no failed child is present,
   record this branch as **not exercised**; do not manufacture failures just
   for this checklist.
6. **Orderly stop/restart** — without a Cancel request, verify one collection
   child completed, the parent and another child are active, and a sibling is
   queued; then stop the app orderly (not force-kill), wait for shutdown, and
   restart. The interrupted active child and parent should fail with retryable
   `interrupted_by_restart`; completed records/files survive and queued
   siblings remain unchanged. The interrupted collection continues only after
   explicit parent Retry; it does not auto-resume. Normal unclaimed queued jobs
   may continue. If the active-work precondition was missed, mark **BLOCKED**.
7. **Optional analysis error** — if convenient, use a small invalid/private URL
   and confirm the analysis error is inspectable. This is not evidence of a
   child runtime failure; do not build extra failure matrices.

Keep a short private record per run: date, environment, yt-dlp/FFmpeg versions,
source URLs, job IDs, and PASS/FAIL/BLOCKED per item. Keep credentials and
tokens out of it.

## Existing-container interruption script

The script automates an interruption check against the existing container
named `downloader`; it does **not** create an isolated Compose project or erase
data. This is separate from the manual isolated checklist above and from
checking binaries on the host. Prerequisites: the existing `downloader`
container is running and its API is ready; Bash 4 or newer and `timeout` are
available on `PATH`. macOS's system Bash 3.2 is not suitable. Run it only for
single-user development use:
there must be no other queued or running work, and no other work may be started
during the run.

The script checks for active work by reading the container database read-only
before build; a busy container or failed check is **BLOCKED**. The check is not
an atomic lock. It builds and updates the current image before starting a real,
persistent job, and interrupts only after observed byte progress while
`downloading`. If the job finishes first, the result is **BLOCKED**. It always
selects the source-derived best **video**, `video-best` (`video_only` or
`muxed`), with `output_profile: original`. There is no audio-only or
first-variant fallback; no single downloadable video means **BLOCKED** without
creating a job. A very short video may finish before interruption and also
result in **BLOCKED**.

Use exactly one of these commands, with a URL you are permitted to download:

```bash
sudo bash scripts/smoke.sh network 'https://permitted-source.example/video'
```

```bash
sudo bash scripts/smoke.sh restart 'https://permitted-source.example/video'
```

The URL is visible in the command argument, host shell history, and host
`ps`; use a URL you accept exposing there. The URL, API bodies, and Docker
logs are not printed by the script.

- `network` disconnects the container's single regular network and reconnects
  it on exit paths; PASS is reported only after recovery is verified.
- `restart` runs `docker compose stop` with the Compose 30-second grace period,
  then starts the container. It does not run a Retry.
- The idle check is not an atomic lock. Do not run other work concurrently.
- SIGKILL, Docker daemon failure, and power loss are not covered. If the script
  reports `RECOVERY FAILED`, reconnect the network or start the container
  manually.
- The script's Docker behaviour is covered by fake-Docker tests only; those
  tests do not verify live runtime behaviour.

Result line:

```text
PASS: restart mode=video/original state=failed checks=idle,build,progress,exit0,no-oom,shutdown,restart-error,retryable,recovery duration=Ns
BLOCKED: not idle (other jobs queued/active) or idle check failed | restart mode=video/original state=not-started checks=none duration=Ns
```

These prefixes and fields follow the script's actual output. Only checks that
actually passed are listed. Exit codes: `0` PASS, `1` FAIL, `2` BLOCKED, and
`64` invalid command line.

## Container runtime checks

Host `yt-dlp` or Deno checks do not verify the container's binaries. The
following fixed-container commands are for the repository's default Compose
configuration only (service/container `downloader`, default host port 8080):

```bash
sudo docker compose build
sudo docker compose up -d
sudo docker exec downloader deno --version
sudo docker exec downloader yt-dlp --version
sudo docker exec downloader python -c "import importlib.metadata as m; print(m.version('yt-dlp-ejs'))"
```

For an isolated Compose deployment, use its effective service/container name
and configured health port/URL instead of these default-container commands.

Then, in the app, analyze and download one single YouTube URL you are allowed
to download; verify analysis and download completion and that the file is
complete. Build-time and container version/package checks and a real app
analysis/download are separate pieces of evidence. The absence of a warning
does not prove Deno or EJS was detected: the adapter runs yt-dlp with
`--no-warnings` for analysis and download, and successful-run stderr is not
written to the container log. No causal link between a transient
`network_error` and missing Deno is claimed.
