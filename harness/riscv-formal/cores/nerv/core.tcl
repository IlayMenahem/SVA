# NERV: single-file core; every instance's top file includes wrapper.sv and nerv.sv.
proc rvf_core_incdirs {src_root} {
    return [list $src_root/riscv-formal/cores/nerv]
}

proc rvf_analyze_core {src_root} {}
