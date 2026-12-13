# sanity.tcl: set a mul-module bench up with setup_lrgmin.tcl, unchanged, then check that the
# property's antecedent is reachable with nonzero operands and that BMC finds no shallow
# counterexample.
#   CHECK_ROOT=<dir> CHECK_BENCH=<bench> SANITY_COVER=<expr> jg -batch -tcl sanity.tcl
proc slurp {path} {
    set in [open $path]
    try { return [read $in] } finally { close $in }
}
set check_aux {}
source $::env(CHECK_ROOT)/harness/proof-check/setup_lrgmin.tcl
puts "SANITY targets $check_targets"
puts "SANITY assumes [get_property_list -include {type assume}]"
cover -name c_fire $::env(SANITY_COVER)
cover -name c_rst rst
prove -property c_rst -engine_mode {Ht} -time_limit 60s
puts "SANITY rst_after_reset [get_status c_rst]"
prove -property c_fire -engine_mode {Ht B} -time_limit 600s
puts "SANITY cover [get_status c_fire] [get_property_info c_fire -list trace_length]"
prove -property $check_targets -engine_mode {B} -time_limit 600s
foreach p $check_targets { puts "SANITY target [get_status $p] min_length [get_property_info $p -list min_length]" }
exit 0
