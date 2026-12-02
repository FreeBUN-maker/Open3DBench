#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
[[ $(uname -m) == x86_64 ]] || { echo 'x86_64 is required.' >&2; exit 2; }
for command in bash python3 make awk sed realpath ldd; do
  command -v "$command" >/dev/null || { echo "Missing dependency: $command" >&2; exit 2; }
done
[[ -x $root/bin/openroad.real ]] || { echo 'Missing bin/openroad.real' >&2; exit 2; }
links=$(ldd "$root/bin/openroad.real")
if [[ $links == *'not found'* ]]; then
  printf '%s\n' "$links" >&2
  exit 2
fi
python3 -c 'import argparse, collections, dataclasses, json, pathlib, re, typing'
"$root/bin/openroad" -version
