# Secure off-host restoration procedure

Operator entry point: [consolidated administrator runbook](ADMINISTRATOR-RUNBOOK.md).

## Boundary

This is an operator runbook, not an executed restore or authorization to change
production. It applies to the fresh 2.9 GB backup reported in
[RELEASE-CHECKPOINT-2026-12-12.md](RELEASE-CHECKPOINT-2026-12-12.md).
Do not assume its filenames, format, capture time, paths or version set match an
older backup. Substitute only values from the private verified inventory.

All restoration work belongs on a separate administrative recovery host with
no production mounts, Docker socket, shared Redis, database connections or
production routing. Keep the original backup immutable. Use separate working
copies for extraction, database loading and application tests.

## 1. Establish provenance and coverage

Have the root administrator privately record:

- Backup ID, UTC capture start/end, exact sizes, artifact names and SHA-256
  manifest; establish the trusted expected digests through an authenticated
  channel separate from the transferred payload.
- Production revision or deployed-source checksums, OS/Python/runtime versions,
  active FFmpeg/ffprobe paths and hashes, and Redis version/modules.
- Resolved source, media, database, configuration, certificate, service and
  external/symlink targets included or excluded from the backup.
- SQLite snapshot method and integrity evidence, Redis instance/logical-DB
  scope, queue state and the writers active or quiescent during capture.
- Intended recovery point, acceptable loss window, owner of recovery keys and
  the required recovery time.

A checksum manifest stored beside an archive detects corruption only relative
to that manifest. It does not independently prove authenticity. An archive
integrity pass does not prove database consistency or restoration success.
If writers were active, record the per-artifact snapshot intervals; do not
claim a cross-service atomic recovery point.

## 2. Prepare protected off-host storage and transfer

1. Select an operator-controlled encrypted destination with private access,
   encryption at rest, retention/versioning and a documented recovery-key path.
   Keep recovery keys independently available if the VPS is lost. Prefer an
   additional immutable copy under the operator's retention policy.
2. Provision the recovery host with maintained, provenance-verified tooling
   before introducing production data. Use a dedicated account and private
   directories (0700; artifact files 0600). Reserve space for the encrypted
   payload, decrypted working copy, expanded files, database copies and test
   outputs. Compressed size is not a sufficient capacity estimate.
3. Use authenticated SFTP/SSH with host-key verification or an approved private
   encrypted storage transport. Verify any new SSH host fingerprint using a
   trusted console or existing verified record; do not disable host checking.
   Do not create a public HTTP download endpoint or expose the archive under
   nginx. Do not place passwords or storage credentials in command lines.
4. If destination encryption is not independently assured, use approved
   authenticated file encryption with a verified recipient before transfer.
   Perform source-side encryption/permission changes only under the operator's
   authorization; this runbook does not apply them. Keep the original files.
5. Retain both the trusted plaintext checksums and, when encrypted, ciphertext
   checksums. Verify the received encrypted payload, decrypt into a private
   working copy, and recheck plaintext digests against the trusted record.
   Never email, publicly upload, or commit a decryption key or backup.

## 3. Verify before extraction

Operate on the recovery host only. Check that manifest paths are relative,
contain no parent traversal and resolve inside the incoming backup tree,
including symlink resolution, before running a manifest-based checksum tool.

For an inventory that actually uses these filenames, example verification
commands inside that private directory are:

```bash
sha256sum --check --strict SHA256SUMS
gzip --test files.tar.gz
redis-check-rdb redis-0.rdb
```

Use the version-compatible Redis checker and repeat for every RDB. These are
examples; do not treat unknown/missing artifacts as successfully verified.
A mismatch, missing file or checker failure stops the rehearsal. Preserve
evidence and obtain a fresh verified transfer without overwriting the original.

List and validate archive members before extraction. Reject traversal, absolute
member paths, device files, unexpected special files, and unsafe hardlink or
symlink targets. Known absolute production symlinks (including venv/certificate
links) require an explicit map into the isolated restored tree; do not recreate
links into the recovery host's real /etc, /opt or other live locations.

Extract as an unprivileged account into a new empty private directory using a
maintained extractor with safe extraction filtering. Do not disable the safety
filter to force unsafe members through. Preserve the original metadata in the
manifest, but map owners and links deliberately for the isolated host. Never
extract directly over / or enable archived systemd/nginx configuration.

The earlier helper used an archive prefix of `filesystem/`; confirm the new
archive layout rather than assuming it. Logs, runtime environments, cookies and
TLS private keys remain confidential even on the recovery host.

## 4. Restore and validate databases in isolation

### SQLite

