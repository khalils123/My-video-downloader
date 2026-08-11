#!/usr/bin/env bash
# =========================================================================
# One-command deploy for the National Enforcement Agency static website.
# Pulls the latest site from GitHub and publishes it to the web root that
# nginx serves. Run this on the VPS (as root or with sudo).
#
#   curl -fsSL https://raw.githubusercontent.com/khalils123/My-video-downloader/claude/nea-website-clone-o4lbh9/nea-website/deploy/deploy.sh | bash
#
# or, once the repo is cloned on the server:  sudo ./deploy.sh
# =========================================================================
set -euo pipefail

REPO_URL="https://github.com/khalils123/My-video-downloader.git"
BRANCH="claude/nea-website-clone-o4lbh9"
SRC_SUBDIR="nea-website"
WEB_ROOT="/var/www/neaggov"
CLONE_DIR="/opt/neaggov-src"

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
# Copy the site contents (exclude the deploy/ helper files themselves)
rsync -a --delete \
  --exclude 'deploy/' \
  --exclude 'README.md' \
  "${CLONE_DIR}/${SRC_SUBDIR}/" "${WEB_ROOT}/"

# Let nginx (www-data) read the files
chown -R www-data:www-data "${WEB_ROOT}" 2>/dev/null || true

echo "==> Reloading nginx"
nginx -t && systemctl reload nginx

echo "Done. Site published to ${WEB_ROOT} and served by nginx."
