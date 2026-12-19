# Release checkpoint — 2026-12-12

## Repository follow-up — recursive release permissions

The candidate preflight now checks the complete previous/candidate release trees,
including virtual-environment contents, ancestor permissions, explicit POSIX ACLs
and symlink targets, before any service action. Missing future releases fail closed.
146 administrator-tool tests plus 3 subtests passed; no production checks were
repeated and no installed helper was changed. See the follow-up in
[CONTINUATION-AUDIT.md](CONTINUATION-AUDIT.md) for test scope and limitations.
Production gate activation, restarts, deployment and persistent resource changes
remain unauthorized. Model and reasoning configuration remains unchanged.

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


## Shared worker CPU pilot applied — administrator evidence

After separate explicit authorization, the administrator executed the saved
CPU-pilot command. Terminal output confirms:
`CPU_PILOT_APPLIED_RUNTIME_ONLY; shared 300%; memory/process limits unchanged`.

Under the reviewed helper's successful path, this follows effective ancestor
capacity and worker-slice membership checks, baseline health, private rollback
evidence creation, runtime-only systemd quota application, verification of the
effective cpu.max ratio, and post-change public health/Media Tools checks.
This is administrator-executed evidence; the assistant did not independently
access production. Do not rerun the apply command or completed checks.

The existing two-worker slice now has a combined average CPU ceiling equivalent
to three cores, not three cores per worker or a dedicated CPU reservation.
Both workers and the vidapp service account are preserved. MemoryHigh, MemoryMax,
TasksMax, application code and model settings were not changed. No restart,
maintenance activation or deployment was performed by this pilot. The limit is
runtime-only and is cleared by reboot; persistence has not been authorized.

Retain the private cpu-pilot-before.json and the generated guarded rollback
command with the preparation evidence. No processing-speed benchmark, loaded
latency improvement or representative peak memory/PID measurements have been
established by the success message. Resource monitoring under representative
workloads remains necessary before selecting hard memory limits or persistence.
Inactive Nginx gate installation remains complete; publisher quiescence, actual
admission-closure testing, stable drain and other release gates remain pending.
No new tests were run for this documentation-only checkpoint update. Model and
reasoning configuration remains unchanged.



## Inactive Nginx gate installation completed — administrator evidence

Following explicit authorization for inactive-gate installation and graceful
Nginx reload, the administrator executed the saved exact apply command. Terminal
output confirms: `INACTIVE_GATE_INSTALLED; maintenance remains off; workers unchanged`.

Under the reviewed installer's success path, this follows unchanged-target and
candidate checks, full `nginx -t`, graceful Nginx reload and successful public
health/Media Tools validation. This is administrator-executed evidence from the
terminal screenshot; the assistant did not independently SSH into production.
The preceding mistyped-directory attempt did not execute the installer.

The public-access policy recording also completed successfully, retaining the
original evidence and recording visitor policy public. No login was enabled.
The inactive gate installation step and its full configuration validation are
complete; do not repeat them. Keep the private original/candidate and exact
generated rollback commands. Maintenance activation/ingress closure, publisher
quiescence, stable drain, resource-pilot approval and representative memory/PID
measurements remain outstanding. Installed does not mean admission closure has
been exercised. No worker restart, CPU limit enforcement or application deployment
was authorized or reported. No new tests were run for this documentation-only
checkpoint update. Model/reasoning settings remain unchanged.


## Owner decision: Media Tools stays public

The owner explicitly selected `Public`; visitor login must not be introduced.
The observed disabled Media Tools guard and absent site credentials are now the
intended visitor policy, not an unresolved decision. This does not claim auth is
enforced or approve maintenance, reloads, restarts, resource limits or deployment.

Implemented `record_public_access.py` in the maintenance packet to record the
choice using completed private report `/root/fastvideos-maintenance-plan-idq2yzld`.
The root procedure retains that source unchanged, validates saved evidence and
writes a new private review copy. Only the auth-policy decision blocker is
removed. Publisher completeness, full Nginx validation, authorized ingress closure,
stable drain and resource-pilot review remain. No completed checks are rerun.
Actual Cloud validation:30 focused tests passed. Root policy-recording execution
is pending. No production mutation, model or reasoning setting change occurred.


## Maintenance preparation authentication mismatch diagnosed

