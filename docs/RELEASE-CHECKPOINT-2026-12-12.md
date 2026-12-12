# Release checkpoint — 2026-12-12

## Decision and scope

**HOLD: production deployment and maintenance changes are not authorized.**

The root administrator reports a fresh **2.9 GB production backup**, successful
SHA-256 verification, successful Redis integrity checks and a successfully
completed application-archive integrity check. Record these as
**administrator-reported results**, not checks independently executed in this
documentation update. The backup creation time, exact byte count, filenames,
digest values and private storage locations have not been supplied here.

This advances the backup checkpoint. It does not establish an off-host copy,
successful restoration of the actual production dataset, full inventory
coverage, application correctness after restoration, or release approval.
The new report does not explicitly include SQLite integrity results or prove
that all writers were quiescent during capture. Those evidence items remain open.
Do not replace or delete earlier backups.

Application/rehearsal reference reviewed for this checkpoint:
`101853faf9206e6ff178e8c1527124804f96a89f` on `feat/podcast-studio`.
This is the reviewed feature-branch reference, **not a verified production
revision or an approved release**. This checkpoint changes documentation only.
The current model and reasoning configuration remain unchanged.

## Evidence ledger

| Item | Recorded state | Remaining evidence |
| --- | --- | --- |
| Fresh production backup | Administrator reports 2.9 GB | Capture start/end in UTC, exact bytes, backup ID and private artifact inventory |
| SHA-256 checks | Administrator reports passed | Full manifest, independent trusted digest/provenance record, verification log |
| Redis integrity | Administrator reports passed | Artifact/version, checker command and result, instance/DB coverage |
| Application archive integrity | Administrator reports passed | Exact artifact and check performed; safe extraction and restore still required |
| SQLite | Not specified in the new report | Snapshot method and integrity results for every included database |
| Recovery consistency | Not established by integrity checks | Writer/queue state, capture intervals and explicit recovery-point limitations |
| Off-host copy | Not reported | Encrypted copy, post-transfer verification, retention and recovery-key custody |
| Actual-dataset restoration | Not reported | Isolated restore and application validation with operator sign-off |
| Deployment authorization | Not given | Approved revision, maintenance window, operator and rollback/data-loss decisions |

Keep detailed inventories, checksums and logs in the private operator record.
Do not put the archive, credentials, TLS keys, cookies, bearer task URLs,
authentication caches, private environment dumps or user media into Git.

## Prior validation — retained, not rerun here

The latest [deployment rehearsal](DEPLOYMENT-REHEARSAL.md) records 181 backend
tests passing in 54.12 seconds; real FFmpeg/RQ/Faster-Whisper export processing;
Chromium and iPhone emulation; 240 successful staging health samples; a Flutter
TLS client exercise; and 34 Flutter regression tests. Its cutover and rollback
exercise used **fixture backups**, not the fresh production backup.

Those results remain historical evidence for that candidate and environment.
No application, Redis, FFmpeg, mobile or restore test was executed in this
checkpoint update. Integrity checks reported by the administrator must not be
presented as a successful restoration or a newly passed integration suite.

## Remaining gates, in order

1. Complete the private backup evidence ledger and coverage review, including
   Media Tools, external/symlinked paths, configuration, SQLite, Redis scope and
   all mutable writers. Keep the backup independent of the source-only bundle.
2. Follow [the off-host restoration procedure](OFF-HOST-RESTORE.md). Verify the
   encrypted copy and rehearse the actual approved dataset on an isolated
   administrative host. Record recovery time, recovery point and any gaps.
3. Resolve native-runtime maintenance: approve a maintained FFmpeg/ffprobe
   source and pinned digests, verify actual service binary selection, and rerun
   media tests. The rehearsal's newer build does not prove production was
   patched. Review Redis, nginx, OpenSSL and runtime extensions as well.
4. Prepare and rehearse the unprivileged service account, immutable release
   layout, canonical nginx vhost, maintenance/admission controls, worker limits,
   private canaries and rollback hooks described in
   [DEPLOYMENT-REHEARSAL.md](DEPLOYMENT-REHEARSAL.md).
   The prior audit found root workers, a flat deployment and duplicate enabled
   vhost declarations; no claim is made that these have since been corrected.
   Applying any such change to production needs explicit authorization.
5. Verify designated staging downloader/proxy/PO-token credentials and provider
   behavior without using production credentials for new experiments. Complete
   native Safari/Files and Android device tests. Public Android distribution
   remains separately gated on account-based authorization and job ownership.
   Preserve the documented overlapping-speaker limitations and reviewed-SRT
   fallback; no improved diarization accuracy is asserted.
6. Recheck the GitHub Actions billing restriction and obtain an actually executed
   successful workflow on the proposed release head. A startup failure is not a
   test run. Do not assume the historical account restriction is resolved.
7. Agree on a concrete maintenance window, final full commit SHA, responsible
   operator, recovery access, admission/drain plan and rollback thresholds.
   Obtain explicit approval before any production operation.

## Approved-window maintenance plan — not executed

- Revalidate backup age and scope. The 2.9 GB backup is a checkpoint, not a
  permanent substitute for the fresh quiescent backup required at cutover.
- Hold job admission, drain both legacy/Media Tools and Studio queues, and
  quiesce all other writers. Record the last accepted job and recovery point.
- Only then perform approved runtime, account, nginx and immutable-layout
  changes in the rehearsed order. Do not overwrite the live tree file by file.
- Run the reviewed gated cutover with the approved revision and operator-owned
  hook configuration. Start with the agreed one-worker-per-queue pilot.
- Verify legacy routes and all Media Tools contracts, ownership/authentication,
  Studio preview/export and private canaries before reopening admission.
- Observe resource, queue, disk, error and restart thresholds; retain all old
  releases and backups through the agreed rollback window.
- If rollback is necessary, keep admission closed until previous-code health
  and canaries pass. Quarantine candidate jobs. Code rollback and point-in-time
  database/Redis restoration are separate decisions; do not silently discard
  post-backup work. See [ROLLBACK.md](ROLLBACK.md).

No production, main-branch, backup, model or reasoning settings were modified
by this checkpoint documentation update.
