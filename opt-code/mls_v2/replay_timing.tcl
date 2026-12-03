# Replay STA from immutable archived ODB/SPEF, without routing or re-merging.
set root $::env(MLSV2_REPLAY_ROOT)
set source_dir $::env(MLSV2_REPLAY_SOURCE)
set results $::env(MLSV2_REPLAY_RESULTS)
set platform $root/input/$::env(OPEN3DBENCH_INPUT_NAME)/platforms/nangate45_3D
foreach die {upper bottom} {
  foreach name {fakeram45_512x64 fakeram45_64x7 fakeram45_64x96 NangateOpenCellLibrary_typical} {
    read_liberty $platform/lib_${die}/${name}.${die}.lib
  }
}
read_db $source_dir/5_1_grt.odb
source $root/.contest/OpenROAD-3D/flow/scripts/sdc_compat.tcl
read_sdc_compat $::env(MLSV2_REPLAY_SDC)
source $platform/setRC.tcl
set_propagated_clock [all_clocks]
set ::env(MLSV2_SNAPSHOT_LIBRARY_ONLY) 1
source [file join [file dirname [info script]] snapshot.tcl]
source $source_dir/mls_collapse.tcl
file mkdir $results
set annotation [mlsv2::read_flat_spef $source_dir/mls_merged.spef $results]
mlsv2::write_timing $results $annotation
puts "MLSV2_REPLAY_PASS"