Administrator evidence: the maintenance packet checksums passed but preparation
stopped at GET-only authentication verification with `live_changes=false`.
All six missing-task probes returned404. Static source inspection found the
expected status route and authentication functions. Effective web master/child
flags then confirmed media_auth_enabled=false, media_password_present=true,
and neither site username nor site password configured in both processes.
This establishes disabled guard configuration; an unused password is not evidence
of authentication enforcement. No credentials were displayed.

Corrected preparation to classify effective process policy first. With guards
disabled it records `NOT_ENFORCED_REQUIRES_POLICY_REVIEW`, skips repeating those
HTTP probes, and continues independent publisher/resource/gate-candidate work.
Completion is `PREPARATION_COMPLETE_AUTH_REVIEW_REQUIRED`, which existing gate
and CPU apply helpers reject. Enforced policies still require the original HTTP
authentication checks; mixed/partial policies fail closed. No live access policy
has been changed or approved. Authentication policy remains a separate decision.

Actual Cloud result:26 focused tests passed, including disabled-password flags,
mixed/partial policy rejection and proof that unresolved authentication prevents
both gate installation and CPU application. Prior failed preparations only wrote
new private evidence directories; no live rollback is required. Keep all evidence
and backups. New packet has not yet run on the VPS. No maintenance activation,
service restart/reload, resource enforcement, deployment, model or reasoning
configuration change occurred.


## Legacy hook preparation completed; maintenance phases staged

Administrator reports `LEGACY_CONFIGURATION_PREPARED` from the corrected script.
Approved FFmpeg/ffprobe hashes are configured and media validation passed after
`/usr/local/bin` ownership was corrected to root:root. Redis DB0's
`video-downloader` queue was verified; all five activity counters were zero.
Protected configuration was updated, a private rollback backup created, and
production health passed. These are administrator-executed results; do not
repeat the completed preparation. Model/reasoning configuration is unchanged.

Prepared a public-code-only `deploy/maintenance-phase-kit.tar.gz` and
[maintenance phase runbook](MAINTENANCE-PHASES.md). The currently authorized
script performs GET-only authentication checks, publisher discovery, cgroup
inventory and staging of an inactive Nginx gate candidate. It writes only a new
root-private evidence directory and generates exact future commands with real
state/kit paths. Candidate syntax is structurally checked; full production Nginx
validation remains required. No activation/reload/restart mode is exposed by
this preparation script.

Separate future scripts provide inactive gate installation with full Nginx
validation and guarded automatic rollback; read-only drain observation requiring
existing maintenance; and a runtime-only 300% shared CPU pilot with rollback.
Both workers and `vidapp` identity are preserved. Hard memory/PID limits remain
unselected until representative peaks are known. The pilot is subject to effective
ancestor capacity/membership review and separate approval; it is not applied.

Actual Cloud results: 18 new tests passed, including injected Nginx and CPU
rollback failures, queue worker activity, authentication contract and unsafe
configuration rejection. Nginx/systemd/production Redis tests are mocked; Cloud
has no Nginx executable. No full live maintenance transaction, root preparation,
Nginx reload, queue drain or resource enforcement has run for this packet.
Unknown publishers/remote Redis access, admitted in-flight HTTP requests and
active Nginx gate validation remain blockers to a guaranteed drain. No new
production modifications, deployment, merge or service restarts were performed.
The prior off-host restoration and release-security gates retain their status.


## Legacy hook PATH validation correction — current checkpoint

Administrator reports all three legacy services resolve both media executables
through `/usr/bin`, with unchanged binary SHA-256 digests. The first preparation
failed at `approved media hashes and effective PATH` with ValueError. That old
stage combined protected-path, configured-hash, PATH-prefix and venv-shadow
checks, so the supplied error does not prove which individual condition failed.
No actual production digest/configuration values were provided to the assistant.

Review confirmed there are **no hardcoded approved hashes** in the script:
it compares protected JSON `media_sha256` values with the installed binaries.
A separate overly strict condition required PATH's first entry to be exactly
`/usr/bin`. This is not equivalent to verified executable resolution. Corrected
the legacy preparation check to resolve each tool through the effective PATH,
including Gunicorn publisher children, and require the approved canonical file.
Search directories and candidate routes must be root-controlled and not writable
by group/others; protected usr-merge aliases are supported. Empty/relative entries,
shadow binaries, venv shadows and mismatched approved hashes still fail closed.
Fixed diagnostic codes now distinguish missing/invalid hashes, mismatched hashes,
untrusted paths, resolution failures and venv shadows without exposing secrets.
The full immutable-release preflight helper remains unchanged.

