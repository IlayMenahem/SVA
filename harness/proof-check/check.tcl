# check.tcl: certify one certificate against one benchmark (format and guarantees: README.md).
#
# Environment:
#   CHECK_SETUP  benchmark setup script. It analyzes the sources and then the files in the global
#                check_aux, elaborates, sets clock and reset, adds the benchmark's assumes, and
#                sets the globals check_targets (asserts and covers to certify) and
#                check_protected (signals that may not be abstracted: clock and reset).
#   CHECK_CERT   certificate; observer files are named relative to its directory.
#
# Writes verdict.txt in the working directory: "VERDICT PASS" or "VERDICT FAIL <reason>", then
# the observers, the benchmark ({name type disabled expression} of each assume and target) and
# one line per node. No verdict.txt means FAIL.
#
# Observer files may hold any SystemVerilog. The benchmark is set up without them and again with
# them, and both setups must give the same assumes, targets and logic (proc cone).

set LEMMA_NAME {^[A-Za-z][A-Za-z0-9]*(_[A-Za-z0-9]+)*$}
set TWIN __twin
set SIGNAL_NAME {^[A-Za-z_][\w.\[\]:]*$}
set ENGINE_NAMES {^[A-Z][A-Za-z0-9]*( [A-Z][A-Za-z0-9]*)*$}
set WHOLE_SECONDS {^[0-9]+$}
set PRINTABLE_LINES {^[\x20-\x7e\n]*$}
set FREE_KINDS {input undriven}

set report {}
set proven {}
set failed {}

# Write the verdict ("PASS" or "FAIL <reason>") with the report and leave Jasper.
proc finish {verdict} {
    set out [open verdict.txt w]
    puts $out [join [concat [list "VERDICT $verdict"] $::report] \n]
    close $out
    exit
}

# End with a failing verdict unless the condition (an expr in the caller's scope) holds.
proc require {condition why} {
    if {![uplevel 1 [list expr $condition]]} { finish "FAIL $why" }
}

proc slurp {path} {
    set in [open $path]
    try { return [read $in] } finally { close $in }
}

# Property names without the task prefix.
proc short {names} { return [string map {<embedded>:: {}} $names] }

proc field {prop name} { return [get_property_info $prop -list $name] }

# The names of the assumes that are enabled now, sorted.
proc assumes {} {
    return [lsort [short [get_property_list -include {type assume disabled 0}]]]
}

# Run the benchmark setup with the observer files aux. Returns what defines the benchmark:
# {name type disabled expression} of every assume and every target.
proc setup {aux} {
    set ::check_aux $aux
    uplevel #0 {source $::env(CHECK_SETUP)}
    set_proven_directive false
    set_prove_invariants_import off
    set ::check_targets [short $::check_targets]


    return [lmap prop [concat [short [get_property_list -include {type assume}]] $::check_targets] {
        list $prop [field $prop type] [field $prop disabled] [field $prop expression]
    }]
}

# The logic the benchmark depends on: for every signal in the fan-in cone of its assumes and
# targets, where it is driven from (file and line), what feeds it, its kind, whether it has
# several drivers and, for a free signal, that nothing drives it; then the parameters of the
# given instances. An observer must leave all of it as it is.
proc cone {instances} {
    set several [get_design_info -list multiple_driven -silent]
    set signals {}
    foreach prop [concat [get_property_list -include {type assume}] $::check_targets] {
        lappend signals {*}[get_fanin -transitive $prop -silent]
    }

    return [concat [lmap signal [lsort -unique $signals] {
        set kind [get_signal_info -type $signal]
        list $signal [get_signal_info -driver $signal -file_name -line -silent] \
            [get_fanin $signal] $kind [expr {$signal in $several}] \
            [expr {$kind in $::FREE_KINDS ? [get_fanin -show_expr $signal] : ""}]
    }] [lmap instance $instances { get_design_info -instance $instance -list parameter -silent }]]
}

# An expression from the certificate: not empty and not a command switch.
proc expression {text} {
    require {[string index [string trim $text] 0] ni {- ""}} "bad expression: $text"

    return $text
}

