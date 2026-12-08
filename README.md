# FastVideos Downloader + Podcast Studio

Flask downloader with an optional private podcast-to-reels workspace at `/studio/`.
The downloader's existing URLs, formats, photo posts, trimming, library, captions,
ZIP exports, duplicate detection and English/Urdu theme controls remain in place.
The studio is disabled by default and uses its own SQLite database, media directory,
Redis queue, authentication cookie, and worker processes.

**Deployment status:** this branch is not deployed. Public GitHub source at
`aeb1eb4` differs from production: the live `/tools/` page and `/tools/api/*` routes
are absent here. Merge the additive module into the current production source
before deploying. Do not replace live `app.py` with this snapshot.

## Studio workflow

1. Sign in to the private dashboard and upload a video containing speech.
2. An RQ worker validates the media and transcribes it locally with Faster-Whisper.
3. Highlight ranking proposes non-overlapping 15–90 second clips from speech density,
   repeated topics, and question/explanation cues. It is a heuristic, not a trained
   virality predictor. Exact file hashes open existing projects instead of processing again.
4. Adjust clip boundaries, crop, 720p/1080p output, branding, captions and silence removal.
   Add manual clips and correct transcript text. Titles/descriptions/hashtags are editable.
5. Render and review previews, then export selected clips individually or in a ZIP
   with metadata. History persists across process restarts.

Animated ASS captions use word timings. Silence cuts remap captions to the new
output timeline. Framing estimates the speaking face using face detection and mouth
motion; it is not speaker identification/diarization and may follow the wrong face.
A manual horizontal crop is available. Original MKV/codec combinations may not play
in browsers; rendered previews are H.264/AAC MP4.

Metadata defaults to **extractive suggestions**, clearly labelled in the interface.
For actual generative titles/descriptions/hashtags, optionally install
`requirements-metadata.txt` and configure a local instruction-tuned GGUF model using
`STUDIO_LLM_MODEL`. No paid API is required. Model-generated claims require review.
Model weights and their license are chosen/downloaded by the operator; none are
committed. The optional GGUF path has not been validated with real model weights.

## Performance and isolation

- Studio crop, captions, branding, and silence concatenation share one video encode.
- Repeated identical render settings reuse files; repeated uploads reuse projects.
- Transcript results persist locally and invalidate when the speech model/settings version changes. RQ's standard forked worker loads its speech
  model per new analysis job; this does not promise a permanent GPU/model cache.
- CPU affinity/cgroup quotas, memory availability and CTranslate2 CUDA support
  select CPU threads, slots, model size and compute type. CUDA initialization falls
  back to CPU; GPU rendering is not enabled. One GPU transcription slot is allowed.
- Redis capacity leases bound studio work across worker instances. Delayed retries
  wait when capacity is busy. `STUDIO_MAX_CONCURRENT` caps the studio only; budget
  the existing downloader workers separately.
- Legacy FFmpeg defaults to two threads, yt-dlp to two concurrent fragments; both
  are configurable. Progressive-stream preference and retry/proxy behavior remain.
- Repeated URL preview metadata is cached in Redis for two minutes.
- Legacy rate limits now use shared Redis and ignore untrusted forwarded IP headers.
  Cleanup no longer deletes active legacy jobs because their creation time is old.
- Dedicated scheduled studio cleanup expires media after 48h of inactivity and
  retains history for 30 days after last state update. Interrupted jobs are marked
  retryable after six hours. Downloads do not immediately delete studio outputs.

This is a **single private operator workspace**: anyone with the studio password
can access all studio projects. It is not a public multi-tenant service. Login
throttling, signed expiring/revocable cookies, CSRF validation, safe file allowlists,
local-only media protocols, upload/queue/duration/disk limits and no-store responses
protect this boundary. The existing public downloader's access model is unchanged.

## Setup and verification

See [installation](docs/INSTALL.md), [source integration](docs/INTEGRATION.md),
[rollback](docs/ROLLBACK.md), and [validation/benchmarks](docs/VALIDATION.md).
Use Python 3.10+ (tested 3.12), Redis 6+ (tested with 7), FFmpeg with libx264/libass and DejaVu fonts.
Dependencies are split between the existing runtime, studio, and optional local LLM.
Secrets live outside this checkout. `.env.example` contains placeholders only.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-studio.txt -r requirements-dev.txt
# Dedicated disposable Redis only: these tests erase databases 14 and 15.
ALLOW_DISPOSABLE_REDIS=1 REDIS_PORT=16379 REDIS_DB=15 DOWNLOAD_DIR=/tmp/fv-tests VIDCAPTURE_WORKER=1 \
  .venv/bin/pytest -q
# Synthetic FFmpeg comparison (no production access):
PYTHONPATH=. .venv/bin/python scripts/benchmark.py
# Actual tiny.en transcription + RQ + FFmpeg; erases disposable DB 13:
ALLOW_DISPOSABLE_REDIS=1 REDIS_PORT=16379 PYTHONPATH=. \
  .venv/bin/python scripts/smoke_studio.py
```
