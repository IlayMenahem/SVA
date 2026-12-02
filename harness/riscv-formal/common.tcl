# common.tcl: shared setup of every riscv-formal instance of one core.
# Sourced by instances/<name>/setup.tcl, which first sets rvf_core, rvf_inst, rvf_group, rvf_top,
# rvf_clock, rvf_reset, rvf_rigid, rvf_target_kind, rvf_live and rvf_home (the core's harness
# directory). It analyzes, elaborates, sets clock and reset, holds the anyconst registers rigid and
# declares the unbounded liveness assertions. It never calls prove.
#
# Environment:
#   RVF_HARNESS   the core's harness directory (contains this file, core.tcl, instances/)
#   RVF_SRC_ROOT  directory with riscv-formal/ and the core sources (ibex/, picorv32/)
#   JGU_LIB       jasper-utils Tcl library
if {![llength [info procs jgu::rigid]]} {
    source $::env(JGU_LIB)
}
set rvf_src_root $::env(RVF_SRC_ROOT)
set rvf_src $rvf_src_root/riscv-formal
set rvf_dir $rvf_home/instances/$rvf_inst

# core.tcl defines rvf_core_incdirs and rvf_analyze_core (packages and modules analyzed before
# the instance's compilation unit; empty for single-file cores included by the unit).
source $rvf_home/core.tcl
rvf_analyze_core $rvf_src_root

# One compilation unit per instance: <inst>.sv includes defines, testbench, checker, wrapper and,
# for single-file cores, the core. The instance directory comes first so patched checkers shadow
# the stock ones. No YOSYS define (see README).
set rvf_incdirs [list $rvf_dir $rvf_home $rvf_src/checks $rvf_src/insns {*}[rvf_core_incdirs $rvf_src_root]]
analyze -sv12 {*}[lmap d $rvf_incdirs {string cat +incdir+ $d}] $rvf_dir/$rvf_inst.sv
# No multiplier, divider or array is blackboxed.
elaborate -top $rvf_top -disable_auto_bbox

clock $rvf_clock
reset $rvf_reset

# riscv-formal "anyconst" registers (rvformal_rand_const_reg) are undriven regs outside YOSYS:
# free on every cycle in Jasper. Hold each at one free value.
set rvf_rigid_names {}
foreach sig $rvf_rigid {
    lappend rvf_rigid_names [jgu::rigid $sig]
}

# Unbounded liveness assertions (liveness, hang); see README.
foreach {name expr} $rvf_live {
    assert -name $name $expr
}

# Target properties of this instance: the asserts (the covers for cover and csrc_hpm, whose
# checkers have no assertion; the rvf_live assertions for liveness and hang).
proc rvf_targets {} {
    global rvf_target_kind rvf_live
    if {$rvf_target_kind eq "cover"} {
        set covers {}
        foreach c [jgu::props cover] {
            if {![string match *:precondition* $c]} { lappend covers $c }
        }
        return $covers
    }
    if {[llength $rvf_live]} {
        set targets {}
        foreach {name expr} $rvf_live { lappend targets [lindex [jgu::props assert $name] 0] }
        return $targets
    }
    return [jgu::props assert]
}
