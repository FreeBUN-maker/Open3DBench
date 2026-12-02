#!/usr/bin/env bash
# Offline rebuild inside the documented official image.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [[ ${1:-} == --help ]]; then
  echo "Usage: $0 <new-build-directory> [jobs:1..32]"
  exit 0
fi
[[ $# -ge 1 && $# -le 2 ]] || { echo "Usage: $0 <new-build-directory> [jobs:1..32]" >&2; exit 2; }
jobs=${2:-16}
[[ $jobs =~ ^[1-9][0-9]*$ ]] && (( jobs <= 32 )) || { echo 'jobs must be in 1..32' >&2; exit 2; }
mkdir -p "$1"
work=$(realpath "$1")
[[ ! -e $work/openroad-src && ! -e $work/build ]] || { echo 'Build directory must be new.' >&2; exit 2; }
tar -xzf "$root/source/openroad-full-source.tar.gz" -C "$work"
cp -a "$root/source/OpenROAD-GRT/openroad_src/." "$work/openroad-src/"
cmake -S "$work/openroad-src" -B "$work/build" -G 'Unix Makefiles' \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$work/install" \
  -DOPENROAD_VERSION=305d3ba2ddfd00591924cc586ad408179f566afe+public.f2196d5233f6 \
  -DBoost_ROOT=/usr/local -DBoost_DIR=/usr/local/lib/cmake/Boost-1.89.0
cmake --build "$work/build" --target openroad -j "$jobs"
"$work/build/bin/openroad" -version
printf 'Rebuilt executable: %s/build/bin/openroad\n' "$work"
echo 'To replace the packaged executable: copy the above file to bin/openroad.real.'
