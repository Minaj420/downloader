# Downloader

Self-hosted media downloader built as a graphical interface around `yt-dlp` and `FFmpeg`.

**Status:** Active development — v0.1 is not released. M6 and M6.5 are complete; M7 is in progress. See [PRODUCT_SPEC.md](PRODUCT_SPEC.md) for product scope and [ARCHITECTURE.md §59](ARCHITECTURE.md#59-implementation-milestones) for the active plan.

## Quick start

```bash
docker compose up --build
```

- App: <http://localhost:8080>
- Health: <http://localhost:8080/api/v1/health>
- Persistent host folders: `./data/state/`, `./data/staging/`, and `./data/library/`.

Compose binds to `127.0.0.1` by default. There is no application login: keep access on loopback or a trusted private network (for example Tailscale); do not expose it publicly without authentication and a security design.

## Current features

- Analyze a URL, choose a single item or select items from a playlist/album, then download.
- App Library is the default destination.
- Live Queue and Activity, with Cancel and Retry. An interrupted active job does not resume automatically; it requires an explicit Retry.
- Clear History.
- Collections allow up to 200 selected items per job.
- Library actions distinguish **Remove from Library** (removes the catalog entry but keeps the file) from confirmed **Delete File** (deletes the selected physical file and its catalog record). Files referenced by more than one catalog entry are protected from deletion.
- Supported audio outputs can include embedded text tags.
- The browser remembers the last valid format/quality choice. This is a selection preference, not a restored draft.
- Settings is read-only. It shows effective configuration, destination status, and the startup write-check result; the startup check is not a guarantee of later writes.
- Configured Plex Music and Plex Videos destinations are selectable only when the startup write check passed: Plex Music is audio-only and Plex Videos is video-only. Homelab Compose file writes to both targets have been verified; confirmation of Plex's own normal library scan is pending.
- An additional physical App Library copy for Plex downloads is not exposed to users; no user-facing trigger is available.

## v0.1 plan

M7 is in progress. The remaining planned sequence is: finish M7, add embedded artwork to new audio tracks, deliver the v0.1 UI package, run one focused security round, then the final gate and Compose acceptance. Details and authoritative scope: [PRODUCT_SPEC.md](PRODUCT_SPEC.md) and [ARCHITECTURE.md §59](ARCHITECTURE.md#59-implementation-milestones).

Examples deferred to v0.2 include M8 download-to-device, album grouping, metadata editing, and the Replace / Keep Both choice. The active plan lists the full deferrals.

## Stack

| Area     | Technology                                                                 |
| -------- | -------------------------------------------------------------------------- |
| Backend  | Python 3.12+, FastAPI, SQLAlchemy 2 (async, `aiosqlite`), SQLite (WAL), Alembic |
| Frontend | React 19, TypeScript, Vite, React Router, TanStack Query                    |
| Quality  | Ruff + mypy + pytest (backend), ESLint + Vitest + Testing Library (frontend) |
| Runtime  | Single Docker container; FastAPI serves the API and the built frontend      |

## Repository layout

```text
downloader/
├── PRODUCT_SPEC.md        # product source of truth
├── ARCHITECTURE.md        # technical architecture
├── AGENTS.md              # working rules for AI coding agents
├── Dockerfile             # multi-stage build (frontend + backend + yt-dlp + ffmpeg)
├── compose.yml            # single-container deployment with persistent volumes
├── docs/
│   ├── WORKFLOW.md
│   └── SMOKE_TESTING.md   # manual real-runtime smoke guidance
├── backend/
│   ├── pyproject.toml     # dependencies and tool configuration (ruff, mypy, pytest)
│   ├── alembic.ini
│   ├── migrations/        # Alembic migrations
│   ├── app/
│   │   ├── main.py        # FastAPI application factory + SPA serving
│   │   ├── config.py      # environment-based settings (DOWNLOADER_* variables)
│   │   ├── database.py    # async engine, session factory, SQLite pragmas
│   │   ├── api/v1/        # versioned API routes (/api/v1/...)
│   │   ├── services/      # queue manager, job runners, storage, analysis, library
│   │   └── integrations/  # yt-dlp and FFmpeg subprocess adapters
│   └── tests/
└── frontend/
    ├── src/
    │   ├── app/           # application shell (routing, providers)
    │   ├── api/           # API client and hooks (REST + SSE)
    │   ├── components/
    │   ├── features/      # new-download and library feature components
    │   └── pages/         # New Download / Queue / Library / Settings
    └── tests/
```

## Development setup

### Backend

Requires Python 3.12+.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

- Health endpoint: <http://127.0.0.1:8000/api/v1/health>
- Interactive API docs: <http://127.0.0.1:8000/docs>
- Local data directories default to `backend/data/` (git-ignored).

### Frontend

Requires Node 22.22.2 or newer (Node 24 LTS recommended). The minimum is driven by the
locked test tooling (`jsdom`/`vitest` engine requirements) and is enforced via
`engines.node` in `frontend/package.json`.

```bash
cd frontend
npm install
npm run dev
```

- Development UI: <http://127.0.0.1:5173>
- `/api` requests are proxied to the backend at `http://127.0.0.1:8000`.

## Checks

Backend (from `backend/`, with the virtualenv active):

```bash
ruff check .
mypy app tests
pytest
```

Frontend (from `frontend/`):

```bash
npm run lint
npm run typecheck
npm test
npm run build
npm run check:contrast
```

## Docker deployment details

- The container runs `alembic upgrade head` on startup, then serves the API and built frontend on port 8080.
- The image includes `yt-dlp` and `ffmpeg`.
- YouTube extraction also uses a pinned official Deno binary (`denoland/deno:bin-2.9.8`, Deno >= 2.3.0 auto-detected by yt-dlp) and the `yt-dlp-ejs` companion installed through `yt-dlp[default]`. The build checks `deno --version`, `yt-dlp --version`, and package metadata. No remote components are downloaded. Sources: [yt-dlp EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS) and [deno_docker](https://github.com/denoland/deno_docker).
- Optional Plex mounts and destinations are shown as commented examples in `compose.yml`.

### Network binding

By default, Compose publishes the application only on the host loopback interface (`127.0.0.1`), suitable for a private unauthenticated deployment. To reach it from other devices, bind to a Tailscale IP or, on a trusted private network only, all interfaces:

```bash
DOWNLOADER_BIND_ADDRESS=100.x.y.z docker compose up -d
```

```bash
DOWNLOADER_BIND_ADDRESS=0.0.0.0 docker compose up -d
```

You can set `DOWNLOADER_BIND_ADDRESS` in a `.env` file next to `compose.yml`, optionally with `DOWNLOADER_PORT` (host-side port; the container always listens on 8080). Do not bind to a public interface without adding authentication and security design first.

## Configuration

All settings are environment variables with the `DOWNLOADER_` prefix:

| Variable                              | Default        | Purpose                                  |
| ------------------------------------- | -------------- | ---------------------------------------- |
| `DOWNLOADER_STATE_DIR`                | `data/state`   | SQLite database location                 |
| `DOWNLOADER_STAGING_DIR`              | `data/staging` | Incomplete/temporary download workspace  |
| `DOWNLOADER_LIBRARY_DIR`              | `data/library` | App Library media root                   |
| `DOWNLOADER_PLEX_MUSIC_DIR`           | —              | Plex Music mount (optional)              |
| `DOWNLOADER_PLEX_VIDEO_DIR`           | —              | Plex Videos mount (optional)             |
| `DOWNLOADER_PLEX_MUSIC_DISPLAY_PATH`  | —              | Human-readable path shown in the UI      |
| `DOWNLOADER_PLEX_VIDEO_DISPLAY_PATH`  | —              | Human-readable path shown in the UI      |
| `DOWNLOADER_FRONTEND_DIST_DIR`        | —              | Built frontend served by FastAPI         |
| `DOWNLOADER_YT_DLP_BINARY`            | `yt-dlp`       | yt-dlp binary or path                    |
| `DOWNLOADER_FFMPEG_BINARY`            | `ffmpeg`       | FFmpeg binary or path                    |
| `DOWNLOADER_DOWNLOAD_CONCURRENCY`     | `2`            | Maximum concurrent jobs                  |
| `DOWNLOADER_ANALYSIS_TIMEOUT_SECONDS` | `90`           | URL analysis timeout                     |
| `DOWNLOADER_DOWNLOAD_TIMEOUT_SECONDS` | `3600`         | Download timeout                         |
| `DOWNLOADER_FFMPEG_TIMEOUT_SECONDS`   | `600`          | FFmpeg post-processing timeout           |

The Plex directories are optional mount points configured through Compose/environment.

## Smoke testing

Most automated checks use fake binaries and fixtures. They do not prove real yt-dlp, FFmpeg/ffprobe, or network behaviour; focused real-FFmpeg/ffprobe tests in a suitable environment are separate, and are not Compose/network evidence. For a short health check and permitted real-source test note, plus the manual isolated checklist, smoke script guidance, and container runtime checks, see [docs/SMOKE_TESTING.md](docs/SMOKE_TESTING.md). Historical reported results are recorded in [STATE.md](STATE.md); they are not a fresh acceptance result.
