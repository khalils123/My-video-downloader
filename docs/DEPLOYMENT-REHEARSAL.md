# Deployment rehearsal and operator procedure

Operator entry point: [consolidated administrator runbook](ADMINISTRATOR-RUNBOOK.md).

## Decision

**NO-GO until the production prerequisites below are independently approved and
verified.** The workspace rehearsal completed without changes to the live service,
database, backup or Nginx configuration. CI billing and hardware testing are
separate external gates.

## What was rehearsed

The private harness copied the checksum-verified deployed files into a
workspace `opt/vidapp` replica, booted that stack, then prepared immutable
`opt/fastvideos/releases/legacy` and `candidate` directories. Nginx, Gunicorn,
legacy RQ, Studio RQ and Redis ran as the development account on loopback.
The process supervisor exercised the real cutover sequence in place of
systemd because the session has no service manager. Before and after the
switch it verified the public maintenance response and the private health path.

Each of two snapshots covered the full **fixture** inventory: the private flat
source copy, source Nginx fixture, media directories and three SQLite files.
The production backup helper's archive, SQLite backup, Redis snapshot and
checksum primitives produced the backups. Each archive was extracted into a
separate directory, SQLite quick checks passed, the private flat source
matched byte for byte, and a fresh Redis process loaded the snapshot and
preserved a marker and its expiry. The restored app answered health and Media
Tools checks. A successful immutable switch and an intentionally broken
startup exercised automatic rollback, including a real private FFmpeg
upload/process/download canary after restoring the previous release pointer.
No production backup was restored or given to the fixture.

