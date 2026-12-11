#!/usr/bin/env bash
# Copy a user's Gusset project into a scratch folder and write the scratch environment to check it with.
# Reads the project only (rsync from it); writes nothing there. Usage:
#   copy_project.sh <project> <scratch dir> [name]
# Makes <scratch>/<name> (default: copy), <scratch>/env.sh and the scratch settings, maker data, shop and caches.
set -euo pipefail
[ $# -ge 2 ] || { echo "usage: $0 <project> <scratch dir> [name]" >&2; exit 2; }
src=$(realpath -e "$1")
mkdir -p "$2"
scratch=$(realpath -e "$2")
name=${3:-copy}
repo=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
case "$scratch/" in "$src/"*) echo "error: the scratch folder is inside the project" >&2; exit 2;; esac
[ -e "$src/assembly.py" ] || [ -d "$src/parts" ] || { echo "error: $src is not a Gusset project" >&2; exit 2; }
dest="$scratch/$name"
[ ! -e "$dest" ] || { echo "error: $dest exists; pick another name" >&2; exit 2; }
# not the project's tasks, history, versions, staging, the agent's MCP files or the makers' consent
rsync -a --exclude /tasks --exclude /.gusset/staging --exclude /.gusset/history --exclude /.gusset/versions \
  --exclude '/.gusset/mcp*' --exclude /.gusset/makers/consent.json "$src/" "$dest/"
mkdir -p "$scratch/makers" "$scratch/config" "$scratch/xdg" "$scratch/cache"
for f in "$repo"/tests/fixtures/stock/stock_*.toml; do [ -e "$scratch/makers/${f##*/}" ] || cp "$f" "$scratch/makers/"; done
[ -e "$scratch/config/homegrown.toml" ] || cp "$repo/tests/fixtures/makers/homegrown.toml" "$scratch/config/"
cat > "$scratch/env.sh" <<ENV
# scratch environment for checking copies of a user's project: never the user's settings, config, shop or caches
export GUSSET_SETTINGS=$scratch/settings.ini GUSSET_CONFIG=$scratch/config GUSSET_HOMEGROWN=$scratch/config/homegrown.toml
export GUSSET_MAKER_DATA=$scratch/makers GUSSET_CACHE=$scratch/cache XDG_CONFIG_HOME=$scratch/xdg XDG_CACHE_HOME=$scratch/cache
export GUSSET_NO_NETWORK=1 GUSSET_STOCK_AUTO=0 GUSSET_REDUCED_MOTION=1
unset WAYLAND_DISPLAY
ENV
echo "$dest"
