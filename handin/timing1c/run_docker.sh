#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [[ ${1:-} == --help || $# != 3 ]]; then
  echo "Usage: $0 <case> <input-root> <empty-output-dir>"
  exit 0
fi
image=${OPEN3DBENCH_CONTEST_IMAGE:-gaocr/3dbench-contest:20260914}
threads=${HANDIN_THREADS:-32}
[[ $threads =~ ^[1-9][0-9]*$ ]] && (( threads <= 32 )) || { echo 'HANDIN_THREADS must be in 1..32' >&2; exit 2; }
input=$(realpath "$2")
mkdir -p "$3"
output=$(realpath "$3")
exec docker run --rm --init --network none --cpus="$threads" \
  --user "$(id -u):$(id -g)" --ulimit stack=-1:-1 \
  -e "HANDIN_THREADS=$threads" \
  -v "$root:/submission:ro" -v "$input:/inputs:ro" -v "$output:/output" \
  --entrypoint /submission/run.sh "$image" "$1" /inputs /output