Identify every database from the inventory and match it to the intended
application component. Use the logical snapshot produced by the SQLite backup
API where applicable; do not combine it with unrelated production WAL/SHM files.
Preserve untouched snapshot copies and validate disposable copies with:

```bash
sqlite3 -readonly /absolute/recovery/path/database.sqlite3 'PRAGMA integrity_check;'
```

Require `ok` for each database. Verify schema/version compatibility, expected
row counts or approved samples, ownership fields, retention data and references
to actual restored files. Compare against recorded capture-time evidence, not
unexplained later production counts. Keep row contents and filenames private.

### Redis

1. Load a copy of each verified RDB using the matching supported Redis version
   on the recovery host. Review required modules; do not load unverified native
   modules or automatically fetch code from the backup.
2. Start a dedicated instance with TCP disabled (`port 0`) and a private Unix
   socket (0700), or an explicitly isolated loopback port in the recovery host.
   Use private dir/log/PID paths and persistence settings reviewed for this
   rehearsal. Do not invoke an existing system Redis service.
3. Confirm the actual process, socket and loaded instance before any command.
   Check database/key counts, representative non-sensitive markers, job states
   and expirations against capture-time expectations. Time has elapsed: expired
   keys can legitimately disappear. Record age-adjusted TTL behavior rather
   than demanding identical TTL values.
4. Keep all RQ workers, schedulers, cleanup jobs and outbound integrations off.
   Backed-up jobs must not be automatically retried, deserialized for execution
   or replayed. The RDB may contain other applications' logical databases.
5. Inspect application metadata without printing bearer task URLs, tokens,
   sessions, cookies or user data. Quarantine the restored queues and preserve
   the original RDB.

Do not flush production, import into shared Redis, or choose another logical
database on the production instance as an isolation mechanism.

## 5. Reconstruct and test the application

- Treat archived configurations as evidence, not executable setup. Review
  scripts, unit definitions, startup hooks and application startup side effects
  before execution. Recreate the venv if its interpreter/entry-point paths do
  not match the recovery layout; use pinned dependencies and reviewed binaries.
- Repoint every media/temp/database/model-cache/output path into the recovery
  tree. Use new test secrets, private test TLS and a private origin. Keep
  production credentials and endpoints disabled and never import the restored
  production environment wholesale.
- Start with outbound traffic blocked while inspecting actual restored data.
  Do not serve production certificates or connect the restored app to production
  callbacks, proxy pools, PO-token providers, email, analytics or public DNS.
  Any necessary provider tests require separate designated staging credentials.
- Verify private health, restored file references, authorized reads and ownership
  using operator-approved samples. Exercise unauthorized access, traversal,
  expiry and cleanup only in disposable copies.
- Run mutating compression, manual/automatic clipping, captions, preview,
  720p/1080p exports and ZIP tests with permitted synthetic/licensed media,
  **fresh disposable queues** and test-only accounts. Do not replay restored jobs.
- Run the backend, Redis/RQ, FFmpeg and relevant client/browser regression suites
  with explicit isolated endpoints. Never enable the destructive test flag until
  the disposable Redis process/port is independently confirmed.
- Rehearse the immutable release switch and an induced failure/rollback on the
  recovery replica. Confirm admission gating, queue quarantine, prior-release
  health and a private processing canary. Do not install these controls on the
  production host during this exercise.

A successful fixture rehearsal is useful prior evidence, but does not replace
this actual-dataset restore. Conversely, loading an actual RDB is not permission
to execute its queued tasks.

## 6. Acceptance, retention and production handoff

Record privately: operator/time, trusted digest record, transfer checks,
extraction exclusions/link mappings, tool versions, database integrity results,
loaded Redis verification, application/test results, canary evidence, resource
usage, recovery duration, recovery-point limitations and all failures. A second
authorized operator should confirm that the recovery keys and procedure are
usable without access to the lost VPS.

Declare the off-host restore gate passed only when the agreed inventory is
accounted for and the required checks actually pass. Otherwise keep the gate
open with specific missing evidence. Keep original and encrypted backup copies
through the retention/rollback period; remove temporary decrypted material only
under the approved retention procedure, never by deleting existing backups.

Review [the checkpoint](RELEASE-CHECKPOINT-2026-12-12.md),
[the deployment rehearsal](DEPLOYMENT-REHEARSAL.md) and
[rollback rules](ROLLBACK.md) before proposing production maintenance.
Production patching, account/permission migration, nginx cleanup, release-layout
conversion, service changes, data restoration and cutover all require explicit
authorization. Any point-in-time restore that discards newer jobs or files
requires an explicit recovery-point/data-loss decision.
