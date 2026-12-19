# FastVideos consolidated administrator runbook

## Status and execution boundary

Prepared 2026-12-12 on `feat/podcast-studio`. **No production work is authorized by
this document.** The fresh 2.9 GB backup and its SHA-256/Redis/archive checks are
administrator-reported. Actual-dataset off-host restoration remains open.
The current model and reasoning configuration are unchanged.

This is the entry point for release maintenance, recovery and rollback. Existing
rehearsal results remain in [DEPLOYMENT-REHEARSAL.md](DEPLOYMENT-REHEARSAL.md);
do not rerun unchanged checks just to refresh a timestamp. Rerun affected tests
when binaries, units, configuration, code or recovery inputs change.

**Prepared here:** portable offline verifier/extractor and kit builder; worker
budget generator; stronger binary/PATH preflight; exact operator sequence below.
**Not performed:** production package installation, nginx reload, account/ownership
migration, service changes, off-host transfer, actual-data restore or deployment.
**External gates:** administrator-approved binary provenance/maintenance source,
private production inventory, second VM and recovery keys, CI billing, native
mobile testing, actual controller enforcement and operator alert delivery.

All mutating command blocks must run with `set -euo pipefail` in Bash after their
prerequisites and authorization are satisfied. Stop on any failure; never paste
the whole document into a terminal. Values read with `read` are non-secret IDs,
paths and trusted digests. Root is used only for approved production maintenance,
never for backup extraction.

## 1. Prerequisites and private operator record

Use Ubuntu 24.04 LTS or a supported compatible Ubuntu VM, Python 3.12+, Git,
SQLite tooling and a version-compatible Redis checker/server. Recovery must use
a separate VM with no production network routes, mounts or credentials. Install
packages on that NEW VM only (not on the production VPS):

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends python3 python3-venv git sqlite3 redis-tools redis-server ca-certificates openssh-client
sudo systemctl disable --now redis-server
umask 077
install -d -m 700 "$HOME/fastvideos-recovery" "$HOME/fastvideos-recovery/incoming"
```

Expected: Python >=3.12, tooling installed, no system Redis listener. If the
backup requires a newer Redis format/module, obtain the reviewed compatible
version before loading it; never repair the original RDB. Only use package
repositories approved by the administrator.

Record privately: exact candidate SHA; deployed-source/previous-release identity;
UTC backup start/end; full inventory, exclusions and symlink targets; SHA256SUMS
digest via authenticated independent channel; source Redis version/modules;
SQLite snapshot evidence; queue names/instances; active units, timers, cron and
local publishers; credential file paths (not contents); data paths; CPU/RAM/disk
limits; operator/window; rollback trigger and acceptable recovery-point loss.
Do not paste backup archives, environment contents or logs into chat/Git.

## 2. Produce and transfer the portable recovery kit

On a clean trusted feature-branch checkout, choose the full reviewed commit:

```bash
read -r -p 'Reviewed full commit SHA: ' RELEASE_SHA
[[ "$RELEASE_SHA" =~ ^[a-f0-9]{40}$ ]] || exit 1
test -z "$(git status --porcelain)" || exit 1
git switch --detach "$RELEASE_SHA"
python3 scripts/build_recovery_kit.py --output "$HOME/fastvideos-recovery-kit.tar.gz"
```

Expected: a SHA-256 digest and a NEW archive. The builder refuses dirty checkouts
and existing output files. It includes only allowlisted public tooling/docs,
`REVISION` and `SHA256SUMS`, never production data or secrets. Save the printed
archive digest through a trusted independent channel. Transfer with verified
SSH host keys to the recovery VM. On that VM, as an unprivileged user:

```bash
cd "$HOME/fastvideos-recovery"
read -r -p 'Trusted kit archive SHA-256: ' KIT_SHA
[[ "$KIT_SHA" =~ ^[a-f0-9]{64}$ ]] || exit 1
printf '%s  %s\n' "$KIT_SHA" fastvideos-recovery-kit.tar.gz | sha256sum --check --strict
# Only extract after the trusted kit checksum passes. This kit has no links.
test ! -e fastvideos-recovery-kit || exit 1
tar --no-same-owner --no-same-permissions -xzf fastvideos-recovery-kit.tar.gz
cd fastvideos-recovery-kit
sha256sum --check --strict SHA256SUMS
cat REVISION
```

Keep the kit and actual backup separate. Copy the production backup using
operator-approved SFTP/private encrypted storage, verified SSH fingerprints and
encryption at rest; preserve existing copies. Do not create public download
URLs. Use the transfer/key custody requirements in [OFF-HOST-RESTORE.md](OFF-HOST-RESTORE.md).
No source-side transfer or encryption command is authorized by this runbook.

## 3. Verify and extract an actual backup on the isolated VM

The helper supports the repository backup format: flat `SHA256SUMS`,
`manifest.json`, `files.tar.gz` with `filesystem/` prefix, SQLite snapshots inside
the archive and separately checksummed Redis RDBs. If the new backup differs,
stop and adapt the reviewed inventory; do not rename arbitrary files to fit.
As the recovery user, with the copied directory owned by that user and mode0700:

```bash
cd "$HOME/fastvideos-recovery/fastvideos-recovery-kit"
read -r -p 'Trusted production SHA256SUMS file digest: ' BACKUP_SUMS_SHA
python3 scripts/recovery_kit.py \
  --incoming "$HOME/fastvideos-recovery/incoming" \
  --destination "$HOME/fastvideos-recovery/restored-01" \
  --trusted-sums-sha256 "$BACKUP_SUMS_SHA" \
  --max-expanded-gib 50 --max-members 200000
```

Set size/member limits from the inventory, not the compressed 2.9 GB size. Expected:
`EXTRACTED_AND_CHECKED_NOT_APPLICATION_RESTORED`. The helper checks every listed
checksum, RDB integrity and SQLite integrity; refuses root, traversal, special
files, overwrites, unexpected layout and excessive expansion. Files are private
and non-executable. **All links are inventoried but not recreated**, including
venv and certificate links. Review private `recovery-evidence.json`, explicitly
map required links within the recovery tree and rebuild the venv. Missing DB
snapshots/coverage remain gaps even if extraction succeeds. A failed partial
extraction is never reused; retain it privately and use a new destination.

For each copied RDB, first select a verified artifact and use a dedicated private
Unix-socket Redis, never the system Redis. Run in a separate terminal on the
recovery VM only; do not start RQ workers or schedulers:

```bash
umask 077
install -d -m 700 "$HOME/fastvideos-recovery/redis-01"
read -r -p 'Absolute path of verified copied RDB: ' RDB_FILE
test -f "$RDB_FILE" && test ! -L "$RDB_FILE" || exit 1
test ! -e "$HOME/fastvideos-recovery/redis-01/dump.rdb" || exit 1
cp --no-clobber -- "$RDB_FILE" "$HOME/fastvideos-recovery/redis-01/dump.rdb"
redis-server --port 0 --unixsocket "$HOME/fastvideos-recovery/redis-01/redis.sock" \
  --unixsocketperm 700 --dir "$HOME/fastvideos-recovery/redis-01" \
  --dbfilename dump.rdb --save '' --appendonly no --daemonize no
