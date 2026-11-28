# Bird Voice Tracker

A web application for importing phone audio, identifying likely species, and attempting to follow individual birds across recordings.

**Web app:** https://wayan.com/bird-tracker/

Create a username and password to start a private collection. Save the recovery code shown during registration: it is the only password-reset method. Each account has a separate database and audio directory. The application runs BirdNET and acoustic comparisons on the hosting server, without an OpenAI API or per-call AI fee.

Hosted limits: 100 MB / 10 minutes per file, 500 MB of storage per account, and 20 analysis submissions per day. Uploaded recordings are not public and are not used to train models. Server administrators can access hosted data. Delete recordings from their detail view to remove stored audio and associated encounters.

## Web deployment

The app runs as a dedicated resource-limited service behind wayan.com's HTTPS server. Configuration, resource limits, and rollback instructions are in [deploy/README.md](deploy/README.md). Persistent data stays outside both the repository and web root. The source repository contains no user recordings, account credentials, or local collection databases.

The local desktop mode remains available below. The `BIRD_TRACKER_HOSTED` setting enables authenticated multi-user operation; leave it unset for loopback-only desktop use.

## Run locally

Double-click **Start Bird Voice Tracker.command** in this folder. It opens [Bird Voice Tracker](http://127.0.0.1:8765) in your browser. Keep its Terminal window open; Control-C stops it. Your collection persists between sessions.

1. Record bird audio using your usual phone app and transfer the files to your Mac.
2. Choose files or drag them into the import area. Add a recording date and optional place, then import.
3. Select **Analyze** beside each recording.
4. Open **Birds** to see species-named provisional profiles and their encounter histories.
5. Open a profile to compare recordings. Correct species, rename, separate, link, exclude, or merge encounters when needed.

Missing dates remain unknown. File modification times are not treated as recording dates. Supported inputs are formats decodable by the bundled FFmpeg, including WAV, M4A/AAC, MP3, and FLAC. Import limits: 250 MB and 30 minutes per file.

For an example, import `examples/soundscape.wav`. It comes from the official BirdNET repository, not from Wayan's recordings. Its capture date is unknown. It is not imported automatically into your collection.

## How it works

BirdNET 2.4 runs locally through LiteRT and predicts species for nonoverlapping three-second windows. Low-scoring windows are skipped; uncertain species remain unknown. Strong simultaneous species predictions flag possible overlap and withhold automatic identity matching.

The individual matcher combines normalized BirdNET embeddings (65%) with spectral/modulation similarity (35%). It compares same-species exemplars, requires a minimum similarity and separation from alternatives, then links a candidate or abstains. Defaults are 0.91 similarity and 0.04 separation; change them under Matching settings. Scores are not calibrated probabilities.

**This is an experimental similarity tracker, not a validated individual-recognition model.** BirdNET is trained for species recognition. Similar songs from different individuals may be merged; different calls from one bird may be split. Three-second windows are candidate excerpts, not precise song boundaries. Distinct singers of the same species within one window cannot be separated. No guarantee of the study's reported accuracy is made.

Corrections change the local collection and future exemplar comparisons. They do not retrain BirdNET. A species correction flags the profile for review and temporarily removes it from automatic matching. Reviewing it restores eligibility. Internal IDs remain stable.

Undo covers correction operations until the next completed analysis or recording deletion; these operations clear the undo stack. Deleted recordings cannot be restored through undo. Reanalysis of completed recordings is intentionally disabled in this version to preserve corrected history. Manual selection of missed, nonoverlapping excerpts up to three seconds is available inside a recording.

## Storage and privacy

Originals, normalized playback copies, feature vectors, dates, profiles, and corrections are stored under `data/` in this project. Audio processing does not upload recordings. Model installation downloads public weights into the BirdNET application cache. In desktop mode, the service listens only on `127.0.0.1`, validates hosts, and requires a per-launch token for mutations. Hosted mode requires an authenticated account and session-specific CSRF token for mutations.

Back up the entire `data/` directory while the app is stopped to preserve your collection. CSV and JSON exports include observations and source references, not audio files. Exporting an audio archive and model-version reanalysis are future work. Recording deletion removes both app-managed copies and associated events; it never deletes the source file you imported from your phone.

## Installation and development

Python 3.12 and uv are recommended. From this directory:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8765
```

For tests, install pytest and httpx into the environment, then run `.venv/bin/python -m pytest -q`. Run `.venv/bin/python tests/hosted_check.py` separately for authentication and cross-account isolation checks. Tests use an isolated temporary database and do not touch your collection. `BIRD_TRACKER_DATA` can set a separate application data directory.

The application is a FastAPI service, SQLite database, Python worker, and static browser interface. `engine.py` isolates species inference and matching. Dependencies are pinned in `requirements.txt`; `requirements-lock.txt` records the installed transitive versions. No API key or paid service is required.

## Sources and licenses

Bird Voice Tracker application code is released under the [MIT License](LICENSE), copyright 2026 Wayan Vota. Third-party dependencies, example assets, and model weights retain their own licenses. The application license does not relicense BirdNET model weights.

- [BirdNET Python library](https://github.com/birdnet-team/birdnet): MIT-licensed library. Species model and example sources listed in `examples/SOURCES.md`.
- [BirdNET 2.4 model release](https://zenodo.org/records/15050749), by Stefan Kahl, Connor Wood, and Holger Klinck: licensed under [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). The app downloads and uses the weights without modifying them. Noncommercial use requires attribution; commercial use needs separate permission. Downloading weights separately does not remove these restrictions.
- [Individual acoustic recognition study](https://www.nature.com/articles/s41592-026-03303-7): motivation, not the implemented identity model. The ovenbird-specific network is not used in this version.

See [TESTING.md](TESTING.md) for the verification record and remaining limitations.
