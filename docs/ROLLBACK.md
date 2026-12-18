# Rollback procedure

Repository hook protocol update: upgrade the coordinator and hook implementation
together after staging validation. Old hooks reject the new `contract` handshake
before admission closes. `leave` now requires a successful smoke receipt no older
than 120 seconds, matching the maintenance marker, protected configuration and
current service MainPIDs, plus runtime executable verification. A failed or stale
check keeps admission closed; rerun the complete smoke check after recovery. Never
delete the marker manually to bypass a failure. These changes are not installed
on the VPS. Retain the old control environment for an explicitly reviewed control
rollback, as well as previous application releases.

Build candidate dependencies in a new virtual environment using the reviewed
`requirements-runtime-tested.txt`; do not upgrade the running environment in place.
The legacy flat `/opt/vidapp` layout still needs a staged, reversible transition
to immutable releases before the cutover coordinator can be used.


Operator entry point: [consolidated administrator runbook](ADMINISTRATOR-RUNBOOK.md).

For secure off-host recovery of the fresh production backup, use
[OFF-HOST-RESTORE.md](OFF-HOST-RESTORE.md) and the
[2026-12-12 checkpoint](RELEASE-CHECKPOINT-2026-12-12.md). Neither document
authorizes production restoration or cutover.

For the existing `/opt/vidapp` installation, see [VPS-BACKUP.md](VPS-BACKUP.md)
for the additive backup helper, its scope, validation and incomplete-result rules.

Never overwrite deployed files one by one. Keep the complete previous release,
its Python virtual environment, web/worker/nginx unit configuration, and protected
environment file backup. Back up the downloader and studio SQLite databases using
SQLite's backup API, not an unsynchronized copy of WAL files. Snapshot Redis using
your existing approved backup procedure; do not flush production databases.

Before switching releases, stop accepting new studio jobs (`STUDIO_ENABLED=0` and
reload web workers), let active jobs finish, then stop studio workers. Do the same
for downloader jobs when changing downloader code. Stopping a busy worker may wait
up to its timeout; do not kill it and immediately delete its working files.

If the new release fails:

1. Disable the studio and drain/stop its worker instances and cleanup timer.
2. Atomically restore `/opt/fastvideos/current` to the recorded previous release
   symlink. The previous release must contain the actual production `/tools/*`
   source, not this older public GitHub snapshot.
3. Restore the previous environment and reviewed service/nginx configuration,
   keeping secrets protected. Run `nginx -t` before reloading nginx.
4. Restart the previous web and downloader services. Verify `/healthz`, the old UI,
   a licensed download, and the upload/status/file media-tool contract.
5. Keep the new studio data directory and Redis queue quarantined for diagnosis.
   Do not run old code against new queued task definitions. Resume only after
   checking job versions/state. Studio schema is separate and does not migrate the
   downloader's library. Restore data backups only if an actual data problem
   warrants it; restoring Redis/SQLite blindly could lose newer successful jobs.

Fast disable: STUDIO_ENABLED=0 hides/unregisters the studio; stop its workers/timer
separately. Existing downloader routes remain active. Never roll back by running
the former deploy.sh raw-file downloader.

## Privacy constraint for this review release

The legacy library now has an additive `owner` column and Redis jobs carry ownership. Old releases ignore ownership and may show private jobs in their shared listing. Before reverting, require shared SITE_USER/SITE_PASSWORD authentication or maintenance isolation, drain workers and quarantine new private jobs/library state. Do not restore the old public interface over those jobs. Restore a consistent pre-migration snapshot only when its data-loss implications are accepted. The studio data/schema remains separate.

Media Tools shares the legacy RQ queue. Drain that queue before switching back
to the old web and worker code. Keep `MEDIA_TOOLS_DIR` and protect queued
uploads and bearer task URLs during rollback. After the switch, verify both
repeat downloads and the Media Tools upload/status/file flow under the
intended authentication policy.
