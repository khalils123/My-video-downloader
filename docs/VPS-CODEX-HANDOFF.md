# FastVideos VPS review workspace — handoff for Codex CLI

This file is the task and operating boundary for a **new** Codex CLI session.
The earlier ChatGPT conversation is not automatically available to that session.
The operator may copy this file to the private workspace's `AGENTS.md` before
launching Codex there. This does not authorize a production deployment.

## Goal and authorized work

Reconcile the actual FastVideosDownloader.com source on the Contabo VPS with
`khalils123/My-video-downloader`, branch `feat/podcast-studio`. Implement and test
the combined application in a separate workspace while preserving all live
features, improving security/reliability and keeping dependencies free/open-source
where practical. The Flask/Contabo architecture must remain compatible.

Source inspection, local edits, isolated tests and preparing a reviewable release
are authorized. The user previously authorized commits and pushes to
`feat/podcast-studio`; first review credentials and fetch/reconcile its current
head. A new CLI session may need its own GitHub authentication. Do not ask for a
password, private SSH key or access token in chat. Never force-push.

**Do not merge into main, deploy, restart/reload production, edit production files,
alter production databases, or change nginx/DNS/firewall/SSH settings without
separate explicit approval of the concrete release.** Installing this CLI and
preparing a backup did not authorize deployment. Do not install production cron
jobs, worker units or cleanup timers as a side effect of staging setup.

## Confirmed context

- The production application is under `/opt/vidapp`. Its web service is
  `vidapp.service`, with `vidapp-worker@1.service` and `vidapp-worker@2.service`.
  nginx, Redis and Docker are also present; do not assume every container belongs
  to this application.
- Live-only modules include `media_tools.py`, `fvd_seo_pages.py`,
  `cleanup_media_tools.py`, `media_cleaner.py`, `smart_watermark_remover.py`, and
  a file named `metadata_remover.pyo` (inspect its format rather than assuming it
  is Python source). Both `media_tools.py` and `fvd_seo_pages.py` contain
  `tools/api` references.
- The live contracts include `GET /healthz`, `POST /tools/api/process`,
  `GET /tools/api/status/{task_id}`, and `GET /tools/api/file/{task_id}`.
  The owner previously tested upload/processing/download for compression.
  Actual parameters, operations, statuses and ownership rules must come from the
  deployed source and new isolated tests, not invented endpoint implementations.
- Known configuration includes `/etc/vidapp-media-tools.env` and the
  `vidapp.service.d/10-media-tools.conf` drop-in. These may contain secrets.
  Use only necessary non-secret settings; never print or commit credentials.
- The owner ran `scripts/backup_vps.py` and showed
  `VERIFIED_FOR_LISTED_PATHS`, one SQLite snapshot and one Redis snapshot.
  This is **not** a full VPS image, an off-server backup, a restore rehearsal of
  the actual production dataset, or proof that every custom data directory was
  discovered. See `docs/VPS-BACKUP.md`; keep backups private and unchanged.
- Setup instructions created a dedicated `fastvideos-dev` account and did not
  grant sudo/Docker-group membership. The official per-user installer reported
  Codex CLI 0.175.0. Confirm the current account, group membership and version
  when starting rather than assuming later settings are unchanged.

## Workspace and isolation

Use `/home/fastvideos-dev/fastvideos-workspace` as the writable project root.
Use a `live-source` directory for a private copy of deployed code and a separate
Git checkout for integration. Copy the current source; do not point editable
files at production through symlinks. Verify all imports, templates and static
assets needed by the live application are included, not only the selected module
names above. Record source checksums without publishing secret content.

If a required source file is unreadable, ask the operator to copy that specific
file into the private workspace. Do not change production ownership/permissions,
grant sudo/Docker access, or install a root agent to work around it. Do not copy
the full credential-bearing backup, `.env`, cookies, uploaded media, runtime
environment dumps or Codex auth files into the Git checkout.

Start with the Codex `workspace-write` sandbox and approval on request. Keep
command network access disabled by default and exclude `/tmp` and inherited
TMPDIR from automatic writable roots. Use a private temporary directory inside
the workspace for test media. Do not disable the sandbox to resolve a failure;
diagnose it or request only the specific access required for the isolated task.
The account boundary alone does not isolate an unauthenticated localhost Redis.

