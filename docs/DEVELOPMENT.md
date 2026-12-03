# Development guide

Developer-oriented material moved out of the [README](../README.md).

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
├── STATE.md               # current state, next task and open decisions
├── Dockerfile             # multi-stage build (frontend + backend + yt-dlp + ffmpeg)
├── compose.yml            # single-container deployment with persistent volumes
├── docs/
│   ├── WORKFLOW.md
│   ├── DEVELOPMENT.md     # this guide
│   ├── SMOKE_TESTING.md   # manual real-runtime smoke guidance
│   └── security/          # security review records
├── scripts/               # helper scripts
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

## Smoke testing

Most automated checks use fake binaries and fixtures. They do not prove real yt-dlp, FFmpeg/ffprobe, or network behaviour; focused real-FFmpeg/ffprobe tests in a suitable environment are separate, and are not Compose/network evidence. For a short health check and permitted real-source test note, plus the manual isolated checklist, smoke script guidance, and container runtime checks, see [SMOKE_TESTING.md](SMOKE_TESTING.md). Historical reported results are recorded in [STATE.md](../STATE.md); they are not a fresh acceptance result.

## AI-assisted workflow

This project is developed with Claude Code and OpenCode. Changes get an independent cross-family review. The owner accepts applicable app-affecting changes with a Docker Compose smoke test: runtime-affecting changes before the task closes, UI-only changes may be batched. Documentation-only changes do not require it. Some internal files are written in Turkish.

- [AGENTS.md](../AGENTS.md): working rules for AI agents.
- [CLAUDE.md](../CLAUDE.md): Claude Code entry point.
- `.claude/`: Claude Code settings and mode files.
- `.opencode/` and [opencode.json](../opencode.json): OpenCode configuration.
- [scripts/claude-agent.sh](../scripts/claude-agent.sh), [scripts/claude-review.sh](../scripts/claude-review.sh), [scripts/claude-watch.sh](../scripts/claude-watch.sh): Claude wrapper and log watcher (logs go to ignored `tmp/claude/`).
- [STATE.md](../STATE.md): Turkish working state.
- [ARCHITECTURE.md](../ARCHITECTURE.md): technical architecture.
- [PRODUCT_SPEC.md](../PRODUCT_SPEC.md): product scope.
- [WORKFLOW.md](WORKFLOW.md): roles, task loop, review and smoke timing (Turkish).
