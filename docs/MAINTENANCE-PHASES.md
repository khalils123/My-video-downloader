# Legacy maintenance preparation and separately authorized phases

Production has completed legacy hook preparation. Do not rerun account migration,
media binary approval, legacy hook configuration, Nginx duplicate cleanup, or
backup integrity checks. This packet adds preparation for new maintenance steps.
All commands use the existing operator interpreter:
`/opt/fastvideos/control/.venv/bin/python`.

## Phase 1: preparation only — authorized now

Download the pinned `deploy/maintenance-phase-kit.tar.gz`, verify its published
SHA-256, extract into a new root-private directory, then verify the internal
`SHA256SUMS`. Execute `prepare_maintenance_phases.py` in that directory.
The assistant supplies the exact pinned one-line command with the commit.

The script writes only a new `/root/fastvideos-maintenance-plan-*` directory.
It does not modify the installed hook configuration, Nginx files, services,
queues, account, worker limits, gate or existing backups. There is no activation
mode. A preparation failure leaves private evidence marked failed; no production
rollback is necessary because there were no live changes.

New checks/artifacts:

* Authentication: first classify the running web master/children policy. If both
  guards are disabled, record `NOT_ENFORCED_REQUIRES_POLICY_REVIEW` and skip
  repeated HTTP probes; continue independent inventory/staging only. If a guard
  is enabled, use six GET requests against random missing Media Tools task IDs;
  loopback and public HTTPS must each return 401 anonymously, 401 with incorrect
  credentials, and 404 with configured credentials. No upload or processing job.
* Publisher inventory: matching cron line numbers, systemd service definitions,
  process PIDs and a private timer listing. Full definitions stay root-private.
  Unreadable/masked definitions are listed. This is candidate discovery, not a
  claim of completeness: indirect shell scripts, containers, application-internal
  schedulers and remote Redis clients require administrator review.
* Resources: existing worker slice, populated child cgroups, worker/web properties,
  ancestor CPU/memory/PID constraints, current/peak memory and available RAM.
* Nginx: the canonical `/etc/nginx/sites-enabled/vidapp` resolved target and its
  original checksum, an exact private backup and candidate. Only one HTTPS
  server block containing exclusively the two FastVideos hostnames is accepted.
  Other/shared/ambiguous or server-include configurations require private review.
  Existing routes remain intact. Candidate inserts `open_file_cache off` and
  `if (-f /var/lib/fastvideos-release/maintenance) { return 503; }` inside that
  HTTPS server. The candidate is **not installed**. This parser validation is
  structural; it is not a successful full Nginx configuration test.

Success prints `PREPARATION_COMPLETE_REVIEW_REQUIRED` plus sanitized metadata.
With authentication disabled, completion instead prints
`PREPARATION_COMPLETE_AUTH_REVIEW_REQUIRED`; existing apply helpers reject this
status. It is not an authentication pass and does not approve public access.
A separate policy decision is needed before advancing to live changes.
It generates `future-commands.txt` with **actual absolute kit/state paths**,
so the administrator need not guess paths or choose the latest backup. These
commands are for separate future approvals, not instructions to run now.

## Phase 2: install inactive gate — separate authorization required

Use the exact `install_prepared_gate.py --apply ...` command generated above only
after the candidate has been reviewed. This phase requires permission for an
Nginx graceful reload; no worker/web restart is needed. It:

1. Locks the shared hook lock, requires the gate absent, checks private state,
   confirms the canonical target and original checksum have not changed, and
   independently reconstructs the candidate to prevent arbitrary replacement.
2. Saves the existing private backup, atomically replaces only the resolved site
   file (preserving ownership/mode), then runs full `nginx -t`.
3. Reloads only after successful validation, with gate still absent, then checks
   authenticated public health and Media Tools page availability.
4. On validation failure before reload, restores the original without reloading.
   On reload or post-reload validation failure, restores, validates and reloads
   the original, then rechecks health. Concurrent edits block automatic overwrite;
   failed rollback stops with a nonzero result for administrator intervention.

The generated `--rollback` command restores the original only while the gate is
off and the installed candidate still matches. It retains backups. If original
configuration validation fails, it attempts to reinstate the working candidate.
This does not prove future maintenance admission closure; that test belongs to
an independently authorized activation window.

## Phase 3: publisher pause and safe drain — NOT authorized now

Do not activate the gate based solely on zero counters from an earlier snapshot.
Before activation, review inventory and identify every publisher, including
active HTTP requests already admitted, cron/timers, long-running processes,
container tasks and remote Redis clients. Do not stop all cron or Redis.
The known cleanup cron job is a filesystem mutator; it is not automatically an
RQ publisher. Its exact existing pause/restore helper can be reused after review,
without repeating the previous account migration.

The precise publisher-pause transaction cannot safely be finalized until the
new inventory is reviewed. No automatic activation script is included to bypass
that requirement. Also inspect Redis listener/firewall access and application
listener binding to establish whether clients can bypass public Nginx.

After separately authorized activation and confirmed publisher pause, the
provided `observe_legacy_drain.py --observe-authorized-drain` performs read-only
observation. It requires an existing gate and public 503 response on every poll,
both running workers' matching hostname/PID registrations, and three consecutive
zero observations, two seconds apart, of queued, started, scheduled, deferred,
and worker-current-job counts. The maximum wait is 1200 seconds. Registries are
read with cleanup disabled; jobs are not deserialized, killed or deleted.

