# Repository continuation audit

This report records isolated Cloud validation of the continuation from production
checkpoint `7823a0530fa5f05bb8d5d932528035e37a413b01`. It does not authorize or
report a production deployment. Both existing legacy workers, the `vidapp`
service account and public Media Tools policy are preserved. Studio retains its
private operator workspace. Model and reasoning configuration was not changed.

## Changes and reasons

- Resource discovery now reads the worker's actual cgroup-v2 membership and
  ancestor quotas, cpusets and memory usage. It no longer assumes host memory or
  the cgroup mount root represents a service's available capacity.
- A lost Redis capacity lease cancels media subprocess groups and prevents later
  successful publication. Transcription checks cancellation between yielded
  segments; interruption inside a long native inference call is not instantaneous.
- Real OpenCV 5 execution exposed removal of `CascadeClassifier`. The tracker now
  uses bundled offline YuNet on OpenCV 4/5, verifies its SHA-256 before loading,
  and includes the pinned source and MIT license. Tracking remains a face/mouth
  motion heuristic, not overlapping-speaker identification.
- The cutover coordinator and protected hook configuration must agree on exactly
  the same service set. An explicit protocol handshake makes older hooks refuse
  before maintenance begins. Admission reopening requires a fresh smoke receipt
  matching the gate, configuration and service PIDs. Failed new smoke checks
  invalidate previous success; process changes during smoke refuse the receipt.
- Proxy headers are accepted only from configured immediate trusted peers, and
  their IP values must parse. Default trust remains disabled. Nginx must overwrite
  the header and direct ingress must remain restricted when trust is enabled.
- Dependency ranges now support the observed Redis 8/OpenCV 5 stack; exact tested
  runtime pins are included. No production environment was upgraded. Deprecated
  Redis `setex` uses were replaced with `set(..., ex=...)`.
- Publisher discovery excludes commented unit text and avoids matching
  “redistribution” as Redis. Discovery remains an inventory aid, not proof that
  all remote/indirect publishers are stopped.
- Python 3.11-only file hashing was replaced with streaming SHA-256 for the stated
  Python 3.10 compatibility floor. Python 3.10 was not available for execution.

## Validation evidence

Environment: isolated Linux, Python 3.12, 2 effective CPUs, 8 GiB cgroup memory,
FFmpeg 7.1.5, disposable Redis 7.4.2 on loopback port 16379, redis-py 8.0.1,
RQ 2.12.0, OpenCV 5.0.0.93. This is not the VPS performance environment.

| Check | Observed result |
|---|---|
| Baseline suite | 280 passed, 3 subtests |
| Final complete suite, including proxy changes | 299 passed, 3 subtests, 57.99 seconds |
| Subsequent final hook review and regression tests | 21 passed; includes failed-smoke invalidation and PID changes during smoke |
| Real RQ/Whisper/FFmpeg smoke | Passed: 61.8-second synthetic speech source, 17 transcript segments; preview, 720/1080 vertical exports and ZIP; 37.34 seconds total |
| Browser flow | Passed in Chromium desktop and iPhone 13 emulation: login, project, playable preview, editing, invalidation/export guard, mobile layout, manual save and logout; no page errors |
| Real face tracking | Passed controlled eight-second left/right shot change with public-domain NASA portrait; no identity/overlap claim |
| Dependency consistency | `pip check` passed |
| Python advisory audit | 69 installed distributions checked, no known advisories after upgrading isolated pip from 25.0.1 to 26.3.1 |
| Static checks | Python compile, JavaScript syntax and whitespace checks passed |

The first real smoke failed on the OpenCV 5 API incompatibility; the corrected
implementation passed the rerun. Initial advisory findings concerned the old
isolated pip; neither result was hidden or treated as a production fix. Browser
emulation is not native Safari or Android hardware testing. The synthetic speech
smoke is not a human-reference word-error-rate measurement. See
[smoke evidence](smoke-result.json) and [runtime pins](../requirements-runtime-tested.txt).

## Bounded rendering benchmark

Three alternating-order runs, eight-second synthetic 1280×720 input, equal
two-thread encode/decode/filter budgets. This compares an existing one-pass
renderer with a two-pass reference, not old versus new production versions.