# Prove prop under exactly the benchmark's assumes plus the assumes named in extra, with the
# given engines (names separated by one space) and a time limit in seconds. Returns the status.
proc run {prop extra engines limit} {
    require {[regexp $::ENGINE_NAMES $engines]} "$prop: bad engine: $engines"
    require {[regexp $::WHOLE_SECONDS $limit]} "$prop: bad time limit: $limit"
    set expected [lsort [concat $::benchmark_assumes $extra]]
    require {[assumes] eq $expected} "$prop: enabled assumes are not the benchmark's and $extra"
    require {[get_status $prop] eq "unprocessed"} "$prop: has a status before its own prove"

    set_engine_mode $engines
    set_prove_time_limit ${limit}s
    prove -property $prop
    lappend ::report "NODE $prop [get_status $prop] time_s=[field $prop time] with=[join $extra ,]"

    return [get_status $prop]
}

# Take name out of the targets that still need a node, and return its type.
proc claim_target {name} {
    set index [lsearch -exact $::unclaimed $name]
    require {$index >= 0} "$name is not a target without a node"
    set ::unclaimed [lreplace $::unclaimed $index $index]

    return [field $name type]
}

# Certify a universal claim: assert id is proven from the benchmark's assumes and its parent
# lemmas, under over-approximations only (cuts: pairs of stopat, iva or counter and a signal).
# Returns 1 when proven.
proc proved {id parents cuts how} {
    set twins {}
    foreach parent $parents {
        require {$parent in $::proven} "$id: parent $parent is not an earlier proven lemma"
        assume -enable $parent$::TWIN
        lappend twins $parent$::TWIN
    }
    foreach {kind signal} $cuts {
        require {[regexp $::SIGNAL_NAME $signal] && $signal ni $::check_protected} \
            "$id: bad signal to abstract: $signal"
        switch $kind {
            stopat { stopat $signal }
            iva { abstract -init_value $signal }
            counter { abstract -counter $signal }
            default { finish "FAIL $id: unknown abstraction $kind" }
        }
    }

    set status [run $id $twins {*}$how]
    stopat -clear
    abstract -init_value -clear
    abstract -counter -clear
    foreach twin $twins { assume -disable $twin }

    return [expr {$status eq "proven"}]
}

# Certify an existential claim: cover id is reached, or assert id has a counterexample, under
# under-approximations only (constraints: extra assumes on the unabstracted design).
# Returns 1 when the trace exists.
proc witnessed {id constraints how} {
    set want [expr {[claim_target $id] eq "cover" ? "covered" : "cex"}]
    set extra {}
    foreach constraint $constraints {
        lappend extra witness_[llength $extra]
        assume -name [lindex $extra end] [expression $constraint]
    }

    set status [run $id $extra {*}$how]
    foreach name $extra { assume -remove $name }

    return [expr {$status eq $want}]
}

set text [slurp $::env(CHECK_CERT)]
require {[regexp $PRINTABLE_LINES $text] && [string first \\ $text] < 0} \
    "the certificate has a backslash or a non-printable character"
set entries [lsearch -all -inline -not -regexp [split $text \n] {^\s*$}]

set benchmark [setup {}]
if {[lindex $entries 0 0] eq "aux"} {
    set entries [lassign $entries first]
    set instances [get_design_info -list instance -silent]
    set logic [cone $instances]
    clear -all
    set aux [lmap name [lindex $first 1] { string cat [file dirname $::env(CHECK_CERT)] / $name }]
    require {[setup $aux] eq $benchmark} "an observer changes the benchmark's assumes or targets"
    require {[cone $instances] eq $logic} "an observer changes the logic the benchmark depends on"
    lappend report "OBSERVER [lindex $first 1]"
}
foreach def $benchmark { lappend report "BENCHMARK $def" }
set benchmark_assumes [assumes]
set unclaimed $check_targets

foreach entry $entries {
    switch [lindex $entry 0] {
        lemma {
            lassign $entry - id expr parents cuts how
            require {[regexp $LEMMA_NAME $id]} "bad lemma name: $id"
            assert -name $id [expression $expr]
            assume -name $id$TWIN $expr
            assume -disable $id$TWIN
            if {[proved $id $parents $cuts $how]} { lappend proven $id } else { lappend failed $id }
        }
        target {
            lassign $entry - id parents cuts how
            require {[claim_target $id] eq "assert"} "$id is a cover: it needs a witness node"
            if {![proved $id $parents $cuts $how]} { lappend failed $id }
        }
        witness {
            lassign $entry - id constraints how
            if {![witnessed $id $constraints $how]} { lappend failed $id }
        }
        default { finish "FAIL unknown entry: [lindex $entry 0]" }
    }
}

require {![llength $unclaimed]} "targets without a node: $unclaimed"
require {![llength $failed]} "nodes without the claimed status: $failed"
finish PASS