Partial-state review: the failed stage precedes the gate-directory mkdir,
fixture generation, private state creation and configuration replacement. This
script therefore could not have changed those files in the reported failed run.
The downloaded root script remains. The assistant has no direct production SSH
access and has not independently inspected the VPS filesystem. Updated script
prints metadata-only existing state counts and before/after change indicators;
it deletes or overwrites no prior backups. Existing state may predate that run.

Actual validation: 34 focused tests passed after fixing a test import-path error.
Tests include real Cloud FFmpeg/ffprobe fixture processing, real protected-prefix
resolution, root-owned writable-path refusal, aliases, shadows, missing/mismatched
hashes, empty/relative PATH entries, atomic configuration writes and rollback.
These do not constitute production execution or full VPS integration testing.
No services restarted, maintenance activated, worker limits applied or code
deployed. Model and reasoning configuration unchanged. Await corrected root run.


## Legacy hook preparation — current checkpoint

Administrator reports the launcher, three helpers, operator venv/offline
packages installed; production pip check and health passed. Protected config
exists at `/etc/fastvideos/release-hooks.json`, root-owned0600. All three legacy
services run as `vidapp`; registered queue is `video-downloader` in DB0; DB1 has
no registered queues. These are administrator-provided results, not fresh
assistant VPS checks. Nginx cleanup and account migration remain complete.

Prepared `scripts/prepare_legacy_hooks.py` and the exact procedure in
[LEGACY-HOOK-PREPARATION.md](LEGACY-HOOK-PREPARATION.md). The script checks source,
process environment and worker registrations before atomically configuring
only the three legacy services and DB0 queue, with private rollback state. It
generates a local unprivileged fixture without submitting production work.
Missing future release/Studio directories are not invented or disk-tested;
existing release-parent storage is checked instead. Existing immutable-release
preflight safeguards are preserved and remain blocked for the legacy layout.

Actual Cloud validation: 22 focused tests passed, including real FFmpeg fixture
creation/ffprobe inspection, plus isolated-environment pip check. Root/VPS
end-to-end execution has not occurred. No maintenance gate activation, service
restart, deployment or worker-limit application was performed. Existing
approved media hashes are required; this does not approve binary provenance.
HTTP canary execution, external publishers, Nginx gate wiring, immutable layout,
off-host restoration and previously recorded release gates remain outstanding.
Model/reasoning configuration unchanged. Await administrator preparation result.


## Account migration completed — 2026-12-14

**Administrator-executed result: ACCOUNT_MIGRATION_VERIFIED; exit status0.**
The supplied terminal screenshot shows the pinned migration bundle checksums
passing, baseline-processing check, web admission closure, service restart and
validation, followed by cleanup_schedule=restored, resource_limits=unchanged and
code_deployment=false.

Under the reviewed helper's execution path, this success result follows checks
of all three services' real/effective UID/GID (999/987), expected private runtime
paths, health and a real Media Tools upload/compress/status/download canary.
These are results of the administrator's VPS execution, evidenced by its output;
the assistant did not independently SSH into production. The account migration
gate is complete. Do not rerun the migration or its already completed checks.

The existing web and two legacy workers now use the dedicated account; code,
venv and dependency versions were preserved. Writable data ownership, private
working cookies/HOME/cache paths and service drop-ins were migrated. The retained
root cookie copy was restricted to0600. The cleanup schedule was restored by the
guarded helper. Private ACL/unit snapshots, transaction state and a guarded
rollback command remain in the operator's recorded evidence directory. Keep
those files and all earlier backups private and retained.

The helper's reported service runtime was7.852seconds. This is NOT a measured
website outage or processing-speed benchmark. Its reported104.6M memory peak
belongs to the migration helper unit, not the production workers; it must not
be used to size worker memory limits.

This result supersedes earlier pending-account-migration statements below,
which are retained as history. It does not authorize additional production
changes, deploy the Podcast Studio branch, or resolve the remaining release gates.