```

In another terminal, `redis-cli -s "$HOME/fastvideos-recovery/redis-01/redis.sock" PING`
must return `PONG`. Use `INFO keyspace` for database counts, compare private
capture evidence and account for expired TTLs. Do not print key values or
execute queued/pickled jobs. End with `redis-cli -s
"$HOME/fastvideos-recovery/redis-01/redis.sock" SHUTDOWN NOSAVE`.
Run application checks with recreated test credentials and disposable queues as
specified in OFF-HOST-RESTORE; record RTO/RPO, missing paths and acceptance.
Extraction/RDB loading alone is not a passed application restore.

## 4. FFmpeg remediation preparation and approved installation

The earlier rehearsal used a hash-verified isolated build; that does not prove
production patching or current security coverage. Administrator must approve a
maintained source (Ubuntu security/ESM channel or verified upstream binary),
architecture, version and advisory/fix coverage, plus matching ffprobe. A high
version number or successful encode is not security evidence. Do not download
`latest` during a maintenance window. Keep provenance, archive digest and binary
digests in the private change record; do not run unverified binaries as root.

On the replica, unpack the approved artifact as an unprivileged user, verify
trusted hashes, run `ffmpeg -version`, `ffprobe -version`, check required encoders
(libx264/AAC), filters (scale/crop/ass/subtitles) and approved fixture exports.
If the artifact lacks required subtitle filters, reject it. Supply the verified
binary pair in a reviewed `APPROVED_MEDIA_DIR`; do not guess a download URL.

**ONLY AFTER explicit production maintenance authorization**, with approved
`MEDIA_ID` containing only letters/digits/dot/underscore/hyphen:

```bash
read -r -p 'Approved media build ID: ' MEDIA_ID
[[ "$MEDIA_ID" =~ ^[A-Za-z0-9._-]+$ && "$MEDIA_ID" != '.' && "$MEDIA_ID" != '..' ]] || exit 1
read -r -p 'Absolute staged approved media directory: ' APPROVED_MEDIA_DIR
read -r -p 'Trusted ffmpeg SHA256: ' FFMPEG_SHA
read -r -p 'Trusted ffprobe SHA256: ' FFPROBE_SHA
[[ "$FFMPEG_SHA" =~ ^[a-f0-9]{64}$ && "$FFPROBE_SHA" =~ ^[a-f0-9]{64}$ ]] || exit 1
printf '%s  %s\n' "$FFMPEG_SHA" "$APPROVED_MEDIA_DIR/ffmpeg" "$FFPROBE_SHA" "$APPROVED_MEDIA_DIR/ffprobe" | sha256sum --check --strict
test ! -e "/opt/fastvideos/media/$MEDIA_ID" || exit 1
sudo install -d -o root -g root -m 755 "/opt/fastvideos/media/$MEDIA_ID"
sudo install -o root -g root -m 755 "$APPROVED_MEDIA_DIR/ffmpeg" "$APPROVED_MEDIA_DIR/ffprobe" "/opt/fastvideos/media/$MEDIA_ID/"
```

Refuse an existing build directory before install; immutable builds must never
be overwritten. Record `readlink -f /opt/fastvideos/media-bin` if it exists. While
admission is held and workers drained, create a new temporary symlink then rename
it atomically over `media-bin`; only if the existing target is a symlink or absent:

```bash
test ! -e /opt/fastvideos/media-bin || test -L /opt/fastvideos/media-bin || exit 1
sudo ln -s "/opt/fastvideos/media/$MEDIA_ID" /opt/fastvideos/media-bin.next
sudo mv -T /opt/fastvideos/media-bin.next /opt/fastvideos/media-bin
```

Install `deploy/vidapp-media-path.conf` as `20-media-path.conf` in each reviewed
web/worker `.service.d` directory. Use `install -d /etc/systemd/system/UNIT.service.d` and
`install -m 644 deploy/vidapp-media-path.conf /etc/systemd/system/UNIT.service.d/20-media-path.conf`
for each literal reviewed unit name; save any existing drop-in first.
Record binary SHA256 values in the protected
hook JSON. Do not set PATH/LD_PRELOAD/LD_LIBRARY_PATH in EnvironmentFiles; review
those privately. Preflight checks both configured PATH and running MainPID PATH,
protected binary paths/hashes and venv shadows in both releases. A service start
under the new environment and real private canary are still required.
Rollback: restore the recorded previous symlink and drop-ins, daemon-reload,
restart drained services, verify health/canary. If the old media build is vulnerable,
keep public processing disabled until a secure alternative is verified.

## 5. Nginx cleanup (approved window only)

Do not replace the canonical vhost: preserve all existing routes, TLS, redirects,
security headers, upload/proxy settings and unrelated sites. First capture private
configuration and identify which enabled path owns each hostname/port. Historical
audit found `vidapp` and `vidapp.google-backup`; confirm current state before action.

```bash
umask 077
CHANGE_DIR=$(mktemp -d /root/fastvideos-maintenance.XXXXXXXX)
chmod 700 "$CHANGE_DIR"
nginx -T > "$CHANGE_DIR/nginx-before.txt" 2>&1
cp -a /etc/nginx "$CHANGE_DIR/nginx"
```

Only after reviewing the duplicate's content, and confirming `vidapp` contains
all required directives, remove the duplicate from the enabled include set by
moving it to a unique private backup location (never delete its target):

```bash
mv -- /etc/nginx/sites-enabled/vidapp.google-backup "$CHANGE_DIR/vidapp.google-backup.enabled"
nginx -t
```

Expected: successful test **and no conflicting FastVideos server-name warnings**.
If validation fails, immediately move the entry back; no reload occurred.
Install the persistent maintenance directory via the supplied tmpfiles file,
then merge `deploy/nginx-maintenance.conf` into the public HTTPS server. Keep
ACME renewal/HTTP redirects working; ensure any other public processing ingress
also honors the gate. Gunicorn must be loopback-only. Verify the config and, only
under approval, `systemctl reload nginx`. Test every affected hostname, TLS and
legacy route. Rollback: restore the exact saved canonical file plus the moved
enabled entry, `nginx -t`, then reload. Do not overwrite unrelated newer edits.

## 6. Dedicated account and resource limits (replica first)

Keep the account name `vidapp` consistent with supplied units. If it exists,
inspect its identity/groups; do not silently repurpose another account.
Approved production commands, only after admission/drain and private config backup:

```bash
getent passwd vidapp || useradd --system --user-group --home-dir /var/lib/vidcapture --no-create-home --shell /usr/sbin/nologin vidapp
install -d -o vidapp -g vidapp -m 700 /var/lib/fastvideos-studio /var/cache/fastvideos-models
```

Review a private explicit list of mutable data roots: `/var/lib/vidcapture`, the
actual `MEDIA_TOOLS_DIR`, Studio storage and model cache. Save original numeric
owners, modes and ACLs for rollback. Do not recursively chown `/opt/vidapp`, `/etc`,
venvs, releases, backups or TLS. Do not follow symlinks or traverse other mounts.
For each **reviewed existing data root** `DATA_ROOT`, after stopping every writer,
with ACL tooling installed under the approved maintenance plan, save a separate
private ownership/mode/ACL record (set a unique `ACL_RECORD` under `CHANGE_DIR`):

```bash
test ! -e "$ACL_RECORD" || exit 1
find "$DATA_ROOT" -xdev \( -type d -o -type f \) -exec getfacl -p -- {} + > "$ACL_RECORD"
```

Rollback those metadata changes with `setfacl --restore="$ACL_RECORD"` while
writers remain stopped; inspect failures before restarting. Then migrate:

```bash
find "$DATA_ROOT" -xdev -type d -exec chown vidapp:vidapp -- {} +
find "$DATA_ROOT" -xdev -type f -exec chown vidapp:vidapp -- {} +
```

Existing modes must permit the dedicated owner; do not make directories public.
Systemd reads root-owned EnvironmentFiles before dropping privileges. Cookie/token
files directly opened by the application need separately reviewed read-only group
access; never grant access to unrelated credentials. Recreate both venvs at their
final absolute release paths; keep release/control code root-owned and nonwritable
by `vidapp`. Use `current/.venv/bin/python`, never a writable executable wrapper.

The supplied `deploy/vidapp-account.conf` is a minimal account drop-in for
existing web/legacy units. Install it as `30-account.conf` in each reviewed
`.service.d` directory after saving any prior file. Preserve reviewed command arguments and add User,
Group, UMask=0077, NoNewPrivileges=true and PrivateTmp=true. After replica testing,
apply ProtectSystem=strict, ProtectHome=true and an explicit ReadWritePaths list
covering all inventoried mutable roots. Run all legacy features under these
restrictions before rollout. Install Studio's supplied units separately.
Unit account changes require restart; daemon-reload alone does not migrate a PID.

Use the root-owned mode0700 `CHANGE_DIR` created in section5 for generated
configuration; do not stage root-installed unit files at predictable shared `/tmp`
paths. Confirm that directory is private before generating or installing files.

Generate (do not install automatically) a budget from the host's effective CPU
and RAM entitlement. Use the smaller of host and cgroup/hypervisor limits:

```bash
python3 scripts/worker_budget.py --cpus 4 --ram-mib 8192 --format slice > "$CHANGE_DIR/fastvideos-workers.slice"
systemd-analyze verify "$CHANGE_DIR/fastvideos-workers.slice"
```

Replace 4/8192 with the recorded entitlement. Expected for that host: aggregate
150% CPU, MemoryHigh3072M, MemoryMax4096M, TasksMax256. Fewer than2CPUs/6GiB refuses
the two-worker pilot: design a serialized schedule before proceeding. Under authorization, run
`install -m 644 "$CHANGE_DIR/fastvideos-workers.slice" /etc/systemd/system/fastvideos-workers.slice`
and install `deploy/worker-budget.conf` as `40-budget.conf` in each worker
`.service.d` directory (save prior files). Apply the
rendered slice and `deploy/worker-budget.conf` to **both** processing units only;
keep web/nginx/Redis outside the worker slice. Start one legacy and one Studio
worker; leave the second legacy worker and cleanup timer stopped during cutover.
Archive their prior enabled/active states, then restore only at the approved stage.
Do not reduce Redis limits below its current dataset usage. Budget web/Redis,
backup compression and disk separately; queue admission/disk quotas remain needed.

Validate changed units with `systemd-analyze verify` on their absolute file paths;
then `systemctl daemon-reload` before the approved service restarts.
After approved start, verify `systemctl show fastvideos-workers.slice -p
CPUQuotaPerSecUSec -p MemoryHigh -p MemoryMax -p TasksMax -p ControlGroup` and kernel
cgroup files `cpu.max`, `memory.high`, `memory.max`, `pids.max`. Confirm actual unit
UIDs are nonroot and no OOM events. Alarm on OOM/restarts, disk below reserve,
oldest-job age and repeated processing failures; exercise delivery to the operator.
Rollback account/budget changes only after drain: restore saved drop-ins/ACLs and
owners, daemon-reload/restart, verify canary; do not reopen a known-insecure root
worker configuration without a separately accepted remediation decision.

## 7. Stable hooks, immutable releases and cutover gate

Use the existing reviewed control scripts; do not use legacy `deploy.sh`.
Build both legacy and candidate releases under `/opt/fastvideos/releases`, keep
mutable paths external, and prove the legacy release boots through `current`
before cutover. Migration of the flat live tree needs an approved rehearsal;
there is intentionally no blind copy/overwrite command for unknown live paths.
Set `CONTROL_LOCK` to the absolute path of `deploy/control-requirements.lock`
from the reviewed checkout. This pins the tested Python3.12/Linux x86_64 control
dependencies and wheel hashes; regenerate/review for other platforms. Stage its
wheels using `python3 -m pip download --require-hashes -r "$CONTROL_LOCK" -d "$WHEELHOUSE"`
on the replica. Set `WHEELHOUSE` to that verified private wheel directory. Keep
the lock and wheels for rollback. From the reviewed
candidate checkout, install stable controls only under approval:

```bash
install -d -o root -g root -m 755 /opt/fastvideos/control
install -m 644 scripts/release_vps.py scripts/backup_vps.py scripts/vidapp_release_hooks.py scripts/vidapp_release_preflight.py scripts/vidapp_private_canary.py /opt/fastvideos/control/
python3 -m venv /opt/fastvideos/control/.venv
/opt/fastvideos/control/.venv/bin/pip install --no-index --find-links "$WHEELHOUSE" --require-hashes -r "$CONTROL_LOCK"
install -m 755 deploy/vidapp-hooks /opt/fastvideos/control/hooks
install -d -o root -g root -m 700 /etc/fastvideos
# New config only: do not overwrite an existing protected configuration.
test ! -e /etc/fastvideos/release-hooks.json || exit 1
install -m 600 deploy/vidapp-release-hooks.example.json /etc/fastvideos/release-hooks.json
install -m 644 deploy/fastvideos-release.tmpfiles.conf /etc/tmpfiles.d/fastvideos-release.conf
systemd-tmpfiles --create /etc/tmpfiles.d/fastvideos-release.conf
```

Resolve/pin dependency versions on the replica and reuse that reviewed lock/wheel
set for production rather than resolving new versions during cutover. Privately
edit the JSON to actual queue names, both local Redis instances/DBs, units, media
digests, persistent paths and licensed canary. Never leave example digest strings.
Both previous and candidate releases must support every service in the cutover
list, including Studio; otherwise prepare a different reviewed rollback service
plan before proceeding. A deliberately stopped pilot unit may be listed in
`baseline_inactive_units`; do not exempt existing web/legacy services.
The smoke hook requires every configured unit to be active with the approved
process PATH before the media canary.
Control dependencies/paths must be root-owned; gate directory must be root-owned
0755 so nginx can test marker existence. Root-only hook config must not be symlinked.

```bash
export FASTVIDEOS_HOOK_CONFIG=/etc/fastvideos/release-hooks.json
PREVIOUS=$(readlink -f /opt/fastvideos/current)
CUTOVER_UNITS_JSON=$(/opt/fastvideos/control/.venv/bin/python -c 'import json; print(json.dumps(json.load(open("/etc/fastvideos/release-hooks.json"))["units"]))')
/opt/fastvideos/control/hooks contract "$CUTOVER_UNITS_JSON"
/opt/fastvideos/control/hooks preflight "$PREVIOUS" "/opt/fastvideos/releases/$RELEASE_SHA" "$CUTOVER_UNITS_JSON"
```

Expected: exit0, no duplicate hostname warning, nonroot active units using current,
approved binaries and sufficient free disk. **This is not deployment approval.**
Review hook JSON units against CLI units: they must match exactly. Stop/disable
all scheduled/local publishers and cleanup timers under approval; the nginx gate
alone cannot stop those writers. Drain checks queued, started, deferred and
scheduled jobs; outstanding future jobs need an explicit quarantine plan, not
queue deletion. Only after actual-data restore sign-off, accepted recovery point
and explicit release approval, use the gated command in DEPLOYMENT-REHEARSAL.md
with all inventoried `--include` paths and the approved SHA. It takes a NEW backup;
the already verified 2.9 GB checkpoint backup is retained.

## 8. Rollback and acceptance

Automatic rollback closes admission, refuses nonidle queues, restores previous
pointer, runs health/canary and only then reopens. If any stage fails, keep the
persistent marker and all artifacts. Do not retry until the failure is understood.
For a manual rollback under the approved incident plan, with all publishers
stopped and the exact recorded previous immutable path available:

```bash
export FASTVIDEOS_HOOK_CONFIG=/etc/fastvideos/release-hooks.json
/opt/fastvideos/control/hooks enter
/opt/fastvideos/control/hooks quarantine
systemctl stop vidapp.service vidapp-worker@1.service studio-worker@1.service
# PREVIOUS must be the private pre-cutover record, NOT current after cutover.
[[ "$PREVIOUS" == /opt/fastvideos/releases/* ]] || exit 1
test -d "$PREVIOUS" && test -x "$PREVIOUS/.venv/bin/python" || exit 1
ln -s "$PREVIOUS" /opt/fastvideos/current.rollback
mv -T /opt/fastvideos/current.rollback /opt/fastvideos/current
systemctl start vidapp.service vidapp-worker@1.service studio-worker@1.service
curl --fail --silent --show-error http://127.0.0.1:8000/healthz
/opt/fastvideos/control/hooks smoke previous
```

Run as a fail-fast script (`set -e`) or stop manually on **any nonzero command**;
never continue a failed quarantine. Verify health JSON reports redis/disk/database
`ok`. Reopening with `hooks leave` requires that health, auth/ownership, all legacy
routes and private media canary pass and rollback privacy constraints in ROLLBACK
are met. Keep new private jobs quarantined: old code may not enforce ownership.
If service/config migration must also roll back, restore saved unit/environment
and nginx configuration first and validate it; pointer rollback alone is insufficient.

**Never automatically import SQLite/RDB backups during code rollback.** Data
restoration is a separate authorized action with explicit accepted loss of newer
jobs/files. Retain the candidate, previous release, all backups, private evidence
and failed canary results. Do not delete backups to free space during an incident.
Final acceptance includes actual cgroup enforcement, sustained processing,
operator alerts, public/private ingress behavior and no legacy regressions.


## Review continuation — 2026-12-13 (historical findings)

Repository continuation: exact service-set validation, an explicit coordinator/hook
protocol handshake, and a fresh smoke receipt before admission reopening are now
implemented and tested. The installed VPS helpers have NOT been upgraded. Upgrade
coordinator and hooks together only in a separately approved release. Recursive release-tree ownership/ACL enforcement is now implemented and tested
in the repository preflight. Actual staged permissions and control dependencies
still require operator review; the historical findings below describe the old code. See
[continuation validation](CONTINUATION-AUDIT.md) for current evidence.


Documentation-only review of feature commit `939effba205dbf71deded30df6ad4b85ef52a311`
identified additional automation gaps. Keep these as release gates until the
operator checks are recorded or tested automated guards are added:

- The cutover CLI service list and hook JSON `units` are independently supplied.
  Existing code does not enforce equality. Compare exact names and reject omissions,
  extra services and duplicates before running the cutover. A hook can otherwise
  validate a different service set from the one that gets restarted.
- Root ownership checks cover selected control paths and their ancestors, not
  every file inside both release trees. Inspect all application code, venv files,
  control dependencies and resolved symlink targets for unprivileged write access,
  including ACLs. A root-owned release directory alone does not establish immutable
  contents. Resolve findings in the staged replica; do not blindly chown production.
- The standalone `leave` hook removes the admission marker; it does not itself
  verify that health/canary checks have passed. Restrict its use to the validated
  orchestrated path or the explicitly checked manual incident procedure above.

Next targeted tests should cover mismatched service sets, writable nested release
files/symlink targets and failed smoke checks preserving admission closure. Do not
repeat the unrelated application suites merely to refresh previous evidence.

The Cloud workspace could not start for this continuation:
`caas_session_limit_reached` (HTTP429 during container creation). No new shell,
Redis, FFmpeg, systemd or application tests were executed. GitHub source review
and this documentation update do not resolve those runtime validation gates.
No production settings, backups, deployment, model or reasoning configuration
were changed. The previously built recovery kit remains tied to commit
`939effb`; use this updated runbook alongside it until a new kit is built and
verified in a working workspace.

## 9. Current fleet account migration — 2026-12-13

**Use this section for the current account/resource change.** Sections4/5 are
already administrator-confirmed for Nginx cleanup and executable-path selection;
do not repeat them. This section does not deploy Studio or convert the flat live
layout. The likely current fleet is `vidapp.service`, `vidapp-worker@1.service`,
`vidapp-worker@2.service`; confirm the actual names from inventory. Do not substitute
`studio-worker@1.service` for an existing worker. No commands below have been run
against production by the assistant.

### A. Read-only discovery (no restarts, ownership or limits changes)

The Cloud checkout cannot inspect your VPS. Obtain `scripts/migration_inventory.py`
from the reviewed feature commit using an authenticated checkout or a verified
file transfer. Do not download an unpinned moving branch and execute it as root.
From the root terminal, set `INVENTORY_SCRIPT` to that verified file's absolute path:

```bash
set -euo pipefail
umask 077
read -r -p 'Absolute path of verified migration_inventory.py: ' INVENTORY_SCRIPT
test -f "$INVENTORY_SCRIPT" && test ! -L "$INVENTORY_SCRIPT" || exit 1
MIGRATION=$(mktemp -d /root/fastvideos-account-migration.XXXXXXXX)
chmod 700 "$MIGRATION"
python3 "$INVENTORY_SCRIPT" \
  --unit vidapp.service --unit vidapp-worker@1.service --unit vidapp-worker@2.service \
  --path /opt/vidapp --path /var/lib/vidcapture > "$MIGRATION/inventory.json"
cat "$MIGRATION/inventory.json"
printf 'Keep this private change directory: %s\n' "$MIGRATION"
```

Expected: JSON with service UID/GID, unit/drop-in paths, current sandbox and
resource settings, active process UID/GID, allowlisted runtime path settings,
package versions and bounded filesystem ownership counts. No raw argv,
passwords, environment file contents or customer filenames are emitted. Inspect
path metadata before sharing. Errors/truncated scans and missing dependencies
are unresolved evidence, not successful checks. No Nginx/FFmpeg checks run here.
If data/model roots differ, inspect those additional explicit paths in a focused
follow-up; do not rescan unchanged trees. Privately review actual EnvironmentFiles,
cron/timers and local job publishers, without sending their contents to chat.

**Stop before B until this evidence is reviewed.** In particular, confirm:

- Existing account `vidapp` is dedicated, nonroot and has an appropriate group;
  if absent, account creation is an authorized maintenance step, not discovery.
- All three services' actual unit names, interpreter path, working directory,
  group memberships, read/write paths, DynamicUser/chroot and sandbox settings.
- Complete mutable roots including SQLite parent directories/WAL, downloads,
  Media Tools, temporary files and model caches. Identify paths under `/root`;
  relocate only reviewed caches/credentials under separate approval, never make
  `/root` traversable by the service account.
- Required Python distributions are present; package metadata inspection is not
  an import/ABI test. No application import occurs during inventory.
- Actual CPU/RAM entitlement, ancestor cgroup limits, worker peaks, free disk,
  and available `getfacl`, `setfacl`, `runuser`, `systemd-analyze`. ACLs and symlink
  targets need private review beyond the summary. Do not silently install packages.

### B. Stage changes without restarting (after explicit maintenance authorization)

Run in root Bash with `set -euo pipefail`. Resume the recorded private `MIGRATION`
directory; never create over old evidence. Set `REVIEWED_CHECKOUT` to the approved
isolated tooling checkout, **not** `/opt/vidapp`. Set CPU/RAM values from A; the
following inputs have no guessed defaults:

```bash
read -r -p 'Reviewed tooling checkout: ' REVIEWED_CHECKOUT
read -r -p 'Effective CPU count for this VPS: ' EFFECTIVE_CPUS
read -r -p 'Effective RAM in MiB for this VPS: ' EFFECTIVE_RAM_MIB
python3 "$REVIEWED_CHECKOUT/scripts/worker_budget.py" \
  --cpus "$EFFECTIVE_CPUS" --ram-mib "$EFFECTIVE_RAM_MIB" --format slice \
  > "$MIGRATION/fastvideos-workers.slice"
systemd-analyze verify "$MIGRATION/fastvideos-workers.slice"
getent passwd vidapp || useradd --system --user-group --home-dir /var/lib/vidcapture --no-create-home --shell /usr/sbin/nologin vidapp
id vidapp
```

Do not reuse an unrelated existing identity. Resolve small-host refusal by
planning serialized processing, not bypassing the minimum budget. The shared
slice limits both existing workers together; web/nginx/Redis stay outside it.
This is a conservative pilot, not a measured optimal limit. No model change or
new dependency is required for the account migration.

Once A confirms the three names, preserve the original unit definitions/settings
privately (these files can contain credentials). Confirm neither new drop-in name
nor the slice already exists, including broken symlinks; otherwise reconcile the
existing configuration rather than overwrite it:

```bash
UNITS=(vidapp.service vidapp-worker@1.service vidapp-worker@2.service)
WORKERS=(vidapp-worker@1.service vidapp-worker@2.service)
for unit in "${UNITS[@]}"; do
  systemctl cat "$unit" > "$MIGRATION/$unit.before.txt"
  systemctl show "$unit" -p ActiveState -p UnitFileState > "$MIGRATION/$unit.state.txt"
  target="/etc/systemd/system/$unit.d/60-fastvideos-account-migration.conf"
  test ! -e "$target" && test ! -L "$target" || exit 1
done
for unit in "${WORKERS[@]}"; do
  target="/etc/systemd/system/$unit.d/60-fastvideos-worker-limits.conf"
  test ! -e "$target" && test ! -L "$target" || exit 1
done
test ! -e /etc/systemd/system/fastvideos-workers.slice && test ! -L /etc/systemd/system/fastvideos-workers.slice || exit 1
```

Before installing anything, prove `vidapp` can traverse/read the confirmed code
and interpreter paths, and read any required cookies/token files. Use `runuser -u
vidapp -- test -r FILE` / `test -x DIRECTORY_OR_EXECUTABLE` for each inventoried
path. These new-user permission checks do not repeat FFmpeg path verification.
Do not recursively change code ownership or grant every archived secret to the
account. If access fails, prepare narrowly scoped permissions from A first.
For ABI/import smoke use the **confirmed** `PYTHON_BIN` with `-B` and import only
installed third-party packages; never import `app` during staging because it can
start publishers or modify data. Capture failures privately.

### C. Drain, migrate and restart with the shortest practical interruption

A working admission gate must already be established and tested. Nginx duplicate
cleanup alone does **not** establish that the maintenance snippet is installed.
Use the site's approved gate and stop all local publishers/cleanup timers, then
let both workers finish. Record their prior active/enabled states. Do not use
`hooks enter` unless its actual config and ingress integration were verified.
If no admission gate exists, prepare one under separate authorization; do not
start ownership changes while new jobs can arrive. No exact gate command can be
selected from the evidence provided so far.

After verified queue idle, stop only the confirmed fleet; do not restart Redis
or Nginx. Drain time depends on outstanding jobs. Code/dependency installation
and model downloads must be completed before this short stopped-service phase.

```bash
systemctl stop "${UNITS[@]}"
for unit in "${UNITS[@]}"; do
  test "$(systemctl show "$unit" -p ActiveState --value)" = inactive || exit 1
  test "$(systemctl show "$unit" -p MainPID --value)" = 0 || exit 1
done
```

Confirm no child process or independent publisher still writes these roots.
Only when A confirms the default data root covers all mutable files, use this
array; otherwise replace it with the explicit reviewed non-overlapping roots.
Reject symlink roots, `/`, `/etc`, `/opt` and `/root`; inspect additional mounts.
Save metadata before changing ownership; the earlier backups are not overwritten:

```bash
DATA_ROOTS=(/var/lib/vidcapture)
index=0
for data in "${DATA_ROOTS[@]}"; do
  test -d "$data" && test ! -L "$data" || exit 1
  case "$data" in /|/etc|/opt|/root) exit 1;; esac
  record="$MIGRATION/data-$index.acl"
  test ! -e "$record" && test ! -L "$record" || exit 1
  find "$data" -xdev \( -type d -o -type f \) -exec getfacl -p -- {} + > "$record"
  find "$data" -xdev -type d -exec chown vidapp:vidapp -- {} +
  find "$data" -xdev -type f -exec chown vidapp:vidapp -- {} +
  index=$((index + 1))
done
for unit in "${UNITS[@]}"; do
  install -d -o root -g root -m 755 "/etc/systemd/system/$unit.d"
  install -o root -g root -m 644 "$REVIEWED_CHECKOUT/deploy/vidapp-account.conf" \
    "/etc/systemd/system/$unit.d/60-fastvideos-account-migration.conf"
done
install -o root -g root -m 644 "$MIGRATION/fastvideos-workers.slice" /etc/systemd/system/fastvideos-workers.slice
for unit in "${WORKERS[@]}"; do
  install -o root -g root -m 644 "$REVIEWED_CHECKOUT/deploy/worker-budget.conf" \
    "/etc/systemd/system/$unit.d/60-fastvideos-worker-limits.conf"
done
systemctl daemon-reload
systemd-analyze verify "${UNITS[@]}"
systemctl start "${UNITS[@]}"
```

The account drop-in changes only User/Group/UMask. It deliberately preserves
ExecStart, WorkingDirectory, existing PATH and sandbox settings. New PrivateTmp
or filesystem hardening is deferred to a separate compatibility change because
legacy tools may share temporary paths between web and workers. Stop at any
failure and use D; do not reopen admission as a workaround.

### D. Validate the changed identity/limits, or roll back

These checks validate NEW operating conditions after migration; the already
completed Nginx cleanup and media-path discovery need not be repeated.

```bash
for unit in "${UNITS[@]}"; do
  systemctl is-active --quiet "$unit"
  test "$(systemctl show "$unit" -p User --value)" = vidapp
  pid=$(systemctl show "$unit" -p MainPID --value)
  test "$pid" -gt 0
  awk -v uid="$(id -u vidapp)" -v gid="$(id -g vidapp)" '
    /^Uid:/ {seen_uid=1; for(i=2;i<=5;i++) if($i!=uid) bad=1}
    /^Gid:/ {seen_gid=1; for(i=2;i<=5;i++) if($i!=gid) bad=1}
    END {exit (bad || !seen_uid || !seen_gid)}' "/proc/$pid/status"
done
test "$(systemctl show vidapp.service -p Slice --value)" != fastvideos-workers.slice
systemctl show fastvideos-workers.slice -p CPUQuotaPerSecUSec -p MemoryHigh -p MemoryMax -p TasksMax -p ControlGroup
for unit in "${WORKERS[@]}"; do
  test "$(systemctl show "$unit" -p Slice --value)" = fastvideos-workers.slice
done
```

Verify real/effective process IDs match `id vidapp`, not just unit properties.
Inspect `cpu.max`, `memory.high`, `memory.max`, `pids.max` at the reported slice
cgroup and inherited ancestors. Verify web is not assigned to this slice. Then
run private health plus one permitted upload/process/download per worker queue,
SQLite writes and model/cache access as applicable; check permission errors,
OOM events, job failures and restarts. Reopen admission only after passing; resume
only the recorded publishers/timers. Do not rerun unrelated Google/Nginx checks.

If migration fails, keep admission closed and stop the affected fleet. Under the
approved rollback plan remove **only the new files whose absence was recorded in
B**, restore original data metadata, and restart the unchanged code/units:

```bash
systemctl stop "${UNITS[@]}"
for unit in "${UNITS[@]}"; do
  rm -- "/etc/systemd/system/$unit.d/60-fastvideos-account-migration.conf"
done
for unit in "${WORKERS[@]}"; do
  rm -- "/etc/systemd/system/$unit.d/60-fastvideos-worker-limits.conf"
done
rm -- /etc/systemd/system/fastvideos-workers.slice
for record in "$MIGRATION"/data-*.acl; do
  test -f "$record" || exit 1
  setfacl --restore="$record"
done
systemctl daemon-reload
systemctl start "${UNITS[@]}"
```

If installation was partial, remove only the subset actually installed; a missing
file stops this fail-fast example and needs operator reconciliation. ACL restore
covers files captured before migration; inventory any newly created canary files
and correct their ownership individually. Do not recursively force everything to
root. Stop/reconcile any still-running descendants before metadata restoration.
No data/Redis restore, package rollback, code switch or account deletion is needed.
Verify previous private health/processing and obtain operator acceptance before
reopening an old root-worker configuration. Keep every backup and the migration
evidence. Actual minimal downtime and production success cannot be claimed until
this sequence has been rehearsed with the real inventory and authorized on the VPS.

### Current-inventory adjustment: private HOME, cookies and caches

The administrator's screenshots now establish root identities for all three
current services, the existing venv entry points, root-owned code/data and the
shared root:root0644 cookie file. Keep the venv and application code unchanged.
Do not move secrets into the download directory. Plan a separate private service
home `/var/lib/vidapp-private` and model cache `/var/cache/vidapp` so public media
routing/cleanup cannot accidentally touch credentials. Add these paths to the
private backup inventory; model weights can be treated as reproducible only if
provenance and redownload availability have been recorded.

The following is **prepared only**, to insert into section9C AFTER authorization,
admission closure, successful drain and all three services stopped. Confirm these
paths and new drop-in/env filenames are unused before this stage. If paths already
exist, review them instead of overwriting. The `vidapp` account must already exist:

```bash
test ! -e /var/lib/vidapp-private && test ! -L /var/lib/vidapp-private || exit 1
test ! -e /var/cache/vidapp && test ! -L /var/cache/vidapp || exit 1
test ! -e /etc/vidapp-account-migration.env && test ! -L /etc/vidapp-account-migration.env || exit 1
test -f /opt/vidapp/cookies.txt && test ! -L /opt/vidapp/cookies.txt || exit 1
for unit in "${UNITS[@]}"; do
  target="/etc/systemd/system/$unit.d/70-fastvideos-private-paths.conf"
  test ! -e "$target" && test ! -L "$target" || exit 1
done
install -d -o vidapp -g vidapp -m 700 /var/lib/vidapp-private /var/cache/vidapp
install -o vidapp -g vidapp -m 600 /opt/vidapp/cookies.txt /var/lib/vidapp-private/cookies.txt
chmod 600 /opt/vidapp/cookies.txt
printf '%s\n' 'HOME=/var/lib/vidapp-private' 'XDG_CACHE_HOME=/var/cache/vidapp' 'HF_HOME=/var/cache/vidapp/huggingface' 'TORCH_HOME=/var/cache/vidapp/torch' 'YTDLP_COOKIES_FILE=/var/lib/vidapp-private/cookies.txt' > "$MIGRATION/private-paths.env"
install -o root -g root -m 600 "$MIGRATION/private-paths.env" /etc/vidapp-account-migration.env
printf '%s\n' '[Service]' 'EnvironmentFile=/etc/vidapp-account-migration.env' > "$MIGRATION/private-paths.conf"
for unit in "${UNITS[@]}"; do
  install -d -o root -g root -m 755 "/etc/systemd/system/$unit.d"
  install -o root -g root -m 644 "$MIGRATION/private-paths.conf" \
    "/etc/systemd/system/$unit.d/70-fastvideos-private-paths.conf"
done
```

The later EnvironmentFile supplies only these paths; it must appear after existing
EnvironmentFiles in the merged unit. Existing PATH/media selection stays intact.
Check for any still-later override before restarting. yt-dlp can save its cookie
jar, so a root-owned read-only640 working cookie file is insufficient for some
flows. The working copy and parent are private and writable by the service;
the original remains root-owned0600 for rollback, never publicly readable.
Do not log cookie values. Single shared service identity does not itself provide
per-user job isolation or prevent concurrent cookie-jar writes; preserve existing
behavior and review concurrency separately if the downloader rewrites the jar.

Before this window, identify required caches and prepare only reviewed model
weights in the new cache layout. Do not copy all of `/root`, `.cache` or Hugging
Face login/token state. Preserve cache symlink relationships within the new tree;
verify required models load as `vidapp` without network downloads during the
window. If models cannot be staged, keep this migration blocked or explicitly
accept affected-feature unavailability; do not silently break transcription.
Inspect hard-coded cache paths in live tools privately because environment
variables cannot override every library. Download/cache work belongs outside the
short stopped-service phase; adapt the directory creation above to a reviewed
pre-staged, protected tree rather than overwriting an existing one.

For rollback, extend section9D: with services stopped, remove only the three
new `70-fastvideos-private-paths.conf` drop-ins that were recorded as absent,
and the new `/etc/vidapp-account-migration.env`; then daemon-reload and restart
the previous identities/environment. Keep new private data/cache directories
and the updated working cookie copy for diagnosis. Keep the original cookie
root:root0600: old root services can still read/write it. If cookie state changed
in canary processing, privately review whether to carry that state back; never
print it or blindly overwrite the original. Existing backups remain untouched.

Do not apply a worker budget merely because the host reports4CPUs/~7.76GiB.
Confirm ancestor CPU/RAM limits and observed worker peak use first. The existing
150% aggregate CPU /3GiB MemoryHigh /4GiB MemoryMax template is only a candidate
pilot for that host, not validated production sizing. Account migration and
resource limits may be separate approved steps to make regressions easier to
identify. No completed Nginx or media-path checks need repetition for this review.

### Authorized window: final queue and publisher readiness snapshot

Preparation is administrator-confirmed: UID999/GID987, private home/cache0700,
ACL tools and baseline application-path access. The user has authorized account
migration maintenance; no additional permission is needed for the agreed scope.
New application code deployment remains excluded.

Before stopping web admission, run the reviewed pinned
`scripts/account_migration_ready.py` using `/opt/vidapp/venv/bin/python3 -B` as
root. This creates a NEW private rollback-evidence directory, saves original
unit definitions there, and prints only a summary. It does not alter running
configuration or services. Do not share the saved unit definitions. The tool
refuses a different queue/Redis configuration, mismatched worker PIDs, or
unexpected baseline service identities; investigate its STOP result before
continuing. No application import or job deserialization is performed.

Review detected cron publishers and timer units before choosing the pause/drain
sequence. A live zero queue count is only a snapshot while admission is open.
After closing admission and pausing reviewed publishers, drain again before any
ownership change. A nonzero scheduled/deferred registry needs a quarantine plan;
do not delete its entries. Capture final ACL rollback metadata only after writers
are stopped, including files created since the initial inventory.

This tool is a readiness/evidence step, not a one-command migration. Existing
section9 preserves the migration and rollback steps, but its private-home/cache
creation guards must account for the already-created, verified empty directories:
validate ownership/mode and use them without recreating or recursively chowning
existing paths. Cookie copy/environment drop-ins are still pending. Worker resource
limits should be applied and validated separately from the identity change so a
failure has a clear rollback scope.

### Pause the identified media cleanup schedule

The administrator's readiness summary identified Redis DB0 queue
`video-downloader`, both expected workers and zero queued/started/scheduled/
deferred/current jobs at snapshot time. Root crontab has one matching active
entry invoking `/opt/vidapp/cleanup_media_tools.py`. This snapshot is not a drain
proof while web admission remains open.

Use the pinned `scripts/pause_media_cleanup.py pause` as root under the already
approved migration window. It comments only that one reviewed entry, preserving
all other crontab content. It saves private original/paused copies in a fresh
`/root/fastvideos-cleanup-pause.*` directory, checks for concurrent edits before
installation, verifies the installed result and reports any currently running
cleanup Python PIDs. It does not stop cron, kill processes, restart services or
change file ownership. A compound job, duplicate entry or existing pause marker
causes refusal instead of guessing. Root cron must not be edited concurrently;
crontab has no atomic compare-and-swap API, so keep one operator for this window.

Save the printed `restore_command`. Run it when migration is validated, or if the
window is postponed. Restore refuses to overwrite newer cron edits; reconcile
those privately. Do not send `crontab.before` or `crontab.paused` to chat. A failure
with a state directory may mean cron is already paused; inspect before retrying.
Wait for any listed cleanup process to finish naturally. Recheck for writers
immediately before ownership changes after web admission is stopped; a process
snapshot cannot exclude a cron invocation already in flight.

Nine focused tests passed for scoped pause, duplicate/compound refusal, private
snapshots, concurrent-edit refusal and guarded/idempotent restoration. A test
initially caught standard `2>&1` redirection being mistaken for a background-job
operator; that parsing bug was fixed before publication. These tests used fixture
crontabs and mocked installation. No live crontab has been changed by the assistant.

### Guarded account-switch executable for this reviewed VPS

The administrator has paused the scoped cleanup schedule and reported no running
cleanup PIDs. `scripts/migrate_service_account.py` now implements the authorized
account-only operation for this exact fleet and UID999/GID987. It is deliberately
not a general deployment tool. The public-source bundle contains five reviewed
Python files and their SHA256SUMS; no production data, credentials or binaries.

After verifying the pinned bundle digest, extract it into a NEW0700 root directory,
verify its internal checksums, and run its `migrate_service_account.py --apply`
using `/opt/vidapp/venv/bin/python3 -B`. Launch it through a transient systemd
service with private file logging so the operation is managed separately from the
Termius terminal. Keep the terminal open until the result is available. Do not
rerun an interrupted/failed attempt blindly; inspect its saved transaction first.

The tool checks the expected account, private directories, unchanged data layout,
root baseline identities, control-group service stopping, queue configuration and
paused cleanup state before changing live services. It generates a tiny synthetic
video as `vidapp` and checks this exact authenticated API probe against the
unchanged baseline before the interruption. A baseline probe failure does not
stop services or change ownership; it prevents a false canary failure from
causing unnecessary downtime during the switch. It saves current unit definitions in a
fresh private `/root/fastvideos-account-switch.*` directory and prints that path
and an explicit guarded rollback command. Do not share the saved definitions.

The operation stops the web service to close admission; public requests can return
502/503 during drain/restart. It waits for two successive idle queue checks, with
a120-second drain budget. A busy/future-job refusal before ownership changes
restarts and health-checks the unchanged baseline rather than killing workers.
After idle, it stops workers, rechecks the cleanup pause, rejects data symlinks or
extra mounts, saves original recursive ACL/owner metadata, then changes only the
reviewed data tree ownership. It creates a private writable cookie copy, restricts
the retained root copy to0600 and adds the account/private-path settings through
new protected environment/drop-in files. Existing files at these new targets
cause refusal, not overwriting. Code, venv, packages, Nginx, Redis and worker
resource limits are not changed.

On restart the web becomes reachable before the processing canary finishes—there
is no verified Nginx maintenance gate. The tool waits for health, checks all real/
effective UIDs/GIDs and runtime path settings, and runs the existing private Media
Tools upload/process/download canary. Validation failure closes web admission and
attempts a drained rollback. Original configuration files are not overwritten;
only newly installed, still-matching drop-ins are removed and original data ACLs
restored. Newly created canary files/private cookie/cache data are preserved.
Newer unrelated configuration edits cause refusal. Existing backup archives are
never replaced. Root rollback uses the retained root cookie with0600 permissions.

Successful account validation restores the cleanup schedule using the guarded
cron helper. If someone edited cron concurrently, services remain on the validated
new account and the result explicitly says cleanup restoration is pending. If
rollback cannot validate the baseline, the tool attempts to keep the web stopped
and reports MANUAL_RECOVERY_REQUIRED; use its private transaction/ACL evidence.
The printed `--rollback` command can also perform guarded recovery after the
operation; it pauses the cleanup schedule again if needed. Do not use it to undo
later unrelated service changes without reviewing those changes first.

Twelve focused migration tests passed using isolated files and mocked systemd/RQ/
HTTP boundaries: successful configuration/private-copy handling, drain-abort
without chown, canary failure rollback, failed-rollback web closure, cron-conflict
handling, path/config refusal and bounded startup-health retries. These are not
production integration results. Actual account migration, per-worker behavior and
VPS canary results are pending administrator execution. The canary checks one
compression flow; it does not certify every downloader/transcription feature.
Worker resource limits remain a subsequent independently validated change.


## Current legacy hook configuration preparation

For the existing `/opt/vidapp` production installation, use the single-script
[legacy hook preparation procedure](LEGACY-HOOK-PREPARATION.md). It supersedes
example Studio units/DB1 queues in the generic hook configuration for this
preparation stage. Full immutable-release preflight remains blocked; no gate
activation, restarts or deployment are part of this procedure.


## Next phases after successful legacy hook preparation

Use [MAINTENANCE-PHASES.md](MAINTENANCE-PHASES.md) for authentication, publisher
inventory, the inactive Nginx gate candidate, conditional drain observation and
worker CPU pilot preparation. Only the preparation script is authorized now.
It generates exact future commands; installation/activation/enforcement require
their own approval. Existing completed checks need not be repeated.


## Preparing immutable release permissions for the updated preflight

Use a separate staged replica. Both previous and candidate trees must already
exist as real absolute directories. The new preflight recursively rejects
unprivileged ownership/writes, explicit POSIX ACLs, unsafe links and special
files. Keep mutable media, SQLite state, caches, cookies and logs outside releases;
do not add writable release exceptions to make preflight pass. A standard venv
interpreter symlink to a protected system regular file is allowed; external
directory symlinks are refused. Ship a complete self-contained dependency tree.

Review every refusal on the replica; do not recursively chown production or strip
production ACLs as a shortcut. Keep the complete previous release and its venv
for rollback. All inspection is read-only, so a refused inspection needs no
rollback. After a separately approved control-helper upgrade, the existing
`contract` and `preflight OLD NEW UNITS_JSON` sequence above runs this check.
The production flat `/opt/vidapp` layout is still not a prepared immutable layout.

Root ownership is not proof that files cannot change: freeze privileged writers,
review bind mounts and separately inventory the control venv/system dependencies.
The tool does not claim to establish atomic filesystem immutability.
