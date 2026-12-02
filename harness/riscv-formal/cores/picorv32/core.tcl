# PicoRV32: single-file core (picorv32/picorv32.v); every instance's top file includes the stock
# riscv-formal wrapper.sv and picorv32.v.
proc rvf_core_incdirs {src_root} {
    return [list $src_root/riscv-formal/cores/picorv32 $src_root/picorv32]
}

proc rvf_analyze_core {src_root} {}