| Output | Two-pass median | One-pass median | Elapsed-time reduction |
|---|---:|---:|---:|
| 720×1280 | 4.818 s | 2.774 s | 42.4% |
| 1080×1920 | 9.478 s | 5.197 s | 45.2% |

[Raw runs and environment](benchmark-audit.json). The reference has two lossy
encoding passes; quality equivalence was not established. Downloading, ASR, face
tracking and real production concurrency are outside this measurement. No VPS
throughput or latency improvement is claimed.

## Production checkpoint and remaining release gates

Completed administrator evidence remains valid: dedicated account migration,
legacy hook preparation, inactive Nginx gate installation and shared runtime-only
300% CPU pilot. Maintenance is off. MemoryHigh, MemoryMax and TasksMax remain
unchanged; no representative loaded peaks justify new hard limits yet.

Remaining work requiring production/staging evidence or separate authorization:

1. Restore an actual production backup on an isolated off-host replica; recorded
   archive/checksum integrity and recovery-tool tests do not prove restoration.
2. Review nested release/venv/control file ownership, ACLs and symlink targets;
   stage the legacy flat-layout transition to immutable releases with rollback.
   Missing future releases must fail preflight, not be fabricated or bypassed.
3. Establish complete publisher pause coverage, close all ingress under separate
   authorization, and observe a stable drain. Empty counters while admission is
   open do not prove quiescence. Preserve both workers and every queued job.
4. Verify current production FFmpeg package provenance and security maintenance.
   Earlier path/hash verification alone does not establish vulnerability status.
5. Measure representative peak memory/process counts and loaded performance
   before proposing persistent CPU, memory or process limits.
6. Validate real provider downloads and operator workflows on the replica; test
   native mobile browsers and optional real GGUF metadata inference if enabled.
   Accurate overlap diarization remains outside the heuristic tracker capability.

The new hook protocol must be staged and upgraded as a coordinated control-kit
change. Installed VPS hooks remain unchanged. No production apply command is
needed for this repository completion. The rebuilt maintenance packet is for
review, not an instruction to repeat completed gate installation or CPU pilot.

Recovery tooling packages only public scripts/docs and records its source revision
and SHA-256 manifest. It contains no production backups, private configuration,
credentials or application data. Follow [rollback](ROLLBACK.md) and the
[off-host restore runbook](OFF-HOST-RESTORE.md); never restore data automatically
as part of a code rollback.

## Follow-up: complete release-tree permission checks

A subsequent repository continuation adds read-only traversal of both previous
and candidate releases before systemd validation. Every nested directory and
file, lexical ancestor and symlink target must be root-owned and protected from
group/other writes. Explicit POSIX access/default ACLs are conservatively refused,
even when a particular ACL might be harmless; review and normalize the staged
copy rather than silently accepting it. ACL inspection errors also fail closed.

Broken links, link cycles, special files, external directory symlinks, detected
cross-device entries, and inventories exceeding 500,000 entries are refused.
Protected external regular-file symlinks remain allowed for virtual-environment
Python interpreters. Internal directory aliases are checked through their target
and the complete tree traversal. Missing future releases remain a refusal.
The check performs no chmod, chown, ACL modification, service operation or gate
activation. A failed inspection requires no rollback because it makes no changes.

Validation: **146 administrator-tool tests and 3 subtests passed** (1.13 seconds),
including 13 new filesystem-layout cases and existing cutover/rollback tests.
CI is unprivileged: the new tests use real files, modes, links and a FIFO, with
root UID/ancestor protection simulated; ACL presence/read failures are injected.
This is not a privileged production filesystem audit. The previous application,
browser and media results remain historical evidence and were not repeated for
this isolated preflight change.

This closes the missing recursive release-content check in the repository, not
all immutability concerns. Control-environment dependencies still need separate
operator inventory. The check is a point-in-time view, not protection against a
concurrent privileged writer; staging must freeze writers and separately review
mount topology (including same-device bind mounts), system dependencies and
actual ownership/ACLs. The installed VPS helpers are unchanged. The recovery kit
published for b58435e remains pinned to that revision, not this follow-up.