The isolated build was FFmpeg `n9.1-34-g0cad0744d7-20261211`, obtained from
FFmpeg-Builds and verified against archive SHA256
`1f5db9b55955cab7659996a1b84a93b99e2e6900233fac66cfb048c9a4cb1f4a`.
The matching workspace binary was used on the media execution path.
The older distribution binary was used solely for generating the synthetic
Flite test WAV because the new build lacks that optional test filter.
Compatibility with this build does not approve how production will obtain,
verify or maintain its binaries. The vendor advisories identify fixes for the
previously reported decoder vulnerabilities.
[FFmpeg security](https://ffmpeg.org/security.html)
[Canonical USN](https://ubuntu.com/security/notices/USN-8671-1)

## Reviewed caption fallback

Local mixed-track ASR still omits words during simultaneous speech and does
not reliably label speakers. No automatic separation or diarization claim is
made. Use manual clipping or paste a human-reviewed SRT in **Import reviewed
SRT captions**. Put simultaneous speakers in one cue with one labeled line per
speaker, use ordered cue ranges, and turn off silence removal when exact
original timing matters. The import replaces the transcript and invalidates
previews. Render again, review and export. You can also disable captions
entirely and export a clean clip. For recordings with separate microphones,
review the isolated tracks with the original program timecode before preparing
the caption file. Do not treat generated transcripts as a verbatim record.

## Production procedure after explicit approval

1. **Approve a maintenance window, release revision, and native media build.**
   Confirm the actual selected FFmpeg and ffprobe binaries are current and
   covered by security maintenance. Pin their SHA256 digests and stage the
   media tests. Protect their installation path and avoid per-venv binaries
   that would shadow the approved ones. Use the same PATH for web and workers.
2. **Prepare the unprivileged services and canonical ingress.** The active
   worker definition contains `User=root`. Provision the dedicated service
   account, review permissions on the persistent data and cached model
   directories, and migrate permissions under approval. The enabled
   `vidapp` and `vidapp.google-backup` files both declare the FastVideos
   hostname on HTTP and HTTPS. Preserve the backup file outside the enabled
   set, validate the canonical config, and verify unrelated vhosts still work.
   Install the persistent maintenance directory and include the reviewed
   maintenance snippet in the canonical public ingress. Validate with
   `nginx -t` before an approved reload. Keep direct Gunicorn access private.
3. **Prepare both immutable releases.** Copy the actual flat deployment and
   its Python environment into the rollback release, recreating the venv if
   entry-point paths are absolute. Keep credentials and mutable data in the
   existing protected configuration and stable directories. Build
   `/opt/fastvideos/releases/$REVISION` from the exact published tree with its
   own venv and root-owned `.release-revision` marker. Point
   `/opt/fastvideos/current` at the legacy release first. Review each
   systemd unit so its working directory and executable pass through
   `current`, set the approved PATH and unprivileged user, and verify the
   legacy release boots with that layout before preparing the candidate flip.
   Drain and keep any extra legacy worker stopped during the agreed one-worker
   pilot. The dedicated Studio worker and cleanup timer require approved
   installation and separate protected paths.
4. **Install the stable controls.** Use a root-owned venv and copy
   `release_vps.py`, `backup_vps.py` in the candidate, and the three
   `vidapp_*.py` control scripts. Populate a mode-0600
   `/etc/fastvideos/release-hooks.json` from the example. Supply the actual
   reviewed queue names and local Redis endpoints, approved FFmpeg digests,
   a private loopback origin, and a short licensed media fixture. If
   authentication is required, set `canary_auth` in that protected file.
   Install the supplied `deploy/vidapp-hooks` wrapper at
   `/opt/fastvideos/control/hooks` with root ownership.
   Confirm all service names match across the config and cutover invocation.
   Ensure no local job publisher or cleanup timer can mutate backed paths
   during the drain and snapshot window. The hook refuses busy Redis queues
   and leaves maintenance enabled if rollback encounters candidate jobs.
5. **Validate recovery and alarms.** Make a fresh private preflight backup
   inventory, include all known persistent paths, verify an off-server copy,
   and rehearse a restore of the actual approved dataset on an isolated
   administrative host. Confirm Redis loading, file ownership, SQLite
   integrity and authenticated reads. Confirm the production service manager
   applies CPU and memory controllers and that alerts reach an operator.
   Include a private media and Studio canary during the approved window.
6. **Run the gated command only after approval.** Verify every `--include`
   path exists and add any service-specific paths discovered in the inventory.
   The following service names and port assume the reviewed Contabo layout.

```bash
export FASTVIDEOS_HOOK_CONFIG=/etc/fastvideos/release-hooks.json
export REVISION='<approved full feature commit SHA>'
python3 /opt/fastvideos/control/release_vps.py \
  --apply-revision "$REVISION" \
  --hooks /opt/fastvideos/control/hooks \
  --backup-root /root/fastvideos-backups \
  --include /var/lib/vidcapture \
  --include /var/lib/fastvideos-studio \
  --include /etc/vidapp-media-tools.env \
  --service vidapp.service \
  --service vidapp-worker@1.service \
  --service studio-worker@1.service \
  --health-url http://127.0.0.1:8000/healthz
```

The cutover takes another fresh verified backup before it switches. On
failure, preserve the persistent maintenance marker and diagnostic logs.
Automatic rollback restores the previous release pointer and services when
the queue is safe. If admission was partially reopened or jobs are present,
review and quarantine the jobs before manually restoring the pointer. Data
restore requires separate approval of the recovery point. See
[the rollback runbook](ROLLBACK.md).

## Integration results

- Complete backend regression suite: **181 passed in 54.12 seconds**, including
  the reviewed caption timing test and fail-closed deployment hook tests.

- Real FFmpeg, RQ and Faster-Whisper completed the 720p/1080p and ZIP flow in
  18.91 seconds. Chromium verified playback, reviewed SRT import, preview
  invalidation, mobile layout and iPhone manual save behavior.
- The one-CPU mixed workload combined the guarded HTTPS download through the
  staging proxy, WebM compression, and real interview transcription. All
  240 HTTPS health samples succeeded. Median latency was 9.67 ms and p95 was
  16.99 ms. Analysis completed in 12.16 seconds during the overlap. The live
  Flutter debug client separately passed upload, polling and download against
  the same TLS staging environment. This bounded run does not measure
  sustained production throughput. All 34 Flutter regression tests also
  passed with the pinned Flutter SDK.

## Resource and external gates

The replica used one CPU of affinity and one worker per queue. The workspace
filesystem had approximately 121 GiB free when checked. The proposed worker
slice passed systemd unit-file verification. Kernel enforcement by the live
service manager, its actual peak RAM, sustained production throughput and the
operator alert route still require verification. Use the disk and queue-age
thresholds in [the final release audit](FINAL-RELEASE-AUDIT.md), and verify
private health returns 200 while public admission is intentionally closed.

- **GitHub:** account billing still prevents hosted CI from starting.
  [Billing incident](GITHUB-ACTIONS-BILLING.md)
- **Devices:** prior Android Flutter and TLS API tests and iPhone Chromium
  emulation passed. Validate native Android and Safari/Files on real devices
  before public mobile distribution.
