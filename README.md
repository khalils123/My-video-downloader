# FastVideos Downloader + Podcast Studio

Flask downloader with an optional private podcast-to-reels workspace at `/studio/`.
The downloader's existing URLs, formats, photo posts, trimming, library, captions,
ZIP exports, duplicate detection and English/Urdu theme controls remain in place.
The studio is disabled by default and uses its own SQLite database, media directory,
Redis queue, authentication cookie, and worker processes.

**Deployment status.** This feature branch is a release candidate. It combines
the deployed Media Tools, SEO pages, mobile save behavior and watermark tools
with the reviewed downloader and Podcast Studio. See the [integration notes](docs/INTEGRATION.md)
for source provenance, API compatibility and remaining staging checks. See the [pre-production plan](docs/PREPRODUCTION.md)
for staging evidence, release gates, backup and rollback. The [final audit](docs/FINAL-RELEASE-AUDIT.md)
records the current release recommendation. The [deployment rehearsal](docs/DEPLOYMENT-REHEARSAL.md)
records restore and rollback evidence and the approved-window procedure.

For maintenance and recovery commands, start with the [consolidated administrator runbook](docs/ADMINISTRATOR-RUNBOOK.md). Production execution remains gated on explicit authorization.

## Studio workflow

1. Sign in and choose automatic suggestions or manual timestamp clipping. Upload once; every clip reuses that source.
2. An RQ worker validates media. Automatic mode uses local Faster-Whisper; manual mode needs no speech/model.
3. Highlight ranking proposes complete-sentence clips with configurable 5–180 second duration, topic focus and count. It is a heuristic, not a trained
   virality predictor. Exact file hashes open existing projects instead of processing again.
4. Use HH:MM:SS.mmm, timeline handles, player position or transcript sentences to edit ranges. Choose 9:16/16:9/1:1/4:5/source aspect, 720p/1080p, source-dimension quality or compression, branding and captions.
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
protect this boundary. Anonymous legacy downloader jobs/library entries are now browser-owned; configured Basic Auth keeps a shared private workspace. See the review for migration/rollback details.

Lossless H.264/AAC packet copying is available for compatible keyframe cuts without effects. Arbitrary cuts use precise re-encoding. Partial B-frame sources require precise mode.

See [the complete review](docs/REVIEW-2026-12.md) for findings, measurements, limitations and the production readiness assessment.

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

## Continuation audit

See [the tested repository continuation](docs/CONTINUATION-AUDIT.md) for fixes,
measured benchmark scope and outstanding production gates. Studio reads inherited
cgroup-v2 limits and cancels processing when its capacity lease is lost. Face
tracking supports OpenCV 4/5 with a bundled, hash-verified offline YuNet model;
[model provenance and license](studio/models/README.md) are included. Face tracking
is a heuristic, not speaker identification or overlapping-speech separation.
Public Media Tools and the private Studio workspace retain their separate policies.
