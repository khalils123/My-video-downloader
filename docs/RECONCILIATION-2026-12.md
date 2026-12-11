# Reconciled release validation

The release integrates the deployed Flask Media Tools, SEO routes, mobile save
behavior, watermark processing and metadata utilities with the reviewed Podcast
Studio branch. The logs and media used for validation remain in the private
workspace. Production data, backups, settings and service processes were left
untouched.

## Local verification

- Full suite: **168 passed in 57.05 seconds**, including the 16 backup helper
  tests. The focused reconciliation suite separately ran **17 tests in 11.68
  seconds**. The media matrix exercised queued compression, editing, conversion,
  enhancement, denoise, thumbnail and GIF jobs and the standalone metadata CLI.
  The editor regression verifies that a one-second selection at 2× speed
  produces about half a second of rotated video.
- The application suite ran against a separate Redis server bound to an
  ephemeral loopback port. The launcher verified the process ID before enabling
  destructive test fixtures. No production Redis instance or database was used.
- Real FFmpeg checks verified the Media Tools queue and download flow, Studio
  output in five aspects, 30-frame CFR cut precision, packet-identical lossless
  clipping, rejection of non-keyframe lossless cuts, corrupted and silent input,
  VFR timestamps on a rotated input, and silence removal with caption remapping.
  The silence fixture rendered at 25.516 seconds from a 30-second source.
- Real Redis/RQ, Faster-Whisper `tiny.en` and FFmpeg processed 61.78 seconds of
  generated English speech. The final browser-smoke fixture produced 17
  transcript segments, two 20-second exports at 720×1280 and 1080×1920, and a
  ZIP. Analysis took 5.33 seconds and the full workflow took 18.47 seconds.
- Headless Chromium exercised the combined homepage, SEO and Media Tools page,
  English/Urdu controls, desktop and mobile layouts, Studio login and history,
  playable source and preview, timecode and trim interactions, preview
  invalidation, export guard and logout. No JavaScript page errors were reported.
- The guarded yt-dlp downloader fetched the 4,372,373-byte W3C copy of the
  52.208-second *Sintel* trailer in 1.76 seconds. It had 854×480 H.264 video
  and AAC audio. One public HTTPS source and the stock direct egress path were
  exercised. © Blender Foundation, CC BY 3.0.
  [License and credits](https://durian.blender.org/about/).

## Performance measurements

Three-run medians on generated media in the same workspace. The watermark
benchmark used a two-second 1920×1080 source, one OpenCV thread and the same
source file for both implementations. Both detectors returned the low-confidence
fallback. Traced allocations exclude native decoder memory and are distinct from
peak process RSS.

| Workload | Reference | Candidate |
| --- | ---: | ---: |
| Watermark detection, deployed vs. corner-only | 0.414 s | 0.278 s |
| Watermark detection, traced allocation peak | 168.09 MiB | 12.57 MiB |
| Studio tracking decode, a816b3d random seek vs. sequential | 1.658 s | 1.075 s |
| Two-second Studio clip, precise encode vs. lossless copy | 0.588 s | 0.722 s |

Media Tools performs one inspection per normal upload by passing its validated
stream types to the worker. Existing queued jobs still inspect their inputs in
the worker. Routine expiry sweeps run off the upload path. Legacy file delivery
keeps completed output available until expiry and skips the old per-download
Redis bookkeeping.

## Remaining staging checks

Production-specific YouTube/gallery providers, proxy pools and PO-token settings
still need a private staging run. Validate the actual Android app, retention
with the intended service settings, and production load on comparable hardware.
The fixtures measure encoding and content timing on controlled media. Real
multi-speaker framing and transcription accuracy still need a licensed podcast
review. Optional legacy Whisper/Argos, local GGUF generation and GPU processing
were outside the verified paths. The deployed Real-ESRGAN menu retains its
unconfigured-pipeline response.
