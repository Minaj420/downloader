# Changelog

## Unreleased

- The app now shows Subtract branding: header logo, browser tab favicon and title, and the user-facing product name. Existing installation settings and data are preserved.
- Docker installs now pin yt-dlp 2026.11.23, so image builds use a consistent yt-dlp version.
- Fresh Docker builds no longer return HTTP 500 on the app and health endpoints: FastAPI 0.165.1 is now paired with opentelemetry-api 1.45.3, and CI checks the health of the real built image.
- Docker Compose now runs the app only as the numeric non-root user you set with `DOWNLOADER_UID` and `DOWNLOADER_GID` in `.env`; there is no default. The container refuses to start as root or when it cannot read and write the existing database. Existing installations must stop the app, back up `data/state` and give the chosen ID ownership of the `data` folders before upgrading (see README).
