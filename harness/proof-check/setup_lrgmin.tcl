# setup_lrgmin.tcl: benchmark setup of one Large Lemma Miners hard bench, for check.tcl.
#
# The bench declares `property prop` and asserts nothing, so the bench is analyzed with
# `target: assert property (prop);` added after the property (each bench has one property).
# Nothing is blackboxed: by default Jasper would cut wide multipliers, which no witness may use.
# Jasper ignores initial blocks: a bench without a reset input starts with every register at
# zero, which is what the initial blocks of those benches (buffer_*) set.
#
# Environment:
#   CHECK_ROOT   directory that holds the shipped tree
#   CHECK_BENCH  path of the bench in that tree

set bench [slurp $::env(CHECK_ROOT)/$::env(CHECK_BENCH)]
set with_target [open bench_with_target.sv w]
puts $with_target [regsub {\mendproperty\M} $bench "&\ntarget: assert property (prop);"]
close $with_target

analyze -sv12 bench_with_target.sv
foreach file $check_aux { analyze -sv12 $file }
elaborate -disable_auto_bbox
set bench_clock [expr {[regexp {\mposedge clock\M} $bench] ? "clock" : "clk"}]
clock $bench_clock
if {[regexp {\mrst\M} $bench]} { reset rst } else { reset -none -non_resettable_regs 0 }

set check_targets [get_property_list -include {type assert}]
set check_protected [list $bench_clock rst]
