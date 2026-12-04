# common.tcl: shared setup of every riscv-formal instance of one core.
# Sourced by instances/<name>/setup.tcl, which first sets rvf_core, rvf_inst, rvf_group, rvf_top,
# rvf_clock, rvf_reset, rvf_rigid, rvf_reset_copies, rvf_no_order_wrap, rvf_target_kind and rvf_home
# (the core's harness directory). It analyzes, elaborates, sets clock and reset and holds the
# anyconst registers rigid.
# It never calls prove.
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

# Checker registers that the checker's reset branch loads from an anyconst (rvf_reset_copies:
# register, anyconst, ...). The anyconst is X during Jasper's reset analysis, so each register would
# start as its own free value; yosys starts it equal to the anyconst. Restore that in the first
# post-reset cycle (the testbench's `cycle` resets to 1, then counts up and saturates at 255).
foreach {reg src} $rvf_reset_copies {
    assume -name rvf_reset_copy_[regsub -all {[^A-Za-z0-9_]} $reg _] "cycle == 1 |-> $reg == $src"
}

# No-wrap premise of the checks in ORDER_WRAP_CHECKS (rvf_no_order_wrap: channels): no instruction
# retires with rvfi_order 2^64-1, so the order never wraps to 0. Without it these checks are false
# after 2^64 retirements, which no bounded check reaches.
foreach ch $rvf_no_order_wrap {
    assume -name rvf_no_order_wrap_ch$ch \
        "!(rvfi_valid\[$ch\] && rvfi_order\[[expr {64 * $ch}] +: 64\] == 64'hFFFFFFFFFFFFFFFF)"
}

# The setup is complete: the assumptions above (rigid constants, reset copies, no order wrap)
# belong to the benchmark. jasper-utils fails a run whose proof uses any other assumption that
# the run did not prove.
jgu::setup_done

# Target properties of this instance: the stock asserts (the covers for cover and csrc_hpm, whose
# checkers have no assertion).
proc rvf_targets {} {
    global rvf_target_kind
    if {$rvf_target_kind eq "cover"} {
        set covers {}
        foreach c [jgu::props cover] {
            if {![string match *:precondition* $c]} { lappend covers $c }
        }
        return $covers
    }
    return [jgu::props assert]
}
