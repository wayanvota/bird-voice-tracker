# Verification

November 24, 2026.

- Seven local-mode automated tests pass: imports, corruption/duplicates, matching/abstention, correction/undo, merge/link/exclude, cancellation/failure, and silence.
- Hosted isolation script passes: account registration/login/logout/recovery; old-session revocation; per-session CSRF; origin rejection; separate account databases; cross-account media/export/correction/job denial; and independent duplicate detection.
- Browser preview passes: registration, one-time recovery-code display, real audio import, BirdNET analysis, species profiles, sign-out/in with persistent collection, anonymous separation, and narrow-screen sign-in without overflow. No JavaScript errors.
- Real WAV, M4A and MP3 analysis identified Black-capped Chickadee in the official BirdNET example. Transcoded versions produced possible-repeat links. This is a codec robustness check, not evidence of cross-day individual identity accuracy.

No independently labeled individual-bird evaluation or personal phone recording has been supplied. The individual matcher remains experimental. Hosted production smoke results are recorded in the deployment notes after release.

The continuous integration workflow runs local tests and the hosted isolation script on Python 3.12. Full real-model tests require the public BirdNET model download; test fixtures used for account isolation are explicitly synthetic.

Production checks passed at https://wayan.com/bird-tracker/ on November 24, 2026: HTTPS, scoped secure cookies, registration, real BirdNET inference on Linux, private audio playback, cross-account read/delete/export rejection, cross-origin mutation rejection, recording deletion, and logout revocation. Temporary QA accounts were removed after testing. Desktop browser rendering also passed.
