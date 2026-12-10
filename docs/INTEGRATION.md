# Reconciling production source

Observed read-only on 2026-12-07: production `/healthz` reports healthy and `/tools/`
references `/tools/api/process` and `/tools/api/status`. The user also verified
`/tools/api/file/{task_id}`. No remote branch in `khalils123/My-video-downloader`
contains these routes. This branch cannot prove preservation of their implementation.
During the initial implementation, no production site files, service settings,
database or VPS were modified. The later owner-operated backup and CLI account
setup are documented in [VPS-CODEX-HANDOFF.md](VPS-CODEX-HANDOFF.md); they do not
constitute a production release.

Before release, obtain a credential-free copy of the deployed source, templates,
static assets, dependency manifests and service/nginx configuration. Keep secrets
and live user uploads out of Git. Record the deployed revision or source checksum.
Create a release branch from that full source and merge:

- `studio/`, `requirements-studio.txt`, optional metadata dependencies and docs/tests.
- `from studio import init_app; init_app(app)` after Flask application configuration.
- Optional `/studio/` navigation link. Leave existing endpoints/templates intact.
- Review the small legacy performance changes individually against deployed code.
- Use a **sibling data directory**, never a child of the old DOWNLOAD_DIR: its old
  orphan sweep must not see the studio's media or SQLite files.

Do not manufacture replacement `/tools/api/*` routes based only on their paths.
Verify actual request fields, authentication, status vocabulary, retention and file
ownership using deployed source and staging tests. Re-run the Android upload,
process, polling and download contract against staging. Unknown production features
cannot be covered by this repository's regression suite.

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
