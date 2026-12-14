# timed.tcl: minimal supports of the nodes of a proof-check certificate, with the induction
# depth of every node kept and every check within a time limit. Runs inside Jasper; needs
# minsup.tcl beside it.
#
# The search over the sets S of lemmas a node P may assume is the one of minsup.tcl (MARCO).
# S supports P when P is k-inductive under S for the smallest k <= TIMED_KMAX at which it is
# k-inductive under its declared parents, so no induction depth rises. The step check is the
# one of kind.tcl: every flop free, P assumed on its first k cycles, traces of k + 1 states,
# engines Ht and Bm, TIMED_LIMIT_S seconds. A node that is not k-inductive under its declared
# parents for any k <= TIMED_KMAX has no depth to keep: S supports it when its certificate
# engine proves it, with the abstractions the certificate gives for it, within TIMED_LIMIT_S
# seconds.
#
# A lemma that reads earlier cycles ($past, $stable, |=>, ##n) is not a predicate of one state.
# Jasper gives a signal the value 0 before the first cycle of a trace, so assuming such a lemma
# on the arbitrary first state of a step would exclude states the design reaches. In a step it
# is therefore assumed only from the cycle at which everything it reads lies inside the trace,
# and as a node it has no depth and is checked by its own proof.
#
# A lemma family (TIMED_GROUPS) is one node. Its members keep the parents they declare inside
# the family, and the family passes when every member does. Assuming a family Q for a member m:
# when the certificate declares a parent in Q for some member of m's family, m gets the parents
# it declares in Q (maybe none), so the declared support reproduces the certificate; otherwise
# m gets every member of Q.
#
# The candidates of a node (TIMED_SCOPE) are its declared parents (declared), every lemma its
# declared proof rests on, directly or through other lemmas (ancestors, the default; any choice
# of such supports is acyclic), or every other lemma (rewire).
#
# A check with a time limit is not monotone: more assumptions can slow a proof down. So a
# candidate outside the declared parents is kept only when the node still passes with it: all
# of them when the node passes with all of them assumed, else those that pass when added one
# at a time. The search starts from the declared parents, so a minimal support inside them is
# always found; it stops after TIMED_MAX_CHECKS checks and then reports the supports found so
# far and "complete": false. A proof over the time limit counts as failing and is reported as
# unknown; a counterexample (possible under a cut) is reported as fail.
#
# A node whose check does not end within the time limit under its declared parents cannot be
# searched: it is reported with "settled": false and its declared parents as its one support.
#
# Environment:
#   CHECK_SETUP     benchmark setup script, as for harness/proof-check/check.tcl
#   CHECK_CERT      certificate.tcl; observers are named relative to its directory
#   TIMED_OUT       results file (JSON), rewritten after every node
#   TIMED_GROUPS    "gid=regex ..." lemma families (default none)
#   TIMED_NODES     nodes to search, space or comma separated (default all)
#   TIMED_TARGET    assert target that is the node `target` (others with parents keep their name)
#   TIMED_KMAX      largest induction depth tried (default 4)
#   TIMED_LIMIT_S   time limit of one proof of a check in seconds (default 60)
#   TIMED_SCOPE     ancestors (default), declared or rewire
#   TIMED_MAX_CHECKS  checks after which the search of a node stops (default 150)

namespace eval jgu {}
namespace eval jgu::kind {}
proc jgu::env {name default} {
    return [expr {[info exists ::env($name)] && $::env($name) ne "" ? $::env($name) : $default}]
}
proc jgu::json_string {text} {
    return "\"[string map {\\ \\\\ \" \\\" \n \\n \t \\t} $text]\""
}
proc jgu::json_list {items} {
    set strings {}
    foreach item $items { lappend strings [jgu::json_string $item] }
    return "\[[join $strings {, }]\]"
}
source [file join [file dirname [file normalize $::env(TIMED_TCL)]] minsup.tcl]

namespace eval timed {
    variable twin __twin
    variable step_twin __steptwin
    # lemma or target id -> the number of earlier cycles its expression reads
    variable history [dict create]
    variable limit_margin_s 2
    variable step_engines {Ht Bm}
    variable unlimited_trace_length 0
    # member id -> {prop parents cuts engines limit_s}
    variable member [dict create]
    variable group_of [dict create]
    variable members_of [dict create]
    variable base [dict create]
    # member id -> its induction depth under its declared parents, "" when it has none
    variable depth [dict create]
    variable free_init 0
    variable cache [dict create]
    variable proofs {}
    variable results {}
    variable node ""
}

