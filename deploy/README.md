# Hosted deployment

Run a single Python worker process behind an HTTPS reverse proxy. The service file targets an existing Linux host; no paid API or Render service is required. Filesystem isolation uses a randomly generated account ID selected only from an authenticated session. Each account gets its own SQLite database and audio directory, outside the web root.

Required settings:

- `BIRD_TRACKER_HOSTED=1`
- `BIRD_TRACKER_DATA`: durable private application directory
- `BIRDNET_APP_DATA`: writable model cache, shared across accounts without storing recordings
- `BIRD_TRACKER_ORIGIN`: exact public HTTPS origin
- `BIRD_TRACKER_HOSTS`: comma-separated expected Host values
- `BIRD_TRACKER_COOKIE_PATH`: public app path, such as `/bird-tracker`
- `BIRD_TRACKER_SECURE_COOKIE=1`

The root application URL must have a trailing slash. Frontend asset/API links are relative so the app can be served below a path. Preserve cookies and forward the client IP through the trusted loopback proxy. Do not expose the Python port directly. Use one worker because the queue and model locks are in-process. The reverse proxy must strip `/bird-tracker/` when forwarding.

Default limits: 100 MB / 10 minutes per upload, 500 MB per account, 10 GB across collections, two simultaneous uploads, eight queued/running analyses, two pending analyses per account, twenty analysis submissions per account/day, fifteen imports per account/hour, and 500 registered accounts. Registration and login are rate limited. The first release supports a modest public pilot, not unlimited scale.

Passwords use salted scrypt. Session cookies are HttpOnly, Secure, SameSite=Strict; database session tokens and recovery codes are hashed. Recovery rotates the recovery code and revokes prior sessions. Store the recovery code at registration; there is no email reset service. Data remains private to the account at the application layer; server administrators can access hosted data. Logs omit access paths to avoid retaining recording/profile IDs.

Backups: stop the service before copying the entire application data directory, or use SQLite's backup API for each account plus a consistent audio backup. Existing host-level backup coverage must be independently verified before making a backup guarantee. A persistent Render disk would be required if moving this SQLite/audio deployment to Render. No Render resource is provisioned by this repository.

Updates: install into a new release directory, run checks, switch the `current` symlink and restart only `bird-voice-tracker`. Roll back by restoring the prior symlink and restarting the service. The Apache rule block can be removed independently; do not replace unrelated site rules. The bootstrap script is specific to the first deployment and is not a general migration tool.
