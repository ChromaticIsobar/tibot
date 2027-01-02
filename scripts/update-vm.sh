#!/usr/bin/env bash
set -Eeuo pipefail

repo_dir="${TIBOT_REPO_DIR:-$HOME/tibot}"
service_name="${TIBOT_SERVICE_NAME:-tibot}"

cd "$repo_dir"
git fetch origin main
git switch main
git pull --ff-only origin main
git submodule update --init --recursive
uv sync --locked --no-dev
sudo systemctl restart "$service_name"
sudo systemctl --no-pager --full status "$service_name"
