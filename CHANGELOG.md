# Changelog

## Unreleased

- The app now shows Subtract branding: header logo, browser tab favicon and title, and the user-facing product name. Existing installation settings and data are preserved.
- Docker installs now pin yt-dlp 2026.11.23, so image builds use a consistent yt-dlp version.
- Fresh Docker builds no longer return HTTP 500 on the app and health endpoints: FastAPI 0.165.1 is now paired with opentelemetry-api 1.45.3, and CI checks the health of the real built image.
