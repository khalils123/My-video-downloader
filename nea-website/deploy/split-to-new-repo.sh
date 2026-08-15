#!/usr/bin/env bash
# =========================================================================
# One-shot: copy the NEA website out of the My-video-downloader repo into
# its own standalone repository (khalils123/neaggov-website), with the files
# at the repo root and the deploy scripts rewritten to target the new repo.
#
# Run on the VPS (has git installed). You need a GitHub Personal Access Token
# with "repo" scope (create one at https://github.com/settings/tokens).
#
#   GH_TOKEN=ghp_your_token_here bash split-to-new-repo.sh
# =========================================================================
set -euo pipefail

: "${GH_TOKEN:?Set GH_TOKEN to a GitHub PAT with 'repo' scope, e.g. GH_TOKEN=ghp_xxx bash split-to-new-repo.sh}"

OWNER="khalils123"
NEW_REPO="${NEW_REPO:-Neagdomain}"
SRC_REPO="https://github.com/khalils123/My-video-downloader.git"
SRC_BRANCH="claude/nea-website-clone-o4lbh9"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "==> Cloning source repo"
git clone --depth 1 --branch "$SRC_BRANCH" "$SRC_REPO" "$WORK/src"

echo "==> Copying the nea-website folder to the new repo root"
DEST="$WORK/$NEW_REPO"
mkdir -p "$DEST"
cp -r "$WORK/src/nea-website/." "$DEST/"

echo "==> Rewriting deploy scripts to target $OWNER/$NEW_REPO (root-based)"
cd "$DEST"
sed -i \
  -e "s#${OWNER}/My-video-downloader#${OWNER}/${NEW_REPO}#g" \
  -e "s#${SRC_BRANCH}#main#g" \
  -e 's#SRC_SUBDIR="nea-website"#SRC_SUBDIR="."#' \
  deploy/deploy.sh
sed -i \
  -e "s#${OWNER}/My-video-downloader#${OWNER}/${NEW_REPO}#g" \
  -e "s#${SRC_BRANCH}#main#g" \
  deploy/DEPLOY.md deploy/nginx.conf
# This helper script itself is not needed in the standalone repo
rm -f deploy/split-to-new-repo.sh

echo "==> Creating initial commit and pushing to the new repo"
git init -b main -q
git add .
git -c user.email="admin@neaggov.ac.pk" -c user.name="NEA Web" commit -q -m "Initial import: National Enforcement Agency website"
git remote add origin "https://${GH_TOKEN}@github.com/${OWNER}/${NEW_REPO}.git"
git push -u origin main

echo ""
echo "Done. The website now lives at https://github.com/${OWNER}/${NEW_REPO}"
echo "From now on, redeploy the site with:"
echo "  curl -fsSL https://raw.githubusercontent.com/${OWNER}/${NEW_REPO}/main/deploy/deploy.sh | sudo bash"
