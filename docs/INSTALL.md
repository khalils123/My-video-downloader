# Install on Flask / Contabo

## Release prerequisites

Complete [source reconciliation](INTEGRATION.md) first. Do not execute the old
raw-file updater. Confirm actual service user/paths, available disk, existing
workers, nginx configuration and backup location. Examples below use `vidapp`,
`/opt/fastvideos/releases/<revision>`, and `/opt/fastvideos/current`; adapt them to
staging before touching production. The sample units are not installed automatically.

On Ubuntu 22.04/24.04, provision Python 3.10+, venv/build tooling, Redis 6+ (tested with 7), FFmpeg,
DejaVu fonts, and nginx. Keep Redis on loopback or a private socket with ACL/auth;
use TLS if Redis is remote. Do not expose Redis/RQ to the internet. Disk must fit
originals, previews, exports, ZIPs and nginx upload temp files simultaneously.
FFmpeg 6.1.1 was used for reconciliation. Verify that the installed build provides
`-fps_mode`, libx264 and libass. The rotation test fixture uses `-display_rotation`.

```bash
sudo apt-get update
sudo apt-get install python3-venv python3-dev build-essential ffmpeg redis-server fonts-dejavu-core
```

1. Export the complete reviewed revision into a **new immutable release directory**.
   Create `.venv` there and install `requirements-studio.txt`. Keep the previous
   release and its venv for rollback. `requirements-runtime-tested.txt` records the
   exact packages used in this workspace; review compatibility before using on VPS.
2. Create `/var/lib/fastvideos-studio` and `/var/cache/fastvideos-models`, owned by
   the service account, mode 0700. Keep studio data outside legacy DOWNLOAD_DIR.
3. Copy `.env.example` to `/etc/fastvideos/studio.env`, owner service account,
   mode 0600, outside Git. Generate secrets with the interactive
   `scripts/generate_studio_secrets.py /secure/path/secrets.env` helper and merge
   them into this file. Keep `STUDIO_ENABLED=0` until staging is verified.
   A systemd EnvironmentFile is not a shell script: do not `source` password hashes.
4. Load the same environment file in the existing Flask/Gunicorn service and the
   new worker/cleanup units. Preserve both existing legacy workers and their `vidapp` account. Start with
   **one** separately budgeted Studio worker only after staging verifies that
   the combined workload fits the VPS. Gunicorn should retain capacity for normal
   website requests while uploads spool; use at least two web workers or threads
   and a suitable upload timeout. Do not run transcription in web workers.
5. Pre-download the Faster-Whisper model under the service account/cache path:

   ```bash
   HF_HOME=/var/cache/fastvideos-models .venv/bin/python -c \
     'from faster_whisper import WhisperModel; WhisperModel("base", device="cpu", compute_type="int8")'
   ```

   Initial model download requires network access; subsequent local inference does
   not need a paid API. Use `base`/CPU/int8 on modest VPS instances. The resource
   detector chooses base below 8 GiB and small otherwise if no model is configured.
   CUDA support requires a compatible CTranslate2/CUDA/cuDNN stack; CPU is validated.
   FFmpeg still uses libx264 so output doesn't depend on NVENC availability.
6. For generated metadata, optionally install `requirements-metadata.txt`, place
   a licensed instruction-tuned GGUF model outside Git, and set `STUDIO_LLM_MODEL`
   to its absolute path. Start with a small quantized model and validate its chat
   template/JSON quality. Without this, suggestions are explicitly extractive.
7. Merge `deploy/nginx-studio.conf` into the existing HTTPS virtual host. Preserve
   every existing location. Set body/temp-storage limits to match the app. Run
   `nginx -t`. Only enable `TRUST_PROXY_HEADERS=1` when nginx overwrites X-Real-IP
   and the application is unreachable directly. Studio throttling intentionally
   ignores forwarded headers; behind nginx its default IP bucket is shared.
8. Review/adapt `deploy/studio-worker@.service`, cleanup service and timer. Configure
   the existing web service to use the same release and environment. Run
   `systemctl daemon-reload`, then enable the studio worker and cleanup timer only
   after the full staging validation below. Keep model cache writable for workers.

## Staging gate

Use a separate Redis instance/databases and separate data directories. Enable
STUDIO_ENABLED=1 with test-only secrets. Test the old UI in both themes/languages,
all original downloads/photos/audio/library/ZIP/caption/trim tools, live-only media
APIs, and the Android client contract. Test a licensed real podcast end-to-end:
login, upload progress, duplicate upload, transcription, suggestions, corrections,
manual clips, speaker changes, silence cuts, 720/1080 previews, exports, ZIP metadata,
worker interruption/retry, logout, unauthorized access, TTL cleanup and low disk.

Run benchmarks on the VPS with a fixed licensed input, warm models and no other
jobs. Record upload/download throughput, yt-dlp fetch time, transcript real-time
factor, per-clip render time, peak RAM and CPU, then compare the previous release
using the same inputs/settings. The included local synthetic encode benchmark is
only a partial comparison. Capture visual quality and transcription accuracy too.

Only after this gate, back up source/env/SQLite/Redis as described in ROLLBACK.md,
drain existing jobs, switch the release symlink atomically, restart services and
smoke-test `/healthz`, `/`, `/tools/` and studio authentication. Watch error logs,
queue depth, RAM and disk. No automated production deployment is performed here.

