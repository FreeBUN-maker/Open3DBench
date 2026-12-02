#!/usr/bin/env bash
# Native entry in the documented official image; no Docker daemon needed here.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [[ ${1:-} == --help || $# != 3 ]]; then
  echo "Usage (inside official image): $0 <case> <input-root> <empty-output-dir>"
  echo 'This frozen historical configuration has only been validated on bp_fe.'
  exit 0
fi
case_name=$1
[[ $case_name == bp_fe ]] || { echo 'This is the historical bp_fe reproduction; other cases are not validated.' >&2; exit 2; }
input=$(realpath "$2")
mkdir -p "$3"
output=$(realpath "$3")
[[ -z $(find "$output" -mindepth 1 -maxdepth 1 -print -quit) ]] || { echo 'Output directory must be empty.' >&2; exit 2; }
case_dir="$input/cases/$case_name"
[[ -s $case_dir/grt_input/4_1_cts.def && -s $case_dir/grt_input/4_cts.sdc && -s $case_dir/flow_design/config.mk ]] || { echo 'Missing case inputs.' >&2; exit 2; }
[[ -s $input/platforms/nangate45_3D/config.mk ]] || { echo 'Missing platform inputs.' >&2; exit 2; }
"$root/check_dependencies.sh"
export HANDIN_THREADS=${HANDIN_THREADS:-32}
export NPROC=$HANDIN_THREADS NUM_CORES=$HANDIN_THREADS OMP_NUM_THREADS=$HANDIN_THREADS OPENBLAS_NUM_THREADS=1
export OPENROAD_EXE="$root/bin/openroad"
export GRT_PREPARE_TCL="$root/source/algorithms/timing1c/prepare_timing_mls.tcl"
export TMLS_MAX_NETS=1 TMLS_TARGET_NET=net1388
export TMLS_PATH_COUNT=2000 TMLS_MIN_SPAN_UM=50.0 TMLS_MAX_FANOUT=32
# Do not inherit experimental hooks or weakened guide checks from another run.
unset GRT_FEEDBACK_TCL GRT_FINAL_FEEDBACK_TCL GRT_INPUT_ODB GRT_INPUT_DEF
export VALIDATE_DIE_GUIDES=1
export BOTTOM_DIE_MIN_LAYER=metal2 BOTTOM_DIE_MAX_LAYER=metal10
export UPPER_DIE_MIN_LAYER=metal11 UPPER_DIE_MAX_LAYER=metal20
ulimit -s unlimited
work="$output/.work"
mkdir -p "$work/flow/designs/nangate45_3D/bp_fe_top" "$work/flow/platforms"
cp -a "$root/runtime/flow/." "$work/flow/"
cp -a "$case_dir/flow_design/." "$work/flow/designs/nangate45_3D/bp_fe_top/"
ln -s "$input/platforms/nangate45_3D" "$work/flow/platforms/nangate45_3D"
export FLOW_HOME="$work/flow"
cd "$FLOW_HOME"
make_args=("DESIGN_CONFIG=$FLOW_HOME/designs/nangate45_3D/bp_fe_top/config.mk" "FLOW_VARIANT=timing1c" "WORK_HOME=$work/data" "OPENROAD_EXE=$OPENROAD_EXE" "NPROC=$HANDIN_THREADS" TIME_CMD=)
make "${make_args[@]}" vars > "$output/prepare.log" 2>&1
set -a
source "$FLOW_HOME/vars.sh"
set +a
export NPROC=$HANDIN_THREADS NUM_CORES=$HANDIN_THREADS
mkdir -p "$RESULTS_DIR" "$LOG_DIR" "$REPORTS_DIR"
cp "$case_dir/grt_input/4_1_cts.def" "$RESULTS_DIR/4_1_cts.def"
cp "$case_dir/grt_input/4_cts.sdc" "$RESULTS_DIR/4_cts.sdc"
"$OPENROAD_EXE" -exit -no_init "$FLOW_HOME/scripts_3D/load_cts.tcl" > "$output/load_cts.log" 2>&1
mv "$RESULTS_DIR/my_cts.odb" "$RESULTS_DIR/4_cts.odb"
make "${make_args[@]}" do-5_1_grt > "$output/grt.log" 2>&1
[[ -s $RESULTS_DIR/.grt_finalize_complete && -s $RESULTS_DIR/5_1_grt.odb && -s $RESULTS_DIR/route.guide ]]
cp "$RESULTS_DIR/5_1_grt.odb" "$RESULTS_DIR/route.guide" "$RESULTS_DIR/timing_mls_candidates.tsv" "$output/"
cp -a "$LOG_DIR" "$output/flow_logs"
echo "GRT result: $output/5_1_grt.odb"