# "gid=regex gid2=regex2" -> {gid regex gid2 regex2}.
proc timed::parse_groups {text} {
    set groups [dict create]
    foreach entry [regexp -all -inline {\S+} $text] {
        set cut [string first = $entry]
        dict set groups [string range $entry 0 $cut-1] [string range $entry $cut+1 end]
    }
    return $groups
}

# The node a lemma id belongs to: its family, or the id itself.
proc timed::toggle_of {id groups} {
    dict for {group pattern} $groups {
        if {[regexp -- $pattern $id]} { return $group }
    }
    return $id
}

# The arguments of the call whose opening parenthesis is at index `open` of a text, and the
# index of its closing parenthesis.
proc timed::call_arguments {text open} {
    set depth 0
    set arguments {}
    set current ""
    for {set at [expr {$open + 1}]} {$at < [string length $text]} {incr at} {
        set char [string index $text $at]
        if {[string first $char "(\[\{"] >= 0} { incr depth }
        if {[string first $char ")\]\}"] >= 0} {
            if {$depth == 0} { break }
            incr depth -1
        }
        if {$char eq "," && $depth == 0} {
            lappend arguments $current
            set current ""
            continue
        }
        append current $char
    }
    lappend arguments $current
    return [list $arguments $at]
}

# An upper bound on the number of earlier cycles an expression reads through sampled-value
# functions and delays; 0 for a predicate of one state.
proc timed::history_depth {expr} {
    set delays [regexp -all {\|=>} $expr]
    foreach {- cycles} [regexp -all -inline {##\s*(\d+)} $expr] { incr delays $cycles }
    set deepest 0
    set from 0
    while {[regexp -indices -start $from {\$(past|stable|rose|fell|changed)\s*\(} $expr call]} {
        lassign $call first open
        lassign [timed::call_arguments $expr $open] arguments close
        set cycles [string trim [lindex $arguments 1]]
        set own [expr {[string match {$past*} [string range $expr $first $open]]
            && [string is integer -strict $cycles] ? $cycles : 1}]
        set deepest [expr {max($deepest, $own + [timed::history_depth [lindex $arguments 0]])}]
        set from [expr {$close + 1}]
    }
    return [expr {$deepest + $delays}]
}

# Read the certificate: declare every lemma with a disabled twin and index the nodes. A lemma
# that reads earlier cycles also gets the twin assumed in a step.
proc timed::load {entries groups target} {
    variable member
    variable group_of
    variable members_of
    variable twin
    variable step_twin
    variable history
    foreach entry $entries {
        switch [lindex $entry 0] {
            lemma {
                lassign $entry - id expr parents cuts how
                assert -name $id $expr
                assume -name $id$twin $expr
                assume -disable $id$twin
                dict set history $id [timed::history_depth $expr]
                if {[dict get $history $id]} {
                    assume -name $id$step_twin "1'b1 ##[dict get $history $id] 1'b1 |-> ($expr)"
                    assume -disable $id$step_twin
                }
                set node [timed::toggle_of $id $groups]
            }
            target {
                lassign $entry - id parents cuts how
                if {![llength $parents]} { continue }
                dict set history $id 0
                set node [expr {$id eq $target ? "target" : $id}]
            }
            default { continue }
        }
        dict set member $id [list $id $parents $cuts {*}$how]
        dict set group_of $id $node
        dict lappend members_of $node $id
    }
    assume -name timed_reset {1'b1}
    assume -disable timed_reset
}

# The toggles a node declares outside itself, sorted.
proc timed::declared {node} {
    variable member
    variable group_of
    variable members_of
    set toggles {}
    foreach id [dict get $members_of $node] {
        foreach parent [lindex [dict get $member $id] 1] {
            if {[dict get $group_of $parent] ne $node} { lappend toggles [dict get $group_of $parent] }
        }
    }
    return [lsort -unique $toggles]
}

# The lemmas member id assumes when its node assumes the toggles in `assumed` (see the header).
proc timed::assumed_lemmas {id assumed} {
    variable member
    variable group_of
    variable members_of
    set node [dict get $group_of $id]
    set declared [timed::declared $node]
    set lemmas {}
    foreach parent [lindex [dict get $member $id] 1] {
        set toggle [dict get $group_of $parent]
        if {$toggle eq $node || $toggle in $assumed} { lappend lemmas $parent }
    }
    foreach toggle $assumed {
        if {$toggle ni $declared} { lappend lemmas {*}[dict get $members_of $toggle] }
    }
    return [lsort -unique $lemmas]
}

# The assumption that stands for a lemma in an induction step (step 1) or in a proof.
proc timed::twin_of {lemma step} {
    variable twin
    variable step_twin
    variable history
    return [expr {$step && [dict get $history $lemma] ? "$lemma$step_twin" : "$lemma$twin"}]
}

# Free the initial value of every flop, as an induction step needs, or undo it.
proc timed::set_free_init {wanted} {
    variable free_init
    if {$wanted == $free_init} { return }
    if {$wanted} { abstract -init_value * } else { abstract -init_value -clear }
    set free_init $wanted
}

# The status of an induction step of depth k: proven when no trace of k + 1 states violates
# the property, which the bounded engines report as undetermined with a longer minimal length.
proc timed::step_status {prop k} {
    set status [get_status $prop]
    set min_length ""
    catch {set min_length [get_property_info $prop -list min_length]}
    if {$status eq "undetermined" && [string is integer -strict $min_length]
            && $min_length >= $k + 2} {
        return proven
    }
    return $status
}

# Prove one member under exactly the given lemmas: {status time_s}. With k it is the induction
# step of depth k, timed by the wall clock, instead of the member's own proof. Results are cached.
proc timed::prove_member {id lemmas limit_s {k ""}} {
    variable member
    variable cache
    variable proofs
    variable step_engines
    variable unlimited_trace_length
    set key [list $id $lemmas $k]
    if {[dict exists $cache $key]} { return [dict get $cache $key] }
    lassign [dict get $member $id] prop - cuts engines
    set step [expr {$k ne ""}]
    timed::set_free_init $step
    foreach lemma $lemmas { assume -enable [timed::twin_of $lemma $step] }
    foreach {kind signal} $cuts {
        switch $kind {
            stopat { stopat $signal }
            iva { if {!$step} { abstract -init_value $signal } }
            counter { abstract -counter $signal }
        }
    }
    if {$step} {
        set hypothesis [assume -from_assert $prop -bound $k]
        set_max_trace_length [expr {$k + 1}]
        set engines $step_engines
    }
    if {[get_status $prop] ne "unprocessed"} {
        assume -enable timed_reset
        assume -disable timed_reset
    }
    if {[get_status $prop] ne "unprocessed"} { error "timed: $prop keeps the status [get_status $prop]" }
    set_engine_mode $engines
    set_prove_time_limit ${limit_s}s
    set start [::tcl::clock::milliseconds]
    prove -property $prop
    set wall [expr {([::tcl::clock::milliseconds] - $start) / 1000.0}]
    set time [get_property_info $prop -list time]
    if {$step} {
        set outcome [list [timed::step_status $prop $k] $wall]
        assume -remove $hypothesis
        set_max_trace_length $unlimited_trace_length
    } else {
        set outcome [list [get_status $prop] [expr {[string is double -strict $time] ? $time : 0.0}]]
        if {"iva" in $cuts} { abstract -init_value -clear }
    }
    stopat -clear
    abstract -counter -clear
    foreach lemma $lemmas { assume -disable [timed::twin_of $lemma $step] }
    dict set cache $key $outcome
    lappend proofs [list $id $lemmas {*}$outcome $wall $limit_s $k]
    puts "TIMED_PROOF $id k=$k status=[lindex $outcome 0] time_s=[lindex $outcome 1] wall_s=$wall\
        limit_s=$limit_s lemmas=[join $lemmas ,]"
    return $outcome
}

# The seconds a member's check may take.
proc timed::budget {id} {
    return [jgu::env TIMED_LIMIT_S 60]
}

# The smallest k <= TIMED_KMAX for which a member is k-inductive under the given lemmas and
# the time of that step: {k time_s}, k "" when there is none, a step runs out of time or the
# member reads earlier cycles.
proc timed::find_depth {id lemmas} {
    variable history
    if {[dict get $history $id]} { return [list "" 0.0] }
    for {set k 1} {$k <= [jgu::env TIMED_KMAX 4]} {incr k} {
        lassign [timed::prove_member $id $lemmas [jgu::env TIMED_LIMIT_S 60] $k] status time
        if {$status eq "proven"} { return [list $k $time] }
        if {$status ne "cex"} { break }
    }
    return [list "" 0.0]
}

# Check the members of a node under its declared parents: record the induction depth of each
# and, as its base time, the time of that step or else of its own proof. Returns 1 when every
# member passes; 0 at the first one whose own proof does not end within the time limit, and
# the members after it are then not measured.
proc timed::measure_base {node} {
    variable members_of
    variable base
    variable depth
    variable limit_margin_s
    foreach id [dict get $members_of $node] {
        set lemmas [timed::assumed_lemmas $id [timed::declared $node]]
        lassign [timed::find_depth $id $lemmas] k time
        set status proven
        if {$k eq ""} {
            set limit [expr {[timed::budget $id] + $limit_margin_s}]
            lassign [timed::prove_member $id $lemmas $limit] status time
        }
        if {$status eq "cex"} { error "timed: $id has a counterexample under its declared parents" }
        dict set depth $id $k
        dict set base $id $time
        if {$status ne "proven" || $time > [timed::budget $id]} { return 0 }
    }
    return 1
}

# One check of a node under a set of toggles: {class time_s}, class pass, unknown or fail and
# time_s the summed time of the members checked (all of them when the class is pass). A member
# with an induction depth is checked by the step of that depth, any other by its own proof.
proc timed::check_node {node assumed} {
    variable members_of
    variable depth
    variable limit_margin_s
    set total 0.0
    foreach id [dict get $members_of $node] {
        set budget [timed::budget $id]
        set limit [expr {int(ceil($budget)) + $limit_margin_s}]
        lassign [timed::prove_member $id [timed::assumed_lemmas $id $assumed] $limit \
            [dict get $depth $id]] status time
        set total [expr {$total + $time}]
        if {$status eq "cex"} { return [list fail $total] }
        if {$status ne "proven" || $time > $budget} { return [list unknown $total] }
    }
    return [list pass $total]
}

# The check of minsup.tcl's search, on the node being searched.
proc jgu::minsup::run_check {mask} {
    variable checks
    set assumed [jgu::minsup::names $mask]
    lassign [timed::check_node $timed::node $assumed] class elapsed
    lappend checks [list $assumed $class $elapsed]
    return [expr {$class eq "pass"}]
}

# The toggles a node's declared proof rests on, directly or through other lemmas, sorted.
proc timed::ancestors {node} {
    set seen {}
    set pending [timed::declared $node]
    while {[llength $pending]} {
        set pending [lassign $pending toggle]
        if {$toggle in $seen} { continue }
        lappend seen $toggle
        lappend pending {*}[timed::declared $toggle]
    }
    return [lsort $seen]
}

# The toggles outside its declared parents that a node may assume in the given scope.
proc timed::pool {node declared scope} {
    variable members_of
    switch $scope {
        declared { set pool {} }
        ancestors { set pool [timed::ancestors $node] }
        rewire { set pool [dict keys $members_of] }
        default { error "timed: unknown scope $scope" }
    }
    set others {}
    foreach toggle [lsort $pool] {
        if {$toggle ne $node && $toggle ne "target" && $toggle ni $declared} { lappend others $toggle }
    }
    return $others
}

# The candidate toggles of a node (see the header) and the checks that chose them.
proc timed::candidates {node declared} {
    set checks {}
    set others [timed::pool $node $declared [jgu::env TIMED_SCOPE ancestors]]
    if {![llength $others]} { return [list $declared $checks] }
    set all [lsort [concat $declared $others]]
    lassign [timed::check_node $node $all] class elapsed
    lappend checks [list $all $class $elapsed]
    if {$class eq "pass"} { return [list $all $checks] }
    set kept $declared
    foreach toggle $others {
        set trial [lsort [concat $kept [list $toggle]]]
        lassign [timed::check_node $node $trial] class elapsed
        lappend checks [list $trial $class $elapsed]
        if {$class eq "pass"} { set kept $trial }
    }
    return [list $kept $checks]
}

# The minimal supports of the node being searched, as masks over its candidates, and whether
# the search ended before the check limit. The declared parents pass (they are the baseline),
# so the first support is a minimal subset of them; the rest is the search of minsup.tcl.
proc timed::supports {declared_mask max_checks} {
    set count [llength $jgu::minsup::toggles]
    set full [expr {(1 << $count) - 1}]
    set declared_bits [jgu::minsup::bits_of $count $declared_mask]
    set order [concat $declared_bits [jgu::minsup::bits_of $count [expr {$full & ~$declared_mask}]]]
    if {![jgu::minsup::passes $declared_mask]} { error "timed: $timed::node fails its own baseline" }
    set supports [list [jgu::minsup::shrink $declared_mask $order]]
    while {[set seed [jgu::minsup::next_seed $count $supports]] >= 0} {
        if {[llength $jgu::minsup::checks] >= $max_checks} { return [list $supports 0] }
        if {[jgu::minsup::passes $seed]} {
            lappend supports [jgu::minsup::shrink $seed $order]
        } else {
            jgu::minsup::grow $seed $order
        }
    }
    return [list $supports 1]
}

# Find the minimal supports of one node and record them. A node that does not pass under its
# declared parents keeps them, and only its members measured so far are recorded.
proc timed::search {node} {
    variable members_of
    variable base
    variable depth
    variable results
    set timed::node $node
    set declared [timed::declared $node]
    set settled [timed::measure_base $node]
    set candidates $declared
    set supports [list $declared]
    set checks {}
    set complete 1
    if {$settled} {
        lassign [timed::candidates $node $declared] candidates top_checks
        set jgu::minsup::toggles $candidates
        set jgu::minsup::passing {}
        set jgu::minsup::failing {}
        set jgu::minsup::checks {}
        lassign [timed::supports [jgu::minsup::mask_of $declared] [jgu::env TIMED_MAX_CHECKS 150]] \
            masks complete
        set supports {}
        foreach mask $masks { lappend supports [jgu::minsup::names $mask] }
        set checks [concat $top_checks $jgu::minsup::checks]
    }
    set members {}
    foreach id [dict get $members_of $node] {
        if {![dict exists $base $id]} { continue }
        lappend members [list $id [dict get $base $id] [timed::budget $id] [dict get $depth $id]]
    }
    lappend results [dict create node $node candidates $candidates declared $declared \
        supports $supports checks $checks members $members complete $complete settled $settled]
    puts "TIMED_NODE $node settled=$settled candidates=[llength $candidates]\
        supports=[llength $supports] checks=[llength $checks]"
    timed::write_results
}

# --- JSON ----------------------------------------------------------------------------

proc timed::json_result {result} {
    set checks {}
    foreach check [dict get $result checks] { lappend checks [jgu::minsup::json_check $check] }
    set members {}
    foreach entry [dict get $result members] {
        lassign $entry id time budget k
        lappend members "\{\"id\": [jgu::json_string $id], \"base_s\": $time, \"budget_s\": $budget,\
            \"k\": [expr {$k eq "" ? "null" : $k}]\}"
    }
    return "  \{\"node\": [jgu::json_string [dict get $result node]],\
        \"candidates\": [jgu::json_list [dict get $result candidates]],\
        \"declared\": [jgu::json_list [dict get $result declared]],\
        \"supports\": [jgu::minsup::json_lists [dict get $result supports]],\
        \"checks\": \[[join $checks {, }]\], \"members\": \[[join $members {, }]\],\
        \"complete\": [expr {[dict get $result complete] ? "true" : "false"}],\
        \"settled\": [expr {[dict get $result settled] ? "true" : "false"}]\}"
}

proc timed::json_proof {proof} {
    lassign $proof id lemmas status time wall limit k
    return "  \{\"id\": [jgu::json_string $id], \"lemmas\": [jgu::json_list $lemmas],\
        \"status\": [jgu::json_string $status], \"time_s\": $time, \"wall_s\": $wall,\
        \"limit_s\": $limit, \"k\": [expr {$k eq "" ? "null" : $k}]\}"
}

proc timed::write_results {} {
    variable results
    variable proofs
    set entries {}
    foreach result $results { lappend entries [timed::json_result $result] }
    set runs {}
    foreach proof $proofs { lappend runs [timed::json_proof $proof] }
    set out [open $::env(TIMED_OUT) w]
    puts $out "\{\"kmax\": [jgu::env TIMED_KMAX 4], \"limit_s\": [jgu::env TIMED_LIMIT_S 60],\
        \"scope\": [jgu::json_string [jgu::env TIMED_SCOPE ancestors]],\
        \"results\": \[\n[join $entries ",\n"]\n\],\n\"proofs\": \[\n[join $runs ",\n"]\n\]\}"
    close $out
}

# --- main ----------------------------------------------------------------------------

set timed_in [open $::env(CHECK_CERT)]
set timed_entries [lsearch -all -inline -not -regexp [split [read $timed_in] \n] {^\s*$}]
close $timed_in
set check_aux {}
if {[lindex $timed_entries 0 0] eq "aux"} {
    set check_aux [lmap name [lindex $timed_entries 0 1] {
        string cat [file dirname $::env(CHECK_CERT)] / $name
    }]
}
source $::env(CHECK_SETUP)
set_proven_directive false
set_prove_invariants_import off

timed::load $timed_entries [timed::parse_groups [jgu::env TIMED_GROUPS ""]] \
    [jgu::env TIMED_TARGET ""]
set timed_wanted [regexp -all -inline {[^\s,]+} [jgu::env TIMED_NODES ""]]
foreach timed_node [dict keys $timed::members_of] {
    if {![llength $timed_wanted] || $timed_node in $timed_wanted} { timed::search $timed_node }
}
timed::write_results
puts "TIMED_DONE"
exit -force
