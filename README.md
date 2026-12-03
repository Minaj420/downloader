# Downloader

Self-hosted web app that downloads audio and video from media URLs and saves them straight into your Plex Music and Videos folders or an app library. Supported audio outputs can embed text tags and track cover art.

**Status:** v0.1.0, a personal homelab release. Scope: [PRODUCT_SPEC.md](PRODUCT_SPEC.md). Design: [ARCHITECTURE.md](ARCHITECTURE.md).

<!-- Screenshot placeholder: add a New Download page screenshot here. -->

## Quick start

```bash
docker compose up --build
```

- App: <http://localhost:8080>
- Health: <http://localhost:8080/api/v1/health>
- Persistent host folders (mounted by `compose.yml`): `./data/state/` (database), `./data/staging/` (temporary downloads), `./data/library/` (App Library media).
- Optional Plex: uncomment the Plex `environment` and `volumes` examples in `compose.yml` and mount your writable Plex Music and Videos folders.

## Features

- Analyze a URL, then download a single item or choose items from a playlist/album; for a long source the first 25 items are analyzed and shown.
- Audio or video mode with quality choices derived from the source; conversion profiles are MP3, M4A, Opus, FLAC, WAV and MP4.
- New audio files in supported formats (MP3, M4A, FLAC, Opus and Ogg Vorbis; Ogg Vorbis is not a conversion profile above) can embed text tags and, when a valid track thumbnail exists and no front cover is present, cover art; an existing front cover is kept. Video, WAV and unsupported containers are not tagged, and artwork is not guaranteed.
- Save to the App Library (default), Plex Music (audio only) or Plex Videos (video only); a Plex destination is selectable only when configured and the startup write check passed.
- Optional extra physical copy in the App Library for Plex downloads (`Keep a copy in App Library`).
- Plex Music: by default each new audio download gets its own folder, `Title [job-…]` for a single download or `Track Title [item-…]` per collection track. For a collection, the checkbox `Save selected tracks to one album folder` (off by default) puts the selected tracks in one `Title [job-…]` folder. Plex Videos files go directly into the target root. The app triggers no Plex scan.
- Live Queue and Activity with Cancel and Retry, plus Clear History. An interrupted job is not resumed automatically; use Retry.
- Library with size, download date and path. **Remove from Library** keeps the file; confirmed **Delete File** removes one chosen physical copy and is blocked for files shared by several entries.
- Read-only Settings page with effective configuration, destination status and the startup write-check result; the browser remembers your last format/quality choice.

Verification note (not a feature): in a homelab, a Plex Music library scan was verified once. Files were written to both Plex targets, but no Plex Videos scan has been verified; do not assume the Music result applies to Videos.

## Security

There is no application login. Use it on loopback or a trusted private network such as Tailscale, and never expose it publicly. Compose binds to `127.0.0.1` by default; to reach it from other devices:

```bash
DOWNLOADER_BIND_ADDRESS=100.x.y.z docker compose up -d   # Tailscale IP
DOWNLOADER_BIND_ADDRESS=0.0.0.0 docker compose up -d     # trusted private networks only
```

Never use `0.0.0.0` on a network you do not fully trust. You can also set `DOWNLOADER_BIND_ADDRESS` and the host-side `DOWNLOADER_PORT` in a `.env` file next to `compose.yml`.

## Configuration

Optional: if you have no `.env` yet, run `cp .env.example .env` (template: [.env.example](.env.example)).

All app settings are environment variables with the `DOWNLOADER_` prefix (defaults below are the app's own):

| Variable                                       | Default        | Purpose                                   |
| ---------------------------------------------- | -------------- | ----------------------------------------- |
| `DOWNLOADER_STATE_DIR`                         | `data/state`   | SQLite database location                  |
| `DOWNLOADER_STAGING_DIR`                       | `data/staging` | Incomplete/temporary download workspace   |
| `DOWNLOADER_LIBRARY_DIR`                       | `data/library` | App Library media root                    |
| `DOWNLOADER_PLEX_MUSIC_DIR`                    | —              | Plex Music mount (optional)               |
| `DOWNLOADER_PLEX_VIDEO_DIR`                    | —              | Plex Videos mount (optional)              |
| `DOWNLOADER_PLEX_MUSIC_DISPLAY_PATH`           | —              | Human-readable path shown in the UI       |
| `DOWNLOADER_PLEX_VIDEO_DISPLAY_PATH`           | —              | Human-readable path shown in the UI       |
| `DOWNLOADER_FRONTEND_DIST_DIR`                 | —              | Built frontend served by FastAPI          |
| `DOWNLOADER_YT_DLP_BINARY`                     | `yt-dlp`       | yt-dlp binary or path                     |
| `DOWNLOADER_FFMPEG_BINARY`                     | `ffmpeg`       | FFmpeg binary or path                     |
| `DOWNLOADER_FFPROBE_BINARY`                    | `ffprobe`      | ffprobe binary or path                    |
| `DOWNLOADER_DOWNLOAD_CONCURRENCY`              | `2`            | Maximum concurrent jobs                   |
| `DOWNLOADER_ANALYSIS_TIMEOUT_SECONDS`          | `90`           | URL analysis timeout                      |
| `DOWNLOADER_DOWNLOAD_TIMEOUT_SECONDS`          | `3600`         | Download timeout                          |
| `DOWNLOADER_FFMPEG_TIMEOUT_SECONDS`            | `600`          | FFmpeg post-processing timeout            |
| `DOWNLOADER_FFMPEG_CONVERSION_TIMEOUT_SECONDS` | `3600`         | FFmpeg conversion timeout                 |
| `DOWNLOADER_FFPROBE_TIMEOUT_SECONDS`           | `30`           | ffprobe timeout                           |
| `DOWNLOADER_QUEUE_POLL_INTERVAL_SECONDS`       | `1`            | Queue polling interval                    |
| `DOWNLOADER_PROGRESS_MIN_INTERVAL_SECONDS`     | `0.25`         | Minimum interval between progress updates |

The Plex directories are optional mount points configured through Compose/environment. App settings reach the container through `environment:` under the `downloader` service in `compose.yml` (state, staging and library dirs set to `/data/state`, `/data/staging`, `/data/library`, backed by the `./data/...` host folders; Plex values are commented examples), and the image sets `DOWNLOADER_FRONTEND_DIST_DIR`. `DOWNLOADER_BIND_ADDRESS` and `DOWNLOADER_PORT` are different: they come from the project `.env` file or your shell, only feed the Compose `ports:` mapping, and are not app settings.

## Development

Setup, checks, repository layout and deployment internals: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## License

GPL-3.0-or-later; see [LICENSE](LICENSE). Third-party attributions, including Simple Icons, are listed in [NOTICE](NOTICE).
