# Initial implementation validation — 2026-12-08

For the subsequent full review, fixes and current results, see [REVIEW-2026-12.md](REVIEW-2026-12.md).

## Scope and release status

Source baseline: `khalils123/My-video-downloader` commit `aeb1eb4` (main).
Development branch: `feat/podcast-studio`. No production deployment or VPS changes.
The initial publication dry run returned HTTP 403; access was subsequently corrected and a816b3d was pushed. Local test results do not establish GitHub Actions status.

The original 54 tests passed before changes. All 88 tests passed in the final verification (42.57s). The expanded suite covers existing
behavior plus auth/CSRF/revocation/throttling, size limits, upload deduplication,
clip validation, cache reuse, export preview guards, transcript edits, private file
access, retention, worker admission, and legacy cleanup/cache fixes. Tests use a
separate disposable Redis instance on port 16379 and explicit deletion opt-in.

## Actual media and browser checks

- Real Redis/RQ workers processed 61.8 seconds of locally generated English speech
  through Faster-Whisper `tiny.en` on CPU/int8. Analysis took 8.50s with model weights
  cached; the full analysis/preview/720p/1080p smoke flow took 31.0s.
- FFprobe verified 20-second outputs at 720×1280 and 1080×1920. ZIP creation passed.
  The static source exercises tracking's no-face fallback, not real speaker accuracy.
- A separate real FFmpeg test removed a five-second silence from a 30-second source,
  producing 25.253s output. Caption timing remapping and audio/video concat passed.
- Headless Chromium tested sign-in, dashboard/history, playable preview, editing,
  invalidation of old previews, rejection of export without a current preview,
  logout and private API denial. Desktop 1440px and mobile 390px checks passed with
  no JavaScript page errors or horizontal mobile overflow.
- Python compilation, JavaScript syntax, shell syntax, dependency consistency and
  Git whitespace checks passed.

Detailed measured data are in `smoke-result.json`, `benchmark.json`, and
`transcription-benchmark.json`. The temporary paths in smoke-result.json are
workspace artifacts, not production paths or portable project assets.

## Encoding comparison

The reproducible script creates a 20-second 1280×720 synthetic test source, then
compares sequential crop + subtitle encodes with a combined single encode at both
resolutions. Both use libx264, veryfast and CRF 20; the baseline uses automatic
encoder threads, while optimized settings use a two-thread budget. Three timed
runs per variant are recorded, with medians below. Baseline has two lossy passes;
this is not a visual quality equivalence claim. The old app's canvas is 720p;
1080p is an equivalent two-pass comparison, not an existing production feature.

| Workload | Reference median | Optimized median | Time reduction |
| --- | ---: | ---: | ---: |
| 720p encode | 12.556s | 6.463s | 48.5% |
| 1080p encode | 23.597s | 13.580s | 42.5% |
| Transcription settings | 4.459s | 3.448s | 22.7% |

Encoding measurements were repeated without concurrent test or media jobs. These
are local 2-CPU/8-GiB workspace measurements, not a promise of production speed.

The transcription script compares Faster-Whisper beam=5/no VAD with beam=1/VAD,
using cached `tiny.en` weights and a warmed model on the same synthetic speech.
It does **not** benchmark the previous optional openai-whisper CLI. Decode speed
tradeoffs need accuracy review on actual podcasts; output transcripts are retained
in the JSON for comparison.

No real yt-dlp/network throughput measurement was performed: network/source throttling
and Contabo connectivity are unavailable in this workspace. The short preview cache
and bounded fragment concurrency are implemented and tested, not assigned an
invented download-speed improvement.

## Remaining deployment checks

- Reconcile live-only `/tools/*` source; run those API contracts and every production
  tool against staging, including Android upload/process/status/download.
- Validate real multi-speaker footage, framing transitions, music/noise, long shows,
  speech languages, subtitle readability, browsers/codecs and transcription accuracy.
- Install and validate a licensed local GGUF model for generative metadata. The
  default path produces labelled extractive suggestions; real GGUF generation is
  not validated in this environment.
- GPU initialization and CPU fallback code are present; no GPU hardware was available.
- Benchmark on Contabo with the previous release, identical licensed media, fixed
  settings and warm models; include peak RAM/CPU and concurrent downloader load.
- Configure real secrets/TLS, Redis isolation, disk capacity, upload limits, model
  cache, service ownership and cleanup timer; rehearse backups and rollback.
- Validate GitHub CI after repository write access is granted. Billing/startup failures
  seen in the earlier Android repository are an account/workflow concern; this local
  website test run does not resolve or verify those GitHub failures.
