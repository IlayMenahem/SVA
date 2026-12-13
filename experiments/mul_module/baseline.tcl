# baseline.tcl: plain Jasper on a mul-module bench: setup_lrgmin.tcl, unchanged, then one prove of
# the target with the automatic engines and a 900 s limit.
#   CHECK_ROOT=<dir> CHECK_BENCH=<bench> jg -batch -tcl baseline.tcl
proc slurp {path} {
    set in [open $path]
    try { return [read $in] } finally { close $in }
}
set check_aux {}
source $::env(CHECK_ROOT)/harness/proof-check/setup_lrgmin.tcl
set start [::tcl::clock::milliseconds]
prove -property $check_targets -time_limit 900s
set wall [expr {([::tcl::clock::milliseconds] - $start) / 1000.0}]
foreach p $check_targets {
    puts "BASELINE [get_status $p] engine [get_property_info $p -list engine] min_length [get_property_info $p -list min_length] prove_wall_s $wall"
}
exit 0
