# Toooba: the bsc-generated Verilog of mkProc (toooba/Verilog_RTL, CTSRD-CHERI/Toooba @190774cf, see
# toooba/BUILD_INFO.txt) is analyzed before the instance's compilation unit, which includes this
# directory's wrapper.sv. Modules of the bsc Verilog library (toooba/bsc_lib) are found with -y.
proc rvf_core_incdirs {src_root} {
    return {}
}

proc rvf_analyze_core {src_root} {
    set toooba $src_root/toooba
    analyze -sv12 -y $toooba/bsc_lib +libext+.v {*}[lsort [glob $toooba/Verilog_RTL/*.v]]
}
