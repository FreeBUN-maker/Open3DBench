# Flat OpenDB names can contain '/', which is not design hierarchy.
# Follows the fixed evaluator's separator approach; never edits its SPEF.
namespace eval mlsv2 {}

proc mlsv2::flat_separator {} {
  set block [ord::get_db_block]
  if {[llength [$block getModInsts]] != 0} { error "MLSv2 requires a flat design" }
  set candidates {| ^ @}
  set masters [dict create]
  set objects [concat [$block getInsts] [$block getNets] [$block getBTerms]]
  foreach inst [$block getInsts] { dict set masters [$inst getMaster] 1 }
  foreach master [dict keys $masters] { lappend objects {*}[$master getMTerms] }
  foreach obj $objects {
    foreach char $candidates {
      if {[string first $char [$obj getName]] >= 0} {
        set candidates [lsearch -all -inline -not -exact $candidates $char]
      }
    }
  }
  if {![llength $candidates]} { error "No collision-free flat SPEF separator" }
  return [lindex $candidates 0]
}

proc mlsv2::capture {command path} {
  utl::redirectStringBegin
  set code [catch {uplevel 1 $command} result options]
  set diagnostics [utl::redirectStringEnd]
  set fp [open $path w]
  puts -nonewline $fp $diagnostics
  close $fp
  if {$code} { return -options $options $result }
  return $diagnostics
}

proc mlsv2::read_flat_spef {path scratch} {
  set separator [mlsv2::flat_separator]
  set original $::hierarchy_separator
  set input [open $path rb]
  set temporary ""
  set temporary_path ""
  try {
    set temporary [file tempfile temporary_path [file join $scratch .mlsv2-spef-]]
    fconfigure $temporary -translation binary
    set found 0
    while {[gets $input line] >= 0} {
      if {[regexp {^\*DIVIDER\s+\S+\s*$} $line]} {
        puts $temporary "*DIVIDER $separator"
        set found 1
        break
      }
      if {[regexp {^\*(NAME_MAP|D_NET)(\s|$)} $line]} { error "SPEF header has no DIVIDER" }
      puts $temporary $line
    }
    if {!$found} { error "SPEF header has no DIVIDER" }
    fcopy $input $temporary
    close $temporary
    set temporary ""
    set_hierarchy_separator $separator
    set diagnostics [mlsv2::capture [list read_spef $temporary_path] $scratch/mls_spef_import.log]
    if {[regexp {\[(WARNING|ERROR) } $diagnostics]} {
      error "SPEF import reported diagnostics; see $scratch/mls_spef_import.log"
    }
  } finally {
    set_hierarchy_separator $original
    close $input
    if {$temporary ne ""} { close $temporary }
    if {$temporary_path ne ""} { file delete -force $temporary_path }
  }
  set annotation [mlsv2::capture {report_parasitic_annotation} $scratch/mls_parasitic_annotation.rpt]
  if {![regexp {Found ([0-9]+) unannotated drivers\.} $annotation -> unannotated]
      || ![regexp {Found ([0-9]+) partially unannotated drivers\.} $annotation -> partial]} {
    error "Cannot parse parasitic annotation; see $scratch/mls_parasitic_annotation.rpt"
  }
  if {$partial != 0} { error "Partially annotated drivers after flat SPEF import: $partial" }
  puts "MLSv2 flat SPEF: separator=$separator unannotated=$unannotated partial=$partial"
  return [dict create unannotated_drivers $unannotated partially_unannotated_drivers $partial \
    import_warnings 0 separator $separator]
}
