#!/usr/bin/env bash
# =========================================================================
# One-shot: publish the Peshawar Police website (currently staged inside the
# My-video-downloader repo under peshawar-police/) into its own repository
# khalils123/Peshawarpolice, with the files at the repo root.
#
# Run on the VPS. Needs a GitHub Personal Access Token with "repo" scope
# (create at https://github.com/settings/tokens).
#
#   GH_TOKEN=ghp_your_token bash push-to-repo.sh
# =========================================================================
set -euo pipefail

: "${GH_TOKEN:?Set GH_TOKEN to a GitHub PAT with 'repo' scope, e.g. GH_TOKEN=ghp_xxx bash push-to-repo.sh}"

OWNER="khalils123"
NEW_REPO="${NEW_REPO:-Peshawarpolice}"
SRC_REPO="https://github.com/khalils123/My-video-downloader.git"
SRC_BRANCH="claude/nea-website-clone-o4lbh9"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "==> Cloning source repo"
git clone --depth 1 --branch "$SRC_BRANCH" "$SRC_REPO" "$WORK/src"

echo "==> Copying peshawar-police/ to the new repo root"
DEST="$WORK/$NEW_REPO"
mkdir -p "$DEST"
cp -r "$WORK/src/peshawar-police/." "$DEST/"
rm -f "$DEST/deploy/push-to-repo.sh"   # helper not needed in the standalone repo

echo "==> Creating initial commit and pushing to $OWNER/$NEW_REPO"
cd "$DEST"
git init -b main -q
git add .
git -c user.email="info@peshawarpolice.gov.pk" -c user.name="Peshawar Police Web" \
    commit -q -m "Initial import: Peshawar Police website"
git remote add origin "https://${GH_TOKEN}@github.com/${OWNER}/${NEW_REPO}.git"
git push -u origin main

echo ""
echo "Done. The website now lives at https://github.com/${OWNER}/${NEW_REPO}"
echo "Deploy it on the VPS with:"
echo "  curl -fsSL https://raw.githubusercontent.com/${OWNER}/${NEW_REPO}/main/deploy/deploy.sh | sudo bash"
