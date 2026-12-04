# Downloader

Self-hosted web app that downloads audio and video from media URLs and saves them straight into your Plex Music and Videos folders or an app library. Supported audio outputs can embed text tags and track cover art.

**Status:** v0.1.0, a personal homelab release. Scope: [PRODUCT_SPEC.md](PRODUCT_SPEC.md). Design: [ARCHITECTURE.md](ARCHITECTURE.md).

<!-- Screenshot placeholder: add a New Download page screenshot here. -->

## Quick start

The container runs only as a numeric non-root UID/GID that you choose; there is no default and no root fallback. Create the data folders yourself first (a missing bind folder would be created as root by Docker), then put the IDs that own them into `.env`:

```bash
mkdir -p data/state data/staging data/library
id -u; id -g                   # e.g. your own user, or a dedicated service account
cp .env.example .env           # then set DOWNLOADER_UID and DOWNLOADER_GID (numbers, not 0)
docker compose up --build
```

- App: <http://localhost:8080>
- Health: <http://localhost:8080/api/v1/health>
- Persistent host folders (mounted by `compose.yml`): `./data/state/` (database), `./data/staging/` (temporary downloads), `./data/library/` (App Library media). They must be readable and writable by `DOWNLOADER_UID`/`DOWNLOADER_GID`.
- Optional Plex: uncomment the Plex `environment` and `volumes` examples in `compose.yml` and mount your writable Plex Music and Videos folders (see [Runtime user and permissions](#runtime-user-and-permissions)).

## Runtime user and permissions

Compose stops with a clear error if `DOWNLOADER_UID` or `DOWNLOADER_GID` is missing or empty. Keep them in the `.env` file next to `compose.yml` rather than in your shell, so `sudo docker compose` and every Compose command (`logs`, `down`, …) see them. Use plain decimal numbers: names such as `nobody` are not accepted. The ID does not need an account inside the container; HOME and the yt-dlp/Deno cache live in a throwaway folder under `/tmp`. At startup, before database migrations, the container refuses UID 0 or GID 0, values that are not plain decimal numbers, an effective UID/GID that differs from these values (so start it through `compose.yml`), and refuses a state folder or existing database file (`downloader.db` and its `-wal`/`-shm` files) that this ID cannot read and write. It never changes ownership or permissions itself, and it never starts with an empty database in place of an unreadable one.

**Upgrading an existing installation.** Older images ran as root, so `./data` is usually root-owned and the new container will refuse to start until you fix it:

1. Before running any Compose command with the new `compose.yml` (even `stop`), choose the UID/GID and add them to your existing `.env` next to `compose.yml`. Create the file if it does not exist. Keep the lines already there, such as `DOWNLOADER_BIND_ADDRESS`, and add exactly one line each:

   ```text
   DOWNLOADER_UID=<number>
   DOWNLOADER_GID=<number>
   ```

2. Wait until the Queue shows no queued or running jobs, then stop the app: `docker compose stop`.
3. In the folder that contains `compose.yml`, paste the whole block below into Bash. It runs in a subshell, so a failure ends only the block, not your terminal. It checks every step and stops at the first problem. In order, it:
   - reads and checks the IDs from `.env`;
   - requires the `downloader` container to be stopped with exit code 0;
   - requires `data/state/downloader.db` to exist;
   - creates a new, unique backup folder for this attempt;
   - copies the whole state set (`downloader.db` plus any `-wal`/`-shm` files) so the folder directly contains `downloader.db`, and compares each copied file;
   - only then gives the chosen ID the app's own three folders, nothing wider (no `chmod 777`), and builds and starts the app.

   If you run Docker with `sudo`, write `sudo docker` in the block too.

   ```bash
   (
     set -eu
     fail() { echo "UPGRADE STOPPED: $*" >&2; exit 1; }
     checked() { case $1 in "$PWD"/data/state-backup-?*) ;; *) fail "unexpected backup path '$1'" ;; esac; }
     [ -f compose.yml ] || fail "run this in the folder that contains compose.yml"
     uid=$(sed -n 's/^DOWNLOADER_UID=//p' .env) || fail "cannot read .env"
     gid=$(sed -n 's/^DOWNLOADER_GID=//p' .env) || fail "cannot read .env"
     case $uid in "" | 0* | *[^0123456789]*) fail "DOWNLOADER_UID in .env must be one plain non-root number" ;; esac
     case $gid in "" | 0* | *[^0123456789]*) fail "DOWNLOADER_GID in .env must be one plain non-root number" ;; esac
     stopped=$(docker inspect -f '{{.State.Running}} {{.State.ExitCode}}' downloader) || fail "cannot inspect the downloader container"
     [ "$stopped" = "false 0" ] || fail "downloader is not cleanly stopped (got '$stopped'); nothing was changed"
     sudo test -f data/state/downloader.db || fail "data/state/downloader.db not found; nothing was changed"
     backup=$(sudo mktemp -d "$PWD/data/state-backup-$(date +%F)-XXXXXX") || fail "cannot create a backup folder; nothing was changed"
     checked "$backup"
     sudo cp -a data/state/. "$backup/" || fail "copy failed; $backup is incomplete; data/state was not changed"
     for f in downloader.db downloader.db-wal downloader.db-shm; do
       if sudo test -e "data/state/$f"; then
         sudo cmp -s "data/state/$f" "$backup/$f" || fail "$f differs in $backup; data/state was not changed"
       fi
     done
     echo "BACKUP OK: $backup   (note this folder)"
     sudo chown -R "$uid:$gid" data/state data/staging data/library || fail "chown failed; the backup is $backup"
     docker compose up -d --build || fail "start failed; the backup is $backup"
     echo "UPGRADE STARTED; backup: $backup"
   )
   ```

   Go on only if the last line is `UPGRADE STARTED`. After `UPGRADE STOPPED`, nothing after the failed check ran; fix the reported problem and paste the block again (each attempt makes a new backup folder).
4. Check `docker compose logs downloader`, the health URL, your history and Library, and the write check on the Settings page.

Rollback: this change adds no database migration, so the previous version can open the same database; a root container can still read the files. Stop the app (`docker compose stop`), then start the previous version. Restore the backup only if the database itself was damaged, and only while the app is stopped. Set `backup=` to the folder printed as `BACKUP OK`, then paste the whole block. It fails closed in the same way. It accepts only a `data/state-backup-*` folder here that directly contains `downloader.db`, and requires `docker inspect` to succeed and report the `downloader` container as exactly `exited`; any other status, a missing container or an inspect error stops it before anything is copied or moved. Do not remove the container (`docker compose down`, `docker rm`) during the rollback, and if you run Docker with `sudo`, write `sudo docker` in the block too. It copies the backup into a new sibling folder and compares the files there, while the live `data/state` stays untouched. Only then does it move `data/state` aside (nothing is deleted) and move the verified copy into place:

```bash
(
  set -eu
  backup='/path/to/data/state-backup-…'   # the folder printed as BACKUP OK
  fail() { echo "RESTORE STOPPED: $*" >&2; exit 1; }
  checked() { case $1 in "$PWD"/data/state-"$2"-?*) ;; *) fail "unexpected path '$1'" ;; esac; }
  [ -f compose.yml ] || fail "run this in the folder that contains compose.yml"
  checked "$backup" backup
  case $backup in */..*) fail "backup path must not contain '..'" ;; esac
  sudo test -f "$backup/downloader.db" || fail "no downloader.db directly in $backup; data/state was not changed"
  cstatus=$(docker inspect -f '{{.State.Status}}' downloader) || fail "cannot inspect the downloader container (missing container, or Docker needs sudo?); data/state was not changed"
  [ "$cstatus" = exited ] || fail "downloader must be stopped (status exited), got '$cstatus'; data/state was not changed"
  new=$(sudo mktemp -d "$PWD/data/state-restore-XXXXXX") || fail "cannot create a restore folder; data/state was not changed"
  checked "$new" restore
  sudo cp -a "$backup/." "$new/" || fail "copy failed; data/state was not changed; $new can be deleted"
  for f in downloader.db downloader.db-wal downloader.db-shm; do
    if sudo test -e "$backup/$f"; then
      sudo cmp -s "$backup/$f" "$new/$f" || fail "$f differs in $new; data/state was not changed"
    fi
  done
  aside=$(sudo mktemp -d "$PWD/data/state-replaced-XXXXXX") || fail "cannot create a set-aside folder; data/state was not changed"
  checked "$aside" replaced
  sudo mv data/state "$aside/state" || fail "could not move data/state aside; check that data/state is still in place before starting the app"
  if ! sudo mv "$new" data/state; then
    echo "RESTORE FAILED after moving the live state aside. Do not start the app. Put it back with: sudo mv '$aside/state' data/state" >&2
    exit 1
  fi
  echo "RESTORE OK: data/state now comes from $backup; the previous state is kept in $aside/state"
)
```

Start the app only after `RESTORE OK`. After `RESTORE STOPPED` the live `data/state` is unchanged unless the message says otherwise; after `RESTORE FAILED`, run the printed `sudo mv` command and confirm `data/state/downloader.db` exists before starting anything.

Running the old root image again creates root-owned files, and a restored folder is root-owned. Before the next upgrade, give the chosen ID the folders again (`sudo chown -R UID:GID data/state data/staging data/library`, as in step 3).

**Plex folders.** Do not change the ownership of your Plex libraries. Give the chosen ID write access to the two Plex target folders only, for example through a group that Plex also uses: either use that group as `DOWNLOADER_GID`, or add its number with the commented `group_add` example in `compose.yml`, and give the group write permission on the target folders (`chmod g+w`; `g+s` keeps new subfolders in the group). New files are created world-readable, so Plex can read them. Files and folders the old root container created under the Plex targets stay root-owned. Deleting them from the app, or a Retry that writes into such an existing app-created folder (for example `Title [job-…]`), may fail. Fix only that app-created subfolder yourself (for example `sudo chown -R UID:GID '/srv/media/music/Title [job-…]'`), never the Plex library as a whole.

**Fedora / SELinux.** If SELinux blocks a bind mount, the startup check and the Settings write check report it as missing access. Add `:Z` to the app's own private mounts (`./data/...:/data/state:Z`); never use `:Z` on Plex folders shared with other services; use `:z` or an existing shared label there instead.

**Rootless Podman.** Container IDs are mapped to your subordinate ID range, so container UID 1000 is not host UID 1000. Either keep the IDs aligned (`userns_mode: "keep-id"`) or set ownership inside the mapping with `podman unshare chown`.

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

Required for Compose: a `.env` file with `DOWNLOADER_UID` and `DOWNLOADER_GID` (see [Quick start](#quick-start); template: [.env.example](.env.example)).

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

The Plex directories are optional mount points configured through Compose/environment. App settings reach the container through `environment:` under the `downloader` service in `compose.yml` (state, staging and library dirs set to `/data/state`, `/data/staging`, `/data/library`, backed by the `./data/...` host folders; Plex values are commented examples), and the image sets `DOWNLOADER_FRONTEND_DIST_DIR`. `DOWNLOADER_BIND_ADDRESS`, `DOWNLOADER_PORT`, `DOWNLOADER_UID` and `DOWNLOADER_GID` are different: they come from the project `.env` file or your shell, only feed the Compose `ports:` mapping and `user:`, and are not app settings.

## Development

Setup, checks, repository layout and deployment internals: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## License

GPL-3.0-or-later; see [LICENSE](LICENSE). Third-party attributions, including Simple Icons, are listed in [NOTICE](NOTICE).