Never import/run the production application directly. Before importing the copy,
identify its startup side effects and configure every upload/output/database/
cache/temp path inside the workspace. Use test-only secrets and disable external
ads, telemetry or callbacks where appropriate.

**Tests erase Redis data.** Do not use production Redis, including another logical
database on the same instance. Start a separate disposable Redis process on a
verified unused loopback port, with private persistence/log/PID paths. Explicitly
set `REDIS_HOST`, `REDIS_PORT`, `REDIS_DB`, `STUDIO_REDIS_URL`, `DOWNLOAD_DIR`,
`STUDIO_DATA_DIR` and temporary-directory settings for each test command. Inspect
the fixtures and confirm the target before setting `ALLOW_DISPOSABLE_REDIS=1`.
Run suites sequentially. Never use broad `pkill`, `FLUSHALL`, production
`FLUSHDB`, Docker prune, or shared-directory cleanup commands.

Use one processing job and conservative CPU/thread limits initially. Do not run
heavy benchmarks alongside peak live traffic or assume a GPU. Stage web previews
on an unused loopback port; publishing a preview requires a separate decision.

## Implementation and validation

Read `docs/INTEGRATION.md`, `docs/REVIEW-2026-12.md`, `docs/INSTALL.md`,
`docs/ROLLBACK.md`, and `docs/VPS-BACKUP.md` in the reviewed branch. The application
remediation is commit `81c7506`; backup tooling was added in `2291a0d`.
Fetch the latest branch before editing; do not reset away newer work.

1. Inventory the full deployed application and its existing download, media-tool,
   cleanup, metadata, watermark, SEO, library, UI and mobile-client behavior.
   Compare it with the branch and preserve all features while resolving conflicts.
   The branch includes `security.py`, `egress.py` and `process_exec.py`; copying
   only `studio/` would omit important integration changes.
2. Retain automatic podcast transcription/highlight suggestions and manual
   HH:MM:SS.mmm clipping, draggable trim handles, playhead capture, transcript
   selection, editable multiple ranges and AI suggestions, preview before export,
   source reuse, batch export, project history and duplicate detection.
   Preserve 9:16/16:9/1:1/4:5/source aspects, 720p/1080p, compressed/high-quality
   modes, precise encoding and constrained lossless clipping.
3. Verify captions/timing, silence removal, speaker framing, branding and
   metadata. Retain configurable duration/count/topic preferences. Document
   heuristic speaker/highlight behavior, VFR frame-step limits, lossless codec/
   keyframe restrictions and extractive versus optional local-LLM metadata.
   Do not replace real behavior with simulated progress or fabricated outputs.
4. Re-audit the newly obtained live code: authentication/authorization, upload
   limits, subprocess arguments, SSRF/redirects, traversal/symlinks, file ownership,
   CSRF, secrets, resource quotas, timeout/retry/cleanup and dependency safety.
   Verify production downloader/provider compatibility with the guarded egress
   path in staging; it was not proved in the earlier Cloud environment.
5. Use Redis/background workers for expensive processing, reuse source/transcript/
   render caches, budget CPU/RAM across legacy and studio workers, and preserve
   responsive accessible UI with meaningful progress/errors. Avoid unnecessary
   architecture changes or mandatory paid APIs.
6. Run existing and new regression/security/integration tests on isolated data.
   Use permitted real media and actual FFmpeg/Faster-Whisper processing, not only
   mocks. Exercise bad files, invalid ranges, network failure, concurrency,
   authentication, retry and cleanup. Check CFR precision and VFR/rotation/speaker
   limitations separately. Benchmark comparable before/after workloads on the
   same settings/hardware and report measurements and remaining gaps honestly.
7. Re-review the combined changes. Update dependency, installation, configuration,
   migration and rollback documentation. Prepare commits on the feature branch
   after checking for secrets; do not publish private source indiscriminately.
   Report exact test outcomes, limitations, performance measurements and commit
   hashes. Present the release for approval without deploying it.

Prior test evidence applies to the reviewed repository, **not** the newly
reconciled production code. The original 88 tests passed; the prior review had a
134-test full run plus focused coverage (135 distinct tests). The backup helper
later passed 16 isolated tests and a real disposable Redis snapshot/restore test.
GitHub Actions previously could not start because of an account billing lock;
do not interpret a startup failure as executed tests, or assume that restriction
has now been resolved. Re-run and report the actual combined validation results.
