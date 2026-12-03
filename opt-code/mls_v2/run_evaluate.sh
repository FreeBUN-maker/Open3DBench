#!/usr/bin/env bash
# One fixed official evaluation, into a new report directory.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/../scripts" && pwd)/common.sh"
prepare_environment
submission=$(realpath "$1")
report=$(realpath -m "$2")
[[ ${submission} == "${OPEN3DBENCH_ROOT}/"* && ${report} == "${OPEN3DBENCH_ROOT}/"* ]] || die "evaluation paths must be inside the workspace"
[[ ! -e ${report} ]] || die "refusing to overwrite evaluation report: ${report}"
[[ -s ${submission}/5_1_grt.odb ]] || die "missing submission ODB"
CONTEST_EXTRA_DOCKER_ARGS=(
  --name "${MLSV2_CONTAINER_NAME}"
  -e "WORK_ROOT=${CONTAINER_ROOT}/.contest/official-private/${MLSV2_CONTAINER_NAME}"
  -e "CONTEST_EVAL_THREADS=${MLSV2_THREADS:-8}"
  -e "OMP_NUM_THREADS=${MLSV2_THREADS:-8}"
  -e OPENBLAS_NUM_THREADS=1
)
run_contest evaluate "${CASE_NAME}" "${CONTAINER_INPUT}" \
  "${CONTAINER_ROOT}/${submission#"${OPEN3DBENCH_ROOT}/"}" \
  "${CONTAINER_ROOT}/${report#"${OPEN3DBENCH_ROOT}/"}"