**Next preparation:** inspect the worker slice/ancestor controller constraints and
representative worker peak demand, then finalize a reversible resource-limit
pilot with the web/Redis/nginx services outside that worker budget. Resource limits
were deliberately left unchanged; applying them needs a separately approved
concrete change. Off-host actual-dataset restoration, maintained FFmpeg advisory/
provenance evidence, remaining release-tool automation gaps, CI and device gates
retain their prior status. No new local test suite was run for this evidence-only
checkpoint update. Model/reasoning settings and existing backups remain unchanged.


## Latest administrator evidence — 2026-12-13

The root administrator confirms that Nginx duplicate configuration cleanup is
complete: syntax validation passed without duplicate warnings, graceful reload
succeeded, and production health, database, Redis, disk, Media Tools and Google
Search Console verification passed. The supplied terminal screenshot supports
the reload/active, healthy JSON, tools HTTP200 and Google verification results.
All three production services also passed FFmpeg and ffprobe executable-path
verification, according to the administrator. These are administrator-confirmed
production results, not checks rerun by this assistant.

Close the duplicate-vhost cleanup and executable-path selection checks. Do not
repeat them without a relevant configuration change. Path selection alone does
not establish maintained-version/advisory coverage; keep that separate security
evidence item open unless the approved build provenance has been recorded.

The remaining account/resource migration concerns the EXISTING fleet: web plus
two legacy workers, subject to confirmation from the read-only service inventory.
It does not install Studio, switch releases, alter ingress or deploy application
code. The account template now changes only User/Group/UMask, preserving current
sandbox, command and PATH settings to reduce compatibility risk.

Live unit files, current data permissions, effective quotas and package metadata
are not accessible in this Cloud checkout. The new read-only
`scripts/migration_inventory.py` collects allowlisted service metadata and bounded
permission summaries without printing command arguments, environment secrets or
user filenames. Its results are required before site-specific migration commands
can be approved. See section9 of the consolidated administrator runbook for the
inventory, gated migration, validation and rollback sequence.

New preparation validation: six inventory tests passed (environment/argv
redaction, bounded no-symlink-following inspection, invalid-unit rejection and
explicit missing paths); Python compilation and all23 runbook Bash blocks
passed syntax checks. No production inventory or migration has been executed
by the assistant. Completed administrator checks were not repeated.


Operator entry point: [consolidated administrator runbook](ADMINISTRATOR-RUNBOOK.md).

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

## Follow-up release preparation

The [administrator runbook](ADMINISTRATOR-RUNBOOK.md) now consolidates native-media
provenance and binary selection, nginx duplicate removal, account/permission
migration, host-sized worker limits, stable hooks and rollback. New recovery
scripts verify and extract the repository backup format on a separate Ubuntu VM
without root, without recreating links and without executing restored jobs.
The portable kit contains only allowlisted public scripts/docs. Control Python
dependencies have a separate hashed Python3.12/Linux x86_64 lock; application
requirements are unchanged.

Local validation of this preparation (not production validation):

- Initial release-tools regression: 33 tests passed.
- Focused recovery/packager/hook run after additional tests: 15 passed.
- Focused hooks/rollback run after post-start PATH protection: 11 passed.
  These overlapping runs cover 38 distinct tests, not 59 distinct tests.
- Real synthetic SQLite/archive recovery also completed via the command-line
  helper. This was fixture data and contained no Redis RDB.
- Worker slice syntax passed `systemd-analyze --user verify`. System-mode
  verification was unavailable due to `/run/systemd` permissions; live systemd
  controller enforcement was not tested.
- Hashed control dependencies installed offline into a fresh venv;
  `pip check` reported no broken requirements. This is not a vulnerability audit.
- All 16 administrator Bash blocks passed syntax parsing; relative document
  links resolved and whitespace/diff checks passed. Syntax parsing does not
  execute production commands or establish their production applicability.

No full application, native FFmpeg, live Redis, browser, mobile or performance
suite was repeated for these release-tool/documentation changes. Redis binaries
are absent in this workspace; RDB checker failure behavior was unit-tested,
but real RDB loading remains an operator/VM validation step. No claim is made
that the production FFmpeg package has been remediated, nginx changed, workers
migrated or limits enforced. Current private configuration and approved media
provenance must be supplied by the administrator before applying the prepared
steps. Off-host actual-dataset restoration and explicit production approval
remain open gates.

## Administrator inventory screenshots — 2026-12-13

