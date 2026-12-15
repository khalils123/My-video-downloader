# Legacy maintenance-hook preparation

This procedure prepares operator configuration for the running `/opt/vidapp`
installation. It does not make the legacy installation eligible for immutable
release cutover. Do not invoke `hooks enter`, change service units, or deploy.

Run the single reviewed `scripts/prepare_legacy_hooks.py` using the already
installed `/opt/fastvideos/control/.venv/bin/python`, as root. No downloads or
package installation are performed by the script. Keep its exact pinned copy
for rollback. This is an administrator-executed procedure, not a completed VPS
validation by the assistant.

## Prerequisites

* Existing root-owned mode-0600 `/etc/fastvideos/release-hooks.json`.
* Root-protected `/opt/fastvideos/control/hooks`, all three existing Python
  helpers and their virtual environment. Redis and RQ dependencies installed.
* Previously approved **actual** SHA-256 values for `/usr/bin/ffmpeg` and
  `/usr/bin/ffprobe` in `media_sha256`. Placeholder/mismatched values refuse
  preparation; do not replace them with freshly observed hashes just to pass.
  Binary path verification alone does not establish security provenance.
* Three running `vidapp` services, legacy queue source declarations matching the
  reviewed contract, matching process environments and live worker registrations.
* At least the configured free reserve (minimum four GiB) on each required
  filesystem. Existing backup directory `/root/fastvideos-backups` retained.
* Existing HTTP authentication in the web process environment, or valid private
  `canary_auth` already configured. Credentials are never printed.

## Exact resulting configuration

| Setting | Value |
| --- | --- |
| `units` | `vidapp.service`, `vidapp-worker@1.service`, `vidapp-worker@2.service` |
| `queues` | Only `video-downloader`, Redis DB0, port6379, verified local host |
| `baseline_inactive_units` | Removed; no inactive-service exception |
| `media_bin_dir` | `/usr/bin` |
| `media_sha256` | Existing approved values, required to match |
| `current` | `/opt/fastvideos/current` (future immutable layout; **not created**) |
| `verify_release` | Control venv Python + unchanged `vidapp_release_preflight.py` |
| `smoke` | Control venv Python + unchanged `vidapp_private_canary.py` |
| `canary_origin` | `http://127.0.0.1:8000` |
| `canary_fixture` | Unique private `control/legacy-hooks-*/canary.mp4` |
| `disk_paths` | `/opt/fastvideos`, `/var/lib/vidcapture`, `/root/fastvideos-backups` |
| `gate` | Existing configured absolute protected path; default `/var/lib/fastvideos-release/maintenance` |
| `nginx_test` | `/usr/sbin/nginx -t` (configured, **not executed**) |
| `drain_seconds` | 1200 (configured, no drain performed) |

Future Studio directories are excluded; disk checks use the existing release
parent. No dummy release directories or symlinks are created. If the canonical
maintenance parent does not exist, only that root-owned directory is created;
the gate file is never created. Nginx wiring remains a separate prerequisite.
Do not change these settings to point the immutable preflight at `/opt/vidapp`:
that would hide a real layout incompatibility.

## Run and expected result

After downloading the pinned script and verifying its supplied checksum, run:

```sh
/opt/fastvideos/control/.venv/bin/python /root/prepare_legacy_hooks.py
```

Use the actual private downloaded script path if different. Success prints
`LEGACY_CONFIGURATION_PREPARED`, the three services, queue/database, queue-count
snapshot, publisher count and private configuration-backup path. It explicitly
prints deployment preflight **BLOCKED** because the immutable layout is not
prepared. This is expected, not permission to bypass that preflight.

The script inspects application syntax without importing it; reads web master,
Gunicorn child and worker process queue environments; and checks Redis worker
hashes against current systemd PIDs/hostname. It does not deserialize jobs,
clean registries, or execute a job. DB1 must have no registered queues.
These checks validate the known source/environment contract, not arbitrary
in-memory monkey-patching or publishers outside the inspected services.

