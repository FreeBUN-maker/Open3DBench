# Uses the same replay environment as replay_timing.tcl. Archives are read-only.
source [file join [file dirname [info script]] .. replay_timing.tcl]
set saved_separator $::hierarchy_separator
set original_spef $::env(MLSV2_REPLAY_SOURCE)/mls_merged.spef
set scratch $::env(MLSV2_REPLAY_RESULTS)

# Real DB names already contain '/' and escaped bus indices. Successful replay
# must retain complete annotation, including the passively merged HBT families.
set timing [open $scratch/mls_timing.tsv r]
set data [read $timing]
close $timing
if {[string first "ANNOTATION\tpartially_unannotated_drivers\t0" $data] < 0} {
  error "Partial SPEF annotation in real design"
}
set block [ord::get_db_block]
set changed {}
foreach inst [lrange [$block getInsts] 0 2] char {| ^ @} {
  lappend changed [list $inst [$inst getName]]
  $inst rename "mlsv2${char}/bus\[0\]"
  if {$char eq "@"} {
    if {![catch {mlsv2::flat_separator}]} { error "Separator collision accepted" }
  } else {
    set expected [expr {$char eq "|" ? "^" : "@"}]
    if {[mlsv2::flat_separator] ne $expected} { error "Separator collision not avoided" }
  }
}
foreach pair $changed { lassign $pair inst name; $inst rename $name }

# Keep valid syntax, deliberately replace one real net name with a missing name.
set fp [open $original_spef r]
set data [read $fp]
close $fp
if {![regsub {\*D_NET [^ ]+ } $data {*D_NET __MLS_MISSING_NET__ } data]} { error "No net in SPEF" }
set bad $scratch/bad.spef
set fp [open $bad w]
puts -nonewline $fp $data
close $fp
if {![catch {mlsv2::read_flat_spef $bad $scratch} message]} { error "Name mismatch accepted" }
if {$::hierarchy_separator ne $saved_separator} { error "Hierarchy separator not restored after error" }
if {[llength [glob -nocomplain $scratch/.mlsv2-spef-*]]} { error "Leaked temporary SPEF" }
file delete $bad
# Re-import succeeds after an error and restores the separator again.
set annotation [mlsv2::read_flat_spef $original_spef $scratch]
if {$::hierarchy_separator ne $saved_separator} { error "Hierarchy separator not restored on success" }
puts "MLSV2_FLAT_SPEF_SMOKE_PASS"
