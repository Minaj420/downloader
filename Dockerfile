# syntax=docker/dockerfile:1

# ---- Frontend build ---------------------------------------------------------
FROM node:24-slim AS frontend-build

WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Backend runtime --------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/pyproject.toml backend/alembic.ini ./
COPY backend/app ./app
COPY backend/migrations ./migrations

# yt-dlp's YouTube extraction needs a JS runtime (Deno >= 2.3.0, auto-detected)
# plus the yt-dlp-ejs companion, which the `default` extra installs. Deno comes
# from the official multi-arch binary image, pinned. See
# https://github.com/yt-dlp/yt-dlp/wiki/EJS
COPY --from=denoland/deno:bin-2.9.8 /deno /usr/local/bin/deno

RUN pip install --no-cache-dir . && pip install --no-cache-dir "yt-dlp[default]==2026.11.23"

# Fail the build early if a runtime piece is missing.
RUN deno --version \
    && yt-dlp --version \
    && python -c "import importlib.metadata as m; print('yt-dlp-ejs', m.version('yt-dlp-ejs'))"

COPY --from=frontend-build /build/dist ./frontend_dist

# Runtime identity (ARCHITECTURE.md §26): there is deliberately no USER and no
# default identity. Compose must run the container as the owner's numeric
# non-root UID/GID; such an ID usually has no passwd entry, so HOME and the
# yt-dlp/Deno cache point to a private, throwaway directory under /tmp.
ENV DOWNLOADER_STATE_DIR=/data/state \
    DOWNLOADER_STAGING_DIR=/data/staging \
    DOWNLOADER_LIBRARY_DIR=/data/library \
    DOWNLOADER_FRONTEND_DIST_DIR=/app/frontend_dist \
    HOME=/tmp/downloader-home \
    XDG_CACHE_HOME=/tmp/downloader-home/.cache

# Start script, run as the container user (never as a root entrypoint). Before
# Alembic opens the database it refuses UID 0 or GID 0, DOWNLOADER_UID/GID
# values from Compose that are not plain decimal numbers (Docker would resolve
# names such as nobody) or that differ from the effective IDs, and an unusable state
# directory/database (for example a root-owned database left by an older
# root container), instead of letting SQLite fall back to read-only access.
# It never changes ownership or permissions. Its final `exec` makes uvicorn
# PID 1 so it receives SIGTERM directly. The bounded HTTP graceful wait stops
# an open SSE stream from blocking lifespan shutdown (queue drain/settlement);
# it is not a timeout for that settlement.
COPY --chmod=0755 <<'EOF' /usr/local/bin/downloader-start
#!/bin/sh
set -eu
uid=$(id -u)
gid=$(id -g)
fail() {
  echo "downloader: $*" >&2
  exit 1
}
if [ "$uid" = 0 ] || [ "$gid" = 0 ]; then
  fail "refusing to run as UID $uid / GID $gid; set DOWNLOADER_UID and DOWNLOADER_GID to a numeric non-root UID/GID (see README)"
fi
check_id() {
  case $2 in
    "" | 0* | *[!0123456789]*)
      fail "$1 must be a plain decimal non-root number from compose.yml/.env, not a name, empty or 0 (see README)"
      ;;
  esac
}
check_id DOWNLOADER_UID "${DOWNLOADER_UID-}"
check_id DOWNLOADER_GID "${DOWNLOADER_GID-}"
if [ "$uid" != "$DOWNLOADER_UID" ] || [ "$gid" != "$DOWNLOADER_GID" ]; then
  fail "running as UID $uid / GID $gid, but DOWNLOADER_UID/DOWNLOADER_GID say $DOWNLOADER_UID:$DOWNLOADER_GID; start it through compose.yml (see README)"
fi
state=${DOWNLOADER_STATE_DIR:-/data/state}
db="$state/downloader.db"
if [ ! -d "$state" ]; then
  fail "state directory $state is missing; create and mount it before startup (see README)"
fi
if [ ! -r "$state" ] || [ ! -w "$state" ] || [ ! -x "$state" ]; then
  fail "UID $uid / GID $gid cannot read and write the state directory $state (SQLite also creates its WAL files there); fix the host folder ownership (see README)"
fi
for f in "$db" "$db-wal" "$db-shm"; do
  if [ -e "$f" ] || [ -L "$f" ]; then
    if [ ! -f "$f" ] || [ ! -r "$f" ] || [ ! -w "$f" ]; then
      fail "UID $uid / GID $gid cannot read and write the existing database file $f; startup stops so the existing database is not ignored; fix the host file ownership (see README)"
    fi
  fi
done
mkdir -p -m 700 "$HOME"
mkdir -p -m 700 "$XDG_CACHE_HOME"
if [ ! -w "$HOME" ] || [ ! -w "$XDG_CACHE_HOME" ]; then
  fail "temporary HOME $HOME is not writable for UID $uid / GID $gid"
fi
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port 8080 --timeout-graceful-shutdown 5
EOF

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/health', timeout=3)"]

CMD ["downloader-start"]