The two-second H.264/AAC fixture is generated as `vidapp`, limited to one encoder
thread, then inspected with ffprobe. It is not uploaded to the app. Thus HTTP
canary authentication, actual processing and gate wiring remain untested in
this procedure. Previously completed health/Nginx checks are not repeated.

All pre-installation checks must pass before JSON replacement. Failure prints
only a stage and exception class; preserve private state and investigate that
stage rather than removing checks. The existing JSON is unchanged on failure
before installation. A failed preparation may leave a private fixture/backup
folder or the empty canonical gate parent; these do not activate maintenance.

## Rollback

Use the `private_backup` output to identify the `legacy-hooks-*` **directory**.
Run the same retained script:

```sh
/opt/fastvideos/control/.venv/bin/python /root/prepare_legacy_hooks.py --rollback /opt/fastvideos/control/legacy-hooks-REPLACE_WITH_PRINTED_SUFFIX
```

Rollback restores the exact previous JSON atomically, mode0600, only if the
current JSON still equals the script's prepared version. If another operator
edited it, rollback refuses to overwrite those edits. It retains every backup
and fixture. No service restart, gate activation or code change occurs.
Coordinate with other administrators: do not concurrently edit this JSON.

## Executed validation

In the Cloud workspace, 34 focused tests passed: twenty-three preparation/media
resolution tests, five queue-readiness tests, and six hook/preflight tests.
The new tests cover source mismatches, endpoint restrictions, missing worker
registrations, private atomic writes, rollback preservation and real FFmpeg
fixture generation/ffprobe inspection. The Cloud fixture test runs as the
workspace user, since it has no production `vidapp` account. Dependency `pip
check` passed for the isolated test environment (Redis8.0.1/RQ2.10.0).

The root script has **not** been executed against production, nor has the full
systemd/proc/Redis preparation transaction been tested end-to-end on a cloned
VPS. Tests do not establish production readiness. No application dependencies,
worker limits, models or reasoning configuration were changed.


## Corrected legacy executable resolution and failure diagnosis

The original preparation's `/usr/bin`-first condition rejected a protected
prefix such as `/usr/local/bin` even when neither tool was present there. The
corrected script checks actual PATH lookup and requires the selected canonical
file to equal the approved `/usr/bin` binary. Root-protected directory prefixes
and Ubuntu usr-merge aliases are accepted; writable/untrusted search paths,
relative/empty entries and shadow executables are rejected. The immutable
release preflight's separate PATH policy has not been changed or bypassed.

Approved hashes are read from the private JSON, not hardcoded in this script.
The root administrator's unchanged-hash report alone cannot prove those JSON
values match. Errors now show fixed diagnostic codes, for example:

* `APPROVED_HASH_MISSING_OR_INVALID_ffmpeg`: approved JSON value is missing or malformed.
* `APPROVED_HASH_MISMATCH_ffmpeg`: installed binary differs from the configured digest.
* `PATH_RESOLVES_UNAPPROVED_BINARY_ffmpeg`: a different executable wins PATH lookup.
* `UNTRUSTED_MEDIA_SEARCH_PATH`: a search path is not root-controlled or is writable.
* `VENV_SHADOWS_APPROVED_BINARY_ffprobe`: a separate virtualenv tool is present.

Do not replace approved hashes automatically. A hash mismatch needs private
comparison with the previously approved evidence. No actual production digests
were supplied to the assistant, and no VPS success is claimed.

A failure at the old media-check stage occurred before any gate-parent mkdir,
fixture/state creation or JSON replacement. No rollback of those operations is
needed for that failed invocation. The downloaded script remains. The corrected
script reports existing private-state count and whether JSON, state count or the
canonical gate changed during this run, without exposing configuration values.
The canonical-gate snapshot does not prove anything about a custom configured
gate; the preparation itself separately refuses an existing configured gate.
