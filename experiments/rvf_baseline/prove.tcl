# Baseline session: set up one riscv-formal instance and prove all its targets once in Jasper's
# automatic engine mode, with a prove time limit of RVF_TIME_LIMIT seconds.
#
# Environment: RVF_CORE, RVF_INST, RVF_TIME_LIMIT; optional RVF_SRC_ROOT (default
# $JGU_ROOT/src). The core's harness is $JGU_ROOT/harness/<core>.
# Output lines (jg.log):
#   RVF_BASE_SETUP_S <s>        analyze + elaborate + reset analysis + constraints
#   RVF_BASE_TARGETS n=<count>
#   RVF_BASE_PROVE_WALL <s>
#   RVF_BASE prop=<name> kind=<assert|cover> status=<status> engine=<e> time_s=<s> min_length=<n> max_length=<n>
source $::env(JGU_LIB)
set ::env(RVF_HARNESS) $::env(JGU_ROOT)/harness/$::env(RVF_CORE)
if {[jgu::env RVF_SRC_ROOT ""] eq ""} {
    set ::env(RVF_SRC_ROOT) $::env(JGU_ROOT)/src
}

set setup_start [jgu::now_ms]
source $::env(RVF_HARNESS)/instances/$::env(RVF_INST)/setup.tcl
puts "RVF_BASE_SETUP_S [format %.2f [expr {([jgu::now_ms] - $setup_start) / 1000.0}]]"

set limit [jgu::limit $::env(RVF_TIME_LIMIT)]
set_prove_time_limit $limit
set_prove_per_property_time_limit $limit

set targets [rvf_targets]
puts "RVF_BASE_TARGETS n=[llength $targets]"
set prove_start [jgu::now_ms]
prove -property $targets
puts "RVF_BASE_PROVE_WALL [format %.2f [expr {([jgu::now_ms] - $prove_start) / 1000.0}]]"

foreach prop $targets {
    puts [format "RVF_BASE prop=%s kind=%s status=%s engine=%s time_s=%s min_length=%s max_length=%s" \
        [jgu::token [jgu::short $prop]] [jgu::kind $prop] [jgu::token [get_status $prop]] \
        [jgu::token [jgu::field $prop engine]] [jgu::token [jgu::seconds [jgu::field $prop time]]] \
        [jgu::token [jgu::field $prop min_length]] [jgu::token [jgu::field $prop max_length]]]
}
exit -force
