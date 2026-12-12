# Pre-production validation and cutover plan

This document records the release evidence and the checks required before an
operator approves a production cutover. The reviewed website remains on
`feat/podcast-studio`.

## Staging evidence

The final backend regression run passed all 172 tests in 58.84 seconds,
including backup-helper tests. All 34 tests in the pinned Android repository
passed separately with Flutter 3.50.0, in addition to the live TLS client test.

The staging run used an ephemeral HTTPS loopback port, disposable Redis on
another loopback port, private directories, independent legacy and Studio RQ
workers, and one CPU of affinity for the harness and children. The test
certificate was explicitly trusted by the clients. The harness removed its
processes when the exercise ended.

- A guarded yt-dlp download through an authenticated staging HTTP proxy, a
  WebM upload/compression job and a Studio transcription overlapped. Both
  downloads completed and the analysis was ready at 11.97 seconds from the
  start of the mixed workload.
- Two health clients completed 240 requests without an error, with median
  9.37 ms and p95 17.83 ms. These are small loopback measurements with one
  worker per queue. They do not establish production throughput.
- The pinned Android project at `265b5fdfb221529c531cf3632d3841606b461344`
  supplied the unmodified Dart API client for a live test. The client
  completed health, multipart upload, poll and atomic file download against
  the HTTPS staging backend. A workspace-only test certificate enabled
  normal TLS verification. The physical-device UI was outside this run.
- Two licensed interviews passed real Faster-Whisper transcription. The
  initial selections produced 8 and 14 transcript segments, respectively,
  plus 2 and 1 highlight suggestions. The Studio API rendered a 20.02-second
  720×1280 manual clip with automatic framing and 11 generated caption events.
  The reviewed tracker estimates framing from visible faces and mouth motion.
  It does not assign speaker labels or establish speaker accuracy during
  crosstalk.
- A second staging run crossed a visible host-to-guest shot change in the Orri
  interview. The horizontal crop center moved from about 0.47 in the host shot
  to 0.57 in the guest shot. The manual export was 20.02 seconds with nine
  generated caption events. The later Weaver excerpt produced 11 segments and
  one suggested highlight. During this run, 240 health requests passed with
  p95 19.98 ms.

- First-pass failures exposed a MOV-only demuxer option passed to WebM and
  incorrect timestamp handling in the OpenCV WebM tracking pass. Both were
  corrected. Admission now counts active Studio jobs via an indexed SQLite
  expression and includes jobs outside the newest 10,000 rows.

Both staging interviews are by The Green Interview under CC BY 3.0 and
were trimmed into private test excerpts.
[Orri Vigfusson source](https://commons.wikimedia.org/wiki/File:Orri_Vigfusson,_The_Green_Interview.webm)
[Andrew Weaver source](https://commons.wikimedia.org/wiki/File:Dr_Andrew_Weaver.webm)

## Release gates

- GitHub Actions reported that the account is locked due to a billing issue.
  The failed job has zero recorded steps and no job log. The owner must clear
  the account restriction and rerun the workflow on the final feature head.
  [GitHub job](https://github.com/khalils123/My-video-downloader/actions/runs/48901624581/job/150393850512)
  [GitHub billing-lock guidance](https://docs.github.com/en/billing/how-tos/troubleshooting/locked-account)
- The Android debug client and public compatibility API use the same
  multipart fields and task status vocabulary. The Android release build
  independently requires a bearer token. Mobile public distribution remains
  gated on mobile sign-in, token verification and account-scoped jobs and
  storage. The existing public Media Tools capability IDs and optional shared
  Basic Auth preserve the deployed website contract. Neither supplies Android
  account ownership. See the Android repository's backend-security requirements
  and run a physical-device file chooser, playback, sharing and process-recovery
  check before app distribution.
- Read-only review of the production web unit found 20 authenticated HTTP
  proxies and one loopback PO-token provider. The provider answered its
  documented health endpoint with HTTP 200 and version 1.3.1. Only configuration
  shapes and the provider version were recorded. Confirm numeric CONNECT support,
  extractor compatibility and token issuance using explicitly designated staging
  credentials before cutover. The production proxy pool was not exercised.
- Approve the release and the exact maintenance window separately. Keep the
  previous release directory and service definitions available until the
  rollback window closes.

## Backup and recovery rehearsal

1. Inventory source, unit fragments and drop-ins, nginx files, private settings and
   resolved writable paths for the downloader, Media Tools, Studio and Redis. Add
   any missing operator-managed paths to the backup inventory.
2. Run `scripts/backup_vps.py` from the reviewed checkout according to
   [VPS-BACKUP.md](VPS-BACKUP.md). Keep the backup private and intact. Record the
   backup timestamp, verified path manifest, SHA256 results, SQLite integrity
   results and Redis snapshot check. Confirm a private off-server copy and
   recovery access. The earlier backup covers its listed paths and does not
   substitute for a fresh pre-cutover checkpoint.
3. Before approval, restore into a separate directory and disposable Redis
   instance. Validate database checks, queue compatibility, owner-scoped legacy
   rows, representative file reads and cleanup behavior. Verify that restoration
   does not use a production socket, database or data path.
4. Record the last accepted job and the intended recovery point before switching.
   Preserve post-cutover jobs and files if rollback is needed. A point-in-time
   data restore requires a separate data-loss decision.

## Approved cutover sequence

1. Build an immutable release directory from the approved commit with its own
   pinned virtual environment. Verify FFmpeg, the executable paths, local Whisper
   model cache, the existing provider plugin and the service user's permissions.
   Load reviewed secrets through protected environment files.
2. In private staging, verify the release starts with one legacy worker and one
   Studio worker, separate Redis and separate storage. Validate the existing
   legacy routes, Media Tools, Studio login and processing, download provider
   compatibility, saturation response and rollback. Have the operator verify
   the actual nginx settings, body limits and origin handling using staging TLS.
3. Drain legacy and Studio jobs and record the queue state before switching.
   Preserve the old process and environment definitions. Validate nginx syntax
   before changing traffic. Switch the release pointer atomically. Start the new
   web and worker processes with Studio disabled initially, verify legacy smoke
   checks, then enable Studio after the operator accepts the web and worker
   health results.
4. Observe health and error rates, queue age, worker restarts, CPU and memory,
   disk growth and uploads/downloads throughout the maintenance window. Treat
   broken legacy processing, missing files, ownership failures, recurring
   worker crashes and sustained queue growth as rollback triggers.

## Rollback

Stop admitting new jobs and drain or quarantine the new queues. Restore the
previous immutable release, environment and service definitions. Keep shared
authentication or maintenance isolation in place before returning to code that
ignores downloader ownership. Keep Studio and new job data isolated. Restart
the approved previous services, verify `/healthz`, the download contract and
Media Tools, then reopen traffic. Restore the database or Redis checkpoint only
after identifying data damage and explicitly accepting the recovery point.
See [ROLLBACK.md](ROLLBACK.md) for the detailed procedure.
