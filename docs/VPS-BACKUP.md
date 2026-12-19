# Back up the existing VPS before configuring staging

`scripts/backup_vps.py` is a standalone Python 3.10+ helper for the confirmed
`/opt/vidapp` installation. Run it **on the VPS**, as root through your existing
SSH session. It does not deploy this repository. It does not install packages,
restart/stop services, change nginx, flush Redis, restore data, or delete old
backups. It does request a fresh Redis background replication snapshot, which uses
CPU/RAM; prefer a period when processing jobs are idle.

The earlier `/root/fastvideos-review/live-source.tar.gz` is a selected source bundle,
not a database/configuration backup. The new helper leaves that file alone.

## Execute

Download the script from the reviewed commit to a new private directory. Do not
pipe a download straight into a privileged interpreter. Inspect it if desired,
then run:

```bash
python3 /root/fastvideos-backup-tool/backup_vps.py
```

Each invocation creates a unique dated directory below
`/root/fastvideos-backups/`. The application and backup trees must not overlap.
The default size ceiling is 20 GiB of selected uncompressed files. Preflight
requires twice that selected file size plus a 2 GiB free-space reserve; archive
writes and Redis snapshots also monitor their disk budgets. A refusal means the
backup is incomplete. Inspect free disk before deliberately adjusting
`--max-gib` / `--reserve-gib`; do not delete live data to make the command pass.

## Included and excluded

- Full `/opt/vidapp` tree, including the existing virtual environment, credentials,
  cookies, templates, static files and locally stored data. Source-root symlinks
  and their resolved release tree are captured; nested external symlinks are
  preserved and reported rather than followed into arbitrary directories.
- Existing `/var/lib/vidcapture`, `/var/lib/fastvideos-studio`, `/etc/nginx`,
  `/etc/redis`, `/etc/letsencrypt` and `/etc/fastvideos` trees.
- Definitions, drop-ins and referenced environment files for the discovered
  `vidapp*` services, plus nginx and redis-server. Private diagnostic files contain
  the running application processes' environment and systemd command definitions.
  Known data-directory variables in those application environments are included.
- SQLite files detected by their format header use the online backup API, then
  `PRAGMA quick_check`. Their raw WAL/SHM/journal files are omitted. SQLite
  snapshots retain the source paths in the tar archive and can include committed
  writes that have not reached the main database file yet.
- Local Redis instances use `redis-cli --rdb` with available application runtime
  credentials, followed by `redis-check-rdb`. Passwords are passed in the child
  environment, not in command-line URLs or terminal output. Each RDB covers **all
  logical databases on that instance**, potentially including other applications.
  Remote Redis, unavailable CLI tools, missing credentials/permissions or
  insufficient memory produce an explicit incomplete result.
- OS package versions, SHA256 checksums, coverage manifest and private diagnostics.

**This is not a full VPS image or a cross-service atomic snapshot.** Each database
has its own snapshot time. Media files can change while jobs run; detected changes
make the result incomplete. Unknown paths hardcoded only in application source,
external PostgreSQL/MySQL databases, Docker volumes, and TLS keys outside the
listed trees are not automatically captured. Check the printed source list
against the live code before treating it as a complete website recovery backup.
Use `--include /absolute/known/data/path` (repeatable) for additional paths.
Do not include `/var/lib/redis` as raw files; use the verified RDB snapshot instead.
Retain an independent off-server backup or VPS snapshot for machine loss.

## Interpret the result

- `STATUS: VERIFIED_FOR_LISTED_PATHS`: listed files, SQLite snapshots and detected
  local Redis snapshots completed without reported gaps. This is a statement
  about the selected scope, not discovery of every production feature.
- `STATUS: INCOMPLETE` / exit code 2: keep the partial directory for diagnosis,
  resolve the reported issue, then run again to create a fresh backup. Do not
  start deployment based on this result. A missing Redis password, for example,
  must not be worked around by turning off Redis authentication.

The archive contains paths under `filesystem/`, so the production files are not
extracted automatically. After a successful run, verify checksums from inside
that particular backup directory with `sha256sum -c SHA256SUMS`. Test restoration
to an isolated directory and a disposable Redis instance before relying on it.
Use [ROLLBACK.md](ROLLBACK.md) for an actual release rollback; never load the RDB
blindly into a shared live Redis instance.

**Keep the entire backup private.** Directories are mode 0700 and generated files
are mode 0600. The files may contain passwords, session data, cookies and TLS
private keys. Do not upload them to GitHub, a public web directory, or this chat.
Share only the terminal summary. The earlier selected source bundle is separate
and still requires a credential review before sharing.

No staging account, Codex login or production service change is made by this
helper. Configure staging only after backup coverage and restore checks have been
reviewed; use separate data, queues and credentials for staging.

## Validation

Run `python3 -m unittest discover -s scripts/tests -v` for isolated backup tests.
They verify preservation of previous backups, directory/file permissions, source
and destination boundaries, symlinks, a real SQLite WAL backup and restore,
corrupt database rejection, changed-file detection, disk limits, private service
configuration capture, incomplete-status reporting and checksums. They do not
read `/opt/vidapp` or contact production Redis.

`scripts/check_backup_redis.py` is an optional real Redis 7 integration check. It
uses two disposable, network-isolated Docker containers, tests authenticated
snapshot/verification and restoration of two logical databases and a TTL, checks
that the source remains intact, and verifies that incorrect credentials produce
an incomplete result. It needs the `redis:7-alpine` image and Docker access; it
does not install or start a Redis service on the host.

Executed locally on 2026-12-10: **16 isolated tests passed**, including SQLite
WAL recovery and disk-reserve checks. The real Redis snapshot/check/restore test
also passed with authentication, two logical databases and expiry preservation;
incorrect credentials were reported incomplete. These are development fixtures,
not a claim that a backup has already run on the Contabo VPS.
