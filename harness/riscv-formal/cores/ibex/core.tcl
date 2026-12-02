# Ibex: packages and modules of ibex.f (relative to the Ibex checkout) are analyzed before the
# instance's compilation unit, which includes this directory's wrapper.sv.
# RVFI enables Ibex's RVFI ports; SYNTHESIS removes simulation-only code.
proc rvf_core_incdirs {src_root} {
    return {}
}

proc rvf_analyze_core {src_root} {
    global rvf_home
    set ibex $src_root/ibex
    set list [open $rvf_home/ibex.f]
    set files {}
    foreach line [split [read $list] \n] {
        if {[string trim $line] ne ""} {
            lappend files $ibex/[string trim $line]
        }
    }
    close $list
    analyze -sv12 +define+RVFI +define+SYNTHESIS \
        +incdir+$ibex/vendor/lowrisc_ip/ip/prim/rtl +incdir+$ibex/vendor/lowrisc_ip/dv/sv/dv_utils \
        {*}$files
}