The supplied screenshots confirm root real/effective identities for the web and
both legacy workers. Web uses `/opt/vidapp/venv/bin/gunicorn`; workers use
`/opt/vidapp/venv/bin/python3`. Web DOWNLOAD_DIR is `/var/lib/vidcapture`;
all reported services use `/opt/vidapp/cookies.txt`, currently root:root0644.
Worker HOME is `/root`. The target account does not yet exist; ACL tools are
missing. Available CPU affinity is4; reported RAM is8,131,772KiB (~7.76GiB).
Worker unit-level memory/CPU quotas are infinite; ancestor limits are not known.
The process cgroup records use unified `0::` syntax, but the collector could not
read root cgroup limit files; do not infer that controllers are absent/unlimited.

Inspected `/opt/vidapp` contains31,268 entries (four symlinks), all scanned
nonlink entries root-owned with no group/other write bits; `/var/lib/vidcapture`
contains six root-owned entries. Scans reported no errors/truncation. These
aggregate counts do not prove every file is readable by a new service account.
The cookie permission result warrants a private writable working copy for the
service and restricting the retained root copy; no such change has been applied.

Visible installed distributions include Flask3.1.3, Gunicorn26.0.0, RQ2.10.0,
redis-py8.0.1, yt-dlp2026.7.4, requests2.34.2, NumPy2.4.6, OpenCV-headless5.0.0.93
and Torch2.12.1. Preserve this environment during account migration. Several
versions differ from the repository's application dependency ranges; treat
future reconciliation as a separate compatibility review, not an automatic
upgrade/downgrade during account migration. Absence from the selected metadata
list does not prove an optional dependency is uninstalled.

Remaining prerequisites: controller mount/ancestor limits, existing admission
and writer-drain mechanism, model/cache locations and new-account access checks.
Prepared account/home/cookie changes are described in the administrator runbook;
no permission changes, restarts, deployment or additional production tests were
performed by the assistant.

## Account preparation verified and maintenance authorized

Administrator screenshots confirm ACL tools installed; `vidapp` created with
UID999/GID987; `/var/lib/vidapp-private` and `/var/cache/vidapp` owned by that
account with0700 permissions. A command executed as UID999 passed access checks
for `/opt/vidapp`, `app.py`, `worker.py` and the existing Gunicorn executable.
Package-manager output listed deferred restarts; none is instructed as part of
this account migration. These are screenshot-supported results, not independent
SSH verification by this assistant.

The user subsequently explicitly approved the account migration maintenance
window. This authorization does not deploy new application code or merge branches.
No migration restart or data-ownership change has yet been reported as executed.

A new `scripts/account_migration_ready.py` captures private original unit
definitions into a new0700 directory and checks live RQ worker PID/queue matching,
queue/registry counts and possible scheduled publishers. It uses the existing
production venv; does not import the application, execute jobs, clear queues or
restart services. RQ's Worker.all() was avoided because it can remove stale
registrations; the tool reads worker hashes without changing them. Only its
sanitized summary should be shared; saved unit definitions may contain secrets.
Five targeted tests passed, including wrong/missing worker refusal and read-only
registry behavior. These are mocked Redis tests; actual VPS queue validation is
pending the administrator's execution. Previous completed checks were not rerun.

## Scheduled-writer handling prepared

Administrator output identifies only `/opt/vidapp/cleanup_media_tools.py` in the
matching root cron entry. The readiness snapshot reports queue DB0/name
`video-downloader` and zero work in every checked registry/current-worker field.
The tested scoped cron pause/restore helper is ready for administrator execution
within the existing migration authorization. Actual pause, web admission closure,
final drain, ACL capture and account migration remain pending; no zero-job
snapshot is being presented as a completed maintenance drain.

## Scoped cleanup pause confirmed; account switch prepared

The administrator's screenshot reports CLEANUP_SCHEDULE_PAUSED with no running
cleanup PIDs and services_restarted=false. The private pause directory and restore
command were returned to the operator. Existing migration approval remains valid.
The guarded account-switch tool and public-source bundle are prepared, with nine
focused migration tests passing. It includes automatic rollback on validation
failure and a guarded explicit rollback mode. No actual account switch is claimed
until administrator output confirms the real UID/GID/path and media-canary checks.
Resource-limit application and application-code deployment are excluded from this
account-switch execution; existing backups and model/reasoning settings are kept.