## Review-release migration notes

Ship the complete checkout, including `security.py`, `egress.py`, and `process_exec.py`; deploying only `studio/` is insufficient. Linux is the supported process-supervision platform. Keep `DOWNLOAD_COOKIE_SECURE=1` (default) on HTTPS; use 0 only for isolated local HTTP development. Browser cookies now identify anonymous download ownership. Back up the library before the additive owner-column migration and retain shared authentication for accessing old unowned entries.

HTTP(S) outbound downloads now traverse a local authenticated guard. Permit worker loopback connections and public destination ports 80/443. HTTP(S) upstream proxies must support CONNECT to numeric IPv4/IPv6 destinations; SOCKS-only providers are not supported by the guard. Check the actual yt-dlp extractor, FFmpeg downloader, gallery downloader and custom PO-token provider on staging. Server firewall/egress ACLs should additionally deny private/link-local destinations for external media workers, with only explicit Redis/PO-provider exceptions. The guard is defense in depth, not an OS sandbox for every third-party plugin.

`STUDIO_MAX_CLIP_SECONDS` defaults to 600 for manual clips; AI preferences allow 5–180 seconds. `MAX_PENDING_DOWNLOADS` defaults to 100. Keep both existing legacy workers; add at most one separately budgeted Studio worker initially. The Studio budget does not impose a shared hard CPU quota on legacy workers. Enable the private `/studio/api/health` endpoint for operator diagnosis. No new mandatory paid service or model credentials are required.

Set `PUBLIC_ORIGIN=https://fastvideosdownloader.com` (or the exact staging origin) to bind browser mutations to the intended public HTTPS origin behind nginx TLS termination. If unset, the fallback compares the Origin scheme/host to the request Host without assuming Gunicorn receives HTTPS directly.

## Reconciled Media Tools

The release includes the deployed `/tools/` blueprint and SEO pages. Give the
web process and legacy RQ workers the same `MEDIA_TOOLS_DIR` and private access
to it. The default is `/var/lib/vidcapture/media_tools`. The legacy orphan sweep
only considers downloader job directory names and leaves this directory alone.
Both Media Tools and downloader jobs share the legacy queue. The web service
runs retention cleanup on its normal sweep, and the standalone
`cleanup_media_tools.py` remains compatible with an existing cleanup schedule.
Set an nginx request-body limit consistent with `MEDIA_TOOLS_MAX_MB` plus 1 MiB
of multipart overhead. The default upload limit is 100 MiB.

The existing public contract uses a random 128-bit task ID as a bearer
capability for status and file requests. Clients must treat these URLs as
private, including access logs and any external error-reporting services. Set
`MEDIA_TOOLS_REQUIRE_AUTH=1` for additional Basic Auth on Media Tools. With
site-wide Basic Auth configured, Media Tools uses the same credentials.
Otherwise the username is `media` and the password comes from
`MEDIA_TOOLS_PASSWORD`. Release tests exercise the public contract and the
additional auth mode.

The legacy subtitle tool still uses optional OpenAI Whisper CLI and local
Argos language packs. Podcast Studio uses Faster-Whisper. To preserve subtitle
availability, make the CLI and its cached weights available to legacy workers
when releasing into an environment that already provides them. The deployed
Real-ESRGAN menu item reports that its GPU frame-processing pipeline is not
configured. The experimental watermark tools require OpenCV and may skip
detection when a stable corner region cannot be found. Moving watermark
output uses nominal frame rate and requires visual review on VFR sources.

Legacy completed files can be downloaded again until retention cleanup. The
database migration leaves pre-existing library items in the shared
authenticated workspace. Existing Media Tools RQ jobs with three arguments
remain readable by the new workers. Drain old and new work before a release
switch, since an old worker cannot accept the new four-argument payload.

## Continuation audit compatibility and proxy boundary

The tested isolated runtime now includes redis-py8.0.1 and OpenCV5.0.0.93,
matching those major versions reported on the VPS. The exact runtime pins are
in `requirements-runtime-tested.txt`. Upgrade pip in the **new staging venv**
before installing; the audit used pip26.3.1. Do not upgrade the live venv in place.
The complete release must include `studio/models/` (YuNet model and MIT license).
OpenCV5 removed Haar CascadeClassifier; the bundled offline detector avoids that
failure. GPU, optional GGUF metadata and native phone hardware remain separate
validation items.

When `TRUST_PROXY_HEADERS=1`, only peers in `TRUSTED_PROXY_CIDRS` can supply
`X-Real-IP`. The default trusted networks are `127.0.0.1/32,::1/128`. Keep Gunicorn
on loopback and configure Nginx to overwrite `X-Real-IP` with `$remote_addr`.
For a different private reverse proxy, explicitly specify its narrow CIDRs;
never trust `0.0.0.0/0` or `::/0`. Without the flag, forwarded headers are ignored.
This preserves public access while preventing direct callers from choosing a
new rate-limit bucket on every request. No production proxy settings were changed.

New release orchestration requires upgraded hooks implementing `contract` and
`preflight OLD NEW UNITS_JSON`. The coordinator sends the exact service list;
older helpers reject the handshake before maintenance is entered. Deploy control
helpers together only in an approved window. `leave` additionally requires a
fresh successful smoke receipt matching the gate, config and running service PIDs.
This does not bypass flat-layout preflight or authorize deployment.