`THREE_IDLE_OBSERVATIONS` is conditional evidence, not a durable drain guarantee.
Outstanding admitted HTTP handlers or unpaused publishers can enqueue later.
Prove those are quiescent before any operation requiring exclusive access.
A timeout/network/worker failure leaves gate and queues untouched. **Do not
blindly reopen admission as an automatic failure rollback**: first establish
application consistency, then restore only the reviewed paused publishers and
reopen the gate through an authorized recovery procedure.

## Phase 4: runtime worker CPU pilot — separate authorization required

Exact proposal for the existing two-worker shared slice:

| Setting | Proposal |
| --- | --- |
| Shared `CPUQuota` | `300%` (three CPU cores of average capacity) |
| Per-worker quota | Unchanged; no removal/serialization of a worker |
| MemoryHigh/MemoryMax | Unchanged pending representative processing peaks |
| TasksMax | Unchanged pending peak thread/process counts |
| Model, FFmpeg thread settings, account | Unchanged |
| Persistence | Runtime-only; no on-disk unit edits or restarts |

This is a ceiling, not a dedicated CPU reservation or a measured speedup. Nominal
capacity remains for web/Redis/OS on a four-vCPU VPS, but VPS host contention and
short scheduling bursts remain possible. Memory safety is not solved by a CPU
cap; a hard memory limit without workload evidence could kill valid exports.

The generated `apply_worker_cpu_pilot.py --apply ...` command acquires the hook
lock, checks effective ancestor CPU quotas/cpusets, rejects fewer than four
available CPUs, rejects other workloads in the slice and any stricter existing
quota that would be relaxed. Both workers and the web service must remain active
as `vidapp`. It compares the current shared quota with the reviewed snapshot,
records a private rollback value, applies `systemctl set-property --runtime` to
the existing shared slice, verifies `cpu.max`, and rechecks public health/tools.
Failure restores and verifies the previous effective quota automatically.

Generated `--rollback` restores the saved quota only if the current quota is
still the pilot's 300%; newer administrator edits are protected. The systemd
runtime override remains with the original effective value; no arbitrary
runtime drop-ins are deleted. Reboot clears runtime-only overrides. The first
attempt's evidence is exclusive; a later pilot requires fresh reviewed state.

## Executed tests and remaining validation

26 focused tests passed in Cloud for gate parsing, unchanged routes, authentication
contract, rejection of ambiguous configurations, ancestor limits, worker/slice
membership, non-mutating queue observation, and injected failure rollback of
Nginx configuration and CPU quota. Nginx reload/systemd/production Redis behavior
is mocked in those tests. No Nginx executable is installed in this Cloud image;
no full candidate Nginx test or live cgroup enforcement has run here or on the
VPS. The administrator must review the new preparation result before applying
any phase. Existing backup/off-host restore and binary security-provenance gates
retain their prior status. No model/reasoning change, deployment, merge, gate
activation, restart or resource enforcement was performed by the assistant.


## Administrator evidence: authentication guard is disabled

The administrator observed 404 for anonymous, incorrect and configured
credentials on both loopback and HTTPS missing-task probes. Static inspection
found the route and `_authorize`/`check_auth` functions. Running master/child
flags then showed media_auth_enabled=false, media_password_present=true,
site_user_present=false and site_password_present=false in both processes.
A configured password does not activate the conditional guard. The old script's
assumption of enforced authentication was incorrect for this legacy deployment.

The corrected preparation preserves the live public-access policy, does not
repeat the six completed HTTP probes when all web processes still have guards
disabled, and continues independent inventory/staging with an explicit blocker.
It refuses partial site authentication or differing process policies. No
configuration edit, service reload/restart or security-policy change is made.
Prior failed preparations contain only private evidence; retain them. No gate,
resource or configuration rollback is needed for those failures.


## Public visitor policy selected by the owner

The owner explicitly chose `Public`: Media Tools must remain accessible without
visitor login. This is an access-policy decision, not a failed authentication
check to bypass, and not evidence that authentication is enforced. It does not
authorize maintenance activation, reload/restart, CPU enforcement or deployment.
Private administrator configuration, dashboards and credentials remain separate.

Use the new kit's `record_public_access.py --state
/root/fastvideos-maintenance-plan-idq2yzld --visitor-policy public` with the
existing control venv. This reads the already completed preparation report,
checks its expected unresolved-auth status and saved Nginx hashes, then copies
private evidence into a fresh root-private preparation directory. It records
`PUBLIC_ACCESS_EXPLICITLY_SELECTED`, `authentication_verified=false`, and removes
only the authentication-policy decision blocker. The source report is unchanged.
It generates future commands using the new state and kit paths. No inventory,
HTTP probe, Redis query, configuration update or service action is performed.

Expected result: `PUBLIC_ACCESS_POLICY_RECORDED`, including the new directory,
`live_changes=false`, `live_action_authorized=false`, and all remaining blockers.
This record does not attest to rate limiting, upload quotas, SSRF protections or
other abuse controls for public processing; those retain their separate review
requirements. No new login prompt should be introduced to resolve this issue.
If policy recording fails, preserve both directories; no live rollback is needed.
Do not rerun old preparation packets or manually edit a report status.

Validation after this change:30 focused Cloud tests passed, including preserving
the original report, retaining all non-policy blockers, refusing failed evidence
and generating future commands with the new paths. Production policy recording
has not yet been executed by the assistant.
