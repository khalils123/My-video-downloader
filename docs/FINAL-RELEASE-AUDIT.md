# Final release audit

## Repository continuation — validated in isolated Cloud

See [CONTINUATION-AUDIT.md](CONTINUATION-AUDIT.md) for current test evidence,
compatibility/security fixes and bounded performance results. Older test totals
and environment-specific package findings below are historical. Production
remains unchanged: dedicated account migration and inactive gate installation
are complete; the combined 300% worker CPU pilot remains runtime-only. No gate
activation, service restart, deployment or persistent resource-limit change was
performed in this continuation. Both legacy workers and public visitor access
are preserved. Model and reasoning configuration is unchanged.

Actual off-host restoration, publisher quiescence and stable drain, immutable
release layout/permissions, production native-media security provenance, and
representative peak-memory/process measurements remain release gates.

Current operational checkpoint: [2026-12-12 backup and release status](RELEASE-CHECKPOINT-2026-12-12.md).
The administrator-reported fresh backup advances backup evidence only; deployment
remains unapproved. See [the off-host restore runbook](OFF-HOST-RESTORE.md).
The results below remain the historical audit record.

## Recommendation

**NO-GO.** The installed Ubuntu FFmpeg package is `7:6.1.1-3ubuntu5`.
Canonical's notice lists fixes for vulnerabilities in handling media files at
`7:6.1.1-3ubuntu5+esm11`. The available package index currently offers the
installed version. Verify and stage a maintained, patched FFmpeg build and rerun
the media suite before accepting untrusted uploads on the candidate. Validate
the actual FFmpeg selected by the service environment as part of that gate.
[Canonical advisory](https://ubuntu.com/security/notices/USN-8671-1)

The current tracker chooses a face-based crop and supplies no speaker identity
or separation for overlapping voices. On a controlled 12-second mix of real
licensed interview excerpts, it generated crop changes, but transcribed only
3 of 12 first-source unique word probes and 11 of 20 second-source probes.
The word probes came from running the same ASR on the isolated tracks. These
are recall probes for a constructed overlap, with neither human-reference word
error rates nor a simultaneous-speaker identity score. Treat overlap accuracy as
unmet. Earlier staging confirmed following a host-to-guest shot change on real
footage. [Interview licenses and evidence](PREPRODUCTION.md)

Native Safari/iPhone Files and Android hardware behavior remain unverified.
The Android APK release path separately requires an authenticated backend.
Production worker and web units still use the flat `/opt/vidapp` deployment.
The immutable cutover layout, separately designated staging upstream provider
credentials and full private restore/cutover rehearsal are outstanding.

## Final validation results

- Full regression suite: **177 passed in 58.23 seconds** using disposable
  Redis. Five cutover tests also passed independently after the final hook
  preflight change. They use a temporary symlink tree, a real checksum check,
  and mocked service and health commands.
- Real RQ, FFmpeg and Faster-Whisper smoke completed in 20.84 seconds, producing
  720p and 1080p exports and a ZIP. Chromium passed the combined website flow
  and iPhone 13 emulation showed exactly one manual download and no immediate
  automatic download.
- All 34 Android Flutter tests and the live TLS client test passed in the
  preceding staging run. This audit added no Android code changes.
- The private deployed source inventory and candidate retained the same
  **22 of 22** legacy Flask route declarations. This was a route and form
  comparison backed by local tests, not a replay of every production job.

## Production comparison and security review

- Read-only HTTPS requests returned HTTP 200 for `/healthz`, `/tools/`,
  `/robots.txt`, `/sitemap.xml` and the three SEO landing pages. Redis,
  database and disk health were all OK. The nine deployed Media Tools options
  and all nine multipart field names matched the candidate.
- Mutating workflows were exercised in isolated staging and local tests. Prior
  staging covered real downloader, Media Tools, Studio and the actual Flutter
  debug API against loopback TLS. Live upload/delete tests, native-device tests,
  production outbound proxy transactions and all optional model/provider paths
  were outside the verified production scope.
- Reviewed input and queue admission, local-only media handling, downloader
  egress, token/session checks, output ownership, expiration and rollback
  boundaries. Public Media Tools uses bearer task URLs, with optional shared
  Basic Auth. Public Android distribution still requires account-based
  authorization and ownership.
- pip-audit 2.10.1 checked the 43 pinned Python runtime packages with zero known
  advisories reported, and pip check passed. Native FFmpeg is the confirmed
  separate blocker. Redis, nginx, OpenSSL, the deployed runtime extension set
  and optional dependencies must be included in the final patched-host review.
- Read-only unit review confirmed the flat release layout. Earlier review
  confirmed authenticated HTTP proxies and a loopback PO-token provider that
  answered 200. No provider URLs, credentials or runtime environments are
  included in the release evidence.

## Cutover automation and operations

`scripts/release_vps.py` is a root-only operator tool for the prepared immutable
layout. It requires the full approved revision, explicit units, an existing
private backup directory, known data paths, and an operator-owned hook executable.
It verifies a new backup with a successful manifest, SQLite and Redis evidence,
and archive/RDB SHA256 checks before switching an atomic release symlink.
The tool checks local health and a private application canary after the switch
and attempts automatic release rollback on failure. Rollback restores the
previous code and services. Restoring database state is a separate operator
decision. The current flat deployment must first be migrated under separate
approval and rehearsed off production.

The hook is site-specific and must implement the following exit-on-failure
contract. A hard kill or host outage requires manual recovery with the
maintenance gate held. Review [the earlier cutover and recovery plan](PREPRODUCTION.md)
and [rollback instructions](ROLLBACK.md).

| Hook | Required behavior |
| --- | --- |
| `preflight OLD NEW` | Verify executable provenance and full release manifest, systemd working directories and commands through `current`, nginx configuration, patch level, secrets outside Git, protected storage, and recovery access. |
| `enter` | Idempotently stop public job admission while preserving a private health and canary path. |
| `drain` | Confirm both queues are drained and all writers covered by the snapshot are quiescent, including external schedulers. |
| `smoke candidate\|previous` | Verify the active revision and perform a private media canary including authentication, polling and retrieval. |
| `quarantine` | Hold candidate job state away from older code without depending on candidate HTTP health. |
| `leave` | Reopen traffic only after the relevant health and smoke checks succeed. |

Start with one legacy worker and one Studio worker. On the observed four-CPU,
approximately eight-GiB host, the example worker slice proposes 150% aggregate
CPU quota, 3 GiB memory pressure threshold, 4 GiB hard memory cap and 256 tasks.
Each worker has a one-CPU cap, 2/3 GiB memory thresholds, and 128 tasks. Keep
Gunicorn and Redis outside the worker slice. Confirm cgroup controllers and
actual peak resident memory before using these values. Start with one FFmpeg
thread, a queue limit of six legacy and four Studio pending jobs, and a 4 GiB
Studio disk reserve. The supplied slice and service drop-in are review
artifacts and were not installed.

Poll private `/healthz` every 30 seconds. Alert on three consecutive failures,
any worker OOM or restart loop, p95 health over 500 ms for five minutes,
queue oldest age over five minutes, and free space below 4 GiB. Keep synthetic
download/processing canaries off the public path and sample queue age,
worker memory and error codes without recording task URLs, media filenames or
credentials. Smoke-test these thresholds and the alert route in staging before
approving production monitoring.

GitHub hosted test status is recorded separately in
[the GitHub billing incident](GITHUB-ACTIONS-BILLING.md).
