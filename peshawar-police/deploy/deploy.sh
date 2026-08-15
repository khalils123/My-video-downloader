#!/usr/bin/env bash
# =========================================================================
# One-command deploy for the Peshawar Police static website.
# Pulls the latest site from GitHub and publishes it to the nginx web root.
# Run on the VPS (as root or with sudo).
#
#   curl -fsSL https://raw.githubusercontent.com/khalils123/Peshawarpolice/main/deploy/deploy.sh | sudo bash
# =========================================================================
set -euo pipefail

REPO_URL="https://github.com/khalils123/Peshawarpolice.git"
BRANCH="main"
SRC_SUBDIR="."
WEB_ROOT="/var/www/peshawarpolice"
CLONE_DIR="/opt/peshawarpolice-src"

echo "==> Fetching latest site from ${BRANCH}"
if [ -d "${CLONE_DIR}/.git" ]; then
  git -C "${CLONE_DIR}" fetch --depth 1 origin "${BRANCH}"
  git -C "${CLONE_DIR}" reset --hard "origin/${BRANCH}"
else
  rm -rf "${CLONE_DIR}"
  git clone --depth 1 --branch "${BRANCH}" "${REPO_URL}" "${CLONE_DIR}"
fi

echo "==> Publishing to ${WEB_ROOT}"
mkdir -p "${WEB_ROOT}"
rsync -a --delete \
  --exclude 'deploy/' \
  --exclude 'README.md' \
  --exclude '.git/' \
  "${CLONE_DIR}/${SRC_SUBDIR}/" "${WEB_ROOT}/"

chown -R www-data:www-data "${WEB_ROOT}" 2>/dev/null || true

echo "==> Reloading nginx"
nginx -t && systemctl reload nginx

echo "Done. Site published to ${WEB_ROOT} and served by nginx."
