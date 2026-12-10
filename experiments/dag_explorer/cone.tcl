# cone.tcl: write the design lines in the cone of influence of some targets of one benchmark.
#
# Sets the benchmark up with the proof-check setup script (no observer files) and writes cone.txt
# in the working directory:
#   PROP <wanted> <property> <file> <first line> <last line>   where a wanted target is declared
#   LINE <wanted> <file> <first line> <last line>               a driver of a signal in its cone
#   LINE @assumes <file> <first line> <last line>               the same for the benchmark's assumes
#   DONE
# A target's cone is the transitive fan-in of the target; files are as Jasper names them.
#
# Environment:
#   CHECK_SETUP  benchmark setup script (harness/proof-check/check.tcl documents it)
#   CONE_PROPS   wanted targets, separated by spaces: a suffix of the target name such as
#                _assert_15, or * for every target of the benchmark

proc slurp {path} {
    set in [open $path]
    try { return [read $in] } finally { close $in }
}

# Lines "LINE <tag> <file> <first> <last>" of the drivers of every signal in the fan-in of props.
proc cone_lines {tag props} {
    set signals {}
    foreach prop $props { lappend signals {*}[get_fanin -transitive $prop -silent] }
    set lines {}
    foreach signal [lsort -unique $signals] {
        foreach {file ranges} [get_signal_info -driver $signal -file_name -line -silent] {
            foreach range $ranges {
                if {[regexp {^([0-9]+)-([0-9]+)} $range -> first last]} {
                    lappend lines "LINE $tag $file $first $last"
                }
            }
        }
    }

    return [lsort -unique $lines]
}

# The targets whose name ends in wanted (all targets for *); fails when there is none.
proc targets_of {wanted} {
    if {$wanted eq "*"} { return $::check_targets }
    set found [lsearch -all -inline -glob $::check_targets *$wanted]
    if {![llength $found]} { error "no target ends in $wanted" }

    return $found
}

set check_aux {}
source $::env(CHECK_SETUP)

set out [open cone.txt w]
foreach wanted $::env(CONE_PROPS) {
    set props [targets_of $wanted]
    foreach prop $props {
        lassign [get_property_info $prop -list file] file first last
        puts $out "PROP $wanted $prop $file $first $last"
    }
    puts $out [join [cone_lines $wanted $props] \n]
}
puts $out [join [cone_lines @assumes [get_property_list -include {type assume}]] \n]
puts $out DONE
close $out
exit
