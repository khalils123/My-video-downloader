# Reconciling production source

The deployed source copy was verified file by file against the private nine-file
checksum manifest and against the readable files under `/opt/vidapp`. The app
matched the Git history at `aeb1eb4` apart from the deployed site additions.
The reconciliation applied those additions to `66b1318`, retaining the guarded
downloader, browser ownership, process supervision and Studio. The source copy's
`app.py` SHA256 was
`73aa3998dd9d4194f6cd28a63b20580a1db965d0346016229ff6b7b38b12212f`.
The legacy page assets are inline. Production credentials, uploads, installed
environments, service settings and backups stay private.

See [the reconciled validation report](RECONCILIATION-2026-12.md) for the test results and staging gaps.

The deployed contracts are `GET /healthz`, `POST /tools/api/process`,
`GET /tools/api/status/{task_id}` and `GET /tools/api/file/{task_id}`.
Media Tools accepts multipart `file` plus the original operation fields, returns
`202` with `id` and `status: queued`, and reports `queued`, `running`, `done`
or `error` while polling. An unreadable upload returns HTTP 400 before enqueue.
The completed status includes the download URL. Public traffic uses the
unguessable task ID as a credential. Optional Basic Auth is described in
[INSTALL.md](INSTALL.md). Test the actual Android client and production
proxy/PO-token configuration in private staging before approving a release.

The deployed `metadata_remover.pyo` was flattened source text that could not be
executed as Python. The retained filename now contains a working packet-copy
CLI, called with `python metadata_remover.pyo <input>`. The original
`media_cleaner.py` entry point also ships. Avoid direct imports of legacy CLI
scripts.

Keep Studio data outside the downloader's cleanup tree. Drain the legacy RQ
queue before switching between releases. See [ROLLBACK.md](ROLLBACK.md).

New studio endpoints are namespaced `/studio/`:

| Method/path | Contract |
| --- | --- |
| GET/POST `/login` | Password login, HTML form token |
| GET `/api/projects` | Private history summaries |
| POST `/api/projects` | Multipart `file`; 202 new or 200 exact duplicate |
| GET `/api/projects/{id}` | Status, transcript, editable clip metadata |
| POST `/api/projects/{id}/clips` | JSON clip range/settings; optional existing `id` |
| POST `/api/projects/{id}/transcript` | JSON `index`, corrected `text` |
| POST `/api/projects/{id}/preview` | JSON `clips: [id, ...]` |
| POST `/api/projects/{id}/export` | Same; selected clips require current previews |
| POST `/api/projects/{id}/retry` | Retry the failed analysis, preview or export operation |
| POST `/api/projects/{id}/delete` | Delete idle project and media |
| GET `/media/{id}/{file}` | Authenticated, allowlisted, range-capable media |
| POST `/api/logout` | Revoke the current Redis session |

All state-changing API calls require `X-CSRF-Token` from the authenticated dashboard.
Cookies are HttpOnly, SameSite Strict, Secure by default, expire after eight hours,
and are revoked on logout/password changes. Redis failure fails closed. Never
expose this namespace as an anonymous processing API.
