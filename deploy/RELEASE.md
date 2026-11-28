# Production release: November 24, 2026

App: https://wayan.com/bird-tracker/
Repository: https://github.com/wayanvota/bird-voice-tracker

Repository visibility changed from private to public on November 27, 2026, with an MIT license for application code. Hosted user collections remain private.
Initial application commit: 5f178a0

Hosted on the existing wayan.com server, under a dedicated non-login service account. No Render subscription or OpenAI API key was created. BirdNET inference runs on the server.

Service: `bird-voice-tracker.service`, enabled at boot, loopback port 8767. Release: `/opt/bird-voice-tracker/releases/20261124-web-v1`; current symlink: `/opt/bird-voice-tracker/current`; private data: `/var/lib/bird-voice-tracker`; model cache: `/var/cache/bird-voice-tracker`. Limits: one CPU, 1200 MB RAM. The existing homepage passed its HTTP health check after the scoped Apache proxy rule was added.

The first GitHub Actions run passed: https://github.com/wayanvota/bird-voice-tracker/actions/runs/45383842247 . Live tests passed real BirdNET species analysis, secure sessions, collection isolation, media access, deletion, and logout. All temporary QA accounts and recordings were removed. No personal local recordings were uploaded.

The app is open for registration with private collections and the pilot limits documented in README.md. Password recovery uses a one-time recovery code. Individual bird matches are experimental and need field validation. Existing host backup coverage has not been verified.
