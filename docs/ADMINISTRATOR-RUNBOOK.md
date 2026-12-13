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
/opt/fastvideos/control/hooks preflight "$PREVIOUS" "/opt/fastvideos/releases/$RELEASE_SHA"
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


## Review continuation — 2026-12-13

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
