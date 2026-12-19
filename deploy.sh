#!/bin/bash
set -euo pipefail
cat >&2 <<'MESSAGE'
The old in-place updater has been retired: it overwrote production app.py with
GitHub main, which does not contain the site's live /tools/api/* routes.

Use docs/INSTALL.md to stage the complete reconciled source in a separate release,
run tests, and follow docs/ROLLBACK.md to switch releases safely. This script makes
no changes to the server. Do not deploy the repository snapshot over live-only code.
MESSAGE
exit 2
