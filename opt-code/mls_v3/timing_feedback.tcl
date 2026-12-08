# Independent analysis of an already evaluated DRT database. No extraction,
# edits to official reports, or writes to submission databases take place here.
set root $::env(MLSV3_ROOT)
set platform $root/input/$::env(OPEN3DBENCH_INPUT_NAME)/platforms/nangate45_3D
foreach lib $::env(MLSV3_LIB_FILES) { read_liberty $lib }
read_db $::env(MLSV3_DRT_ODB)
source $root/.contest/OpenROAD-3D/flow/scripts/sdc_compat.tcl
read_sdc_compat $::env(MLSV3_DRT_SDC)
if {[file exists $platform/derate.tcl]} { source $platform/derate.tcl }
source $platform/setRC.tcl
set_propagated_clock [all_clocks]
set ::env(MLSV2_SNAPSHOT_LIBRARY_ONLY) 1
source $root/opt-code/mls_v2/snapshot.tcl
set results $::env(MLSV3_TIMING_OUTPUT)
file mkdir $results
set annotation [mlsv2::read_flat_spef $::env(MLSV3_DRT_SPEF) $results]
sta::find_timing
set fp [open $results/mls_timing.tsv w]
mlsv2::row $fp SCHEMA 3
mlsv2::row $fp MODEL DRT_official_replay_flat_v1
dict for {name value} $annotation { mlsv2::row $fp ANNOTATION $name $value }
foreach {name value} [list tns_ns [mlsv2::ns [sta::total_negative_slack -max]] \
    wns_ns [mlsv2::ns [sta::worst_negative_slack -max]] \
    hold_wns_ns [mlsv2::ns [sta::worst_negative_slack -min]] \
    slew_violations [sta::max_slew_violation_count] \
    capacitance_violations [sta::max_capacitance_violation_count]] {
  mlsv2::row $fp METRIC $name $value
}
mlsv2::row $fp CONDITION clock_mode propagated
mlsv2::row $fp CONDITION setup max
set selected {}
foreach pin [sta::endpoints] {
  set slack [mlsv2::ns [get_property $pin slack_max]]
  if {abs($slack) >= 1e20} { continue }
  mlsv2::row $fp ENDPOINT [get_full_name $pin] $slack
  if {$slack <= 0.1} { lappend selected [list $slack [get_full_name $pin] $pin] }
}
set selected [lsort -real -index 0 $selected]
set path_id 0
set points_used 0
set covered 0
set index 0
foreach item $selected {
  lassign $item slack name pin
  set limit [expr {$index < 1024 ? 3 : 1}]
  set paths [find_timing_paths -to $pin -path_delay max -group_path_count $limit \
               -endpoint_path_count $limit -sort_by_slack]
  if {![llength $paths]} { error "No worst path for constrained endpoint $name" }
  incr covered
  foreach path $paths {
    mlsv2::row $fp PATH $path_id $name [mlsv2::ns [get_property $path slack]]
    set previous {}
    foreach point [get_property $path points] {
      incr points_used
      set pp [get_property $point pin]
      set info [mlsv2::pin_info $pp]
      set arrival [mlsv2::ns [get_property $point arrival]]
      if {[llength $info] && [llength $previous] && [lindex $info 0] eq [lindex $previous 0]} {
        mlsv2::row $fp BRANCH $path_id [lindex $info 0] [lindex $previous 1] \
          [lindex $info 1] [expr {$arrival-[lindex $previous 2]}]
      }
      set previous [expr {[llength $info] ? [concat $info [list $arrival]] : {}}]
    }
    incr path_id
  }
  incr index
  if {$index % 256 == 0} { flush $fp; puts "MLSv3 DRT timing: $index/[llength $selected] endpoints" }
}
mlsv2::row $fp SAMPLE paths $path_id
mlsv2::row $fp SAMPLE points $points_used
mlsv2::row $fp SAMPLE truncated 0
mlsv2::row $fp SAMPLE endpoint_path_limit 3
mlsv2::row $fp SAMPLE required_endpoints [llength $selected]
mlsv2::row $fp SAMPLE covered_required_endpoints $covered
close $fp
puts "MLSV3_DRT_TIMING_PASS: paths=$path_id endpoints=$covered"
