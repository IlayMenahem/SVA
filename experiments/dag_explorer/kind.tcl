# kind.tcl: overlay appended to jglib.tcl so that an UNCHANGED DAG replay script measures,
# for every assert node P and every subset S of P's enabled dependency lemmas, the smallest k
# for which P is k-inductive under S, instead of proving P.
#
# k-induction step check (validated in jasper-k-induction-check): after the script's own setup,
# `abstract -init_value *` frees every flop, the twins of S are enabled, P is assumed on its
# first k cycles (`assume -from_assert P -bound k`), the trace length is limited to k+1 and P
# is proved with bounded engines. Pass = proven, or undetermined with min_length >= k+2;
# cex = fail; anything else (a timeout) = unknown.
#
# Environment (all optional):
#   KIND_KMAX       largest k tried (default 10)
#   KIND_LIMIT_S    time limit of one check in seconds (default 60)
#   KIND_K_LIST     e.g. "7 8": check exactly these k, no early stop, no implied results
#   KIND_NODES      ledger ids (or script names) restricting the sweep, space or comma separated
#   KIND_ASSUMED    one subset of toggles to check ("none" is the empty subset)
#   KIND_GROUPS     "gid=regex ..." dependencies matching regex toggle together as gid
#   KIND_ENGINES    engines of a check (default "Ht Bm")
# Output: kind-results.json in the run directory and in out/ (jgu fetch copies out/).

namespace eval jgu::kind {
    variable results {}
    variable ids [dict create]
    variable twin_on [dict create]
    variable freed 0
    variable twin_suffix __twin
}

# The sweep adds assumptions of its own (the induction hypothesis) and proves nothing, so the
# assume guard of jglib is switched off before the commands it traces are wrapped.
if {[namespace exists ::jgu::guard]} {
    foreach {jgu_kind_command jgu_kind_op jgu_kind_handler} {
        prove enter on_prove_enter prove leave on_prove_leave
        elaborate leave on_elaborate exit enter on_exit
    } {
        catch {::trace remove execution ::$jgu_kind_command $jgu_kind_op \
            ::jgu::guard::$jgu_kind_handler}
    }
    unset jgu_kind_command jgu_kind_op jgu_kind_handler
    proc jgu::setup_done {} {}
}

# Wrap the Jasper commands whose side effects the sweep must follow.
foreach jgu_kind_command {assume elaborate} {
    if {[info commands ::jgu::kind::real_$jgu_kind_command] eq ""} {
        rename ::$jgu_kind_command ::jgu::kind::real_$jgu_kind_command
    }
}
unset jgu_kind_command

# Records which dependency twins are enabled.
proc assume {args} {
    jgu::kind::track_twins {*}$args
    return [::jgu::kind::real_assume {*}$args]
}

# A new elaboration discards the freed initial state and every lemma twin.
proc elaborate {args} {
    set jgu::kind::freed 0
    set jgu::kind::twin_on [dict create]
    return [::jgu::kind::real_elaborate {*}$args]
}

# Update twin_on from the arguments of an assume call (-name creates enabled twins).
proc jgu::kind::track_twins {args} {
    variable twin_on
    variable twin_suffix
    foreach {flag name} $args {
        if {[string match *$twin_suffix $name] && $flag in {-name -enable -disable}} {
            dict set twin_on $name [expr {$flag ne "-disable"}]
        }
    }
}

# Ids of the dependency lemmas whose twins are enabled now.
proc jgu::kind::enabled_deps {} {
    variable twin_on
    variable twin_suffix
    set deps {}
    dict for {twin on} $twin_on {
        if {$on} {
            lappend deps [string range $twin 0 end-[string length $twin_suffix]]
        }
    }
    return [lsort $deps]
}

# "gid=regex gid2=regex2" -> {gid regex gid2 regex2}.
proc jgu::kind::parse_groups {text} {
    set groups [dict create]
    foreach entry [regexp -all -inline {\S+} $text] {
        set cut [string first = $entry]
        dict set groups [string range $entry 0 $cut-1] [string range $entry $cut+1 end]
    }
    return $groups
}

# Dict toggle -> member dependency ids; a dependency matching a group regex joins that group.
proc jgu::kind::toggle_map {deps groups} {
    set toggles [dict create]
    foreach dep $deps {
        set toggle $dep
        dict for {group pattern} $groups {
            if {[regexp -- $pattern $dep]} {
                set toggle $group
                break
            }
        }
        dict lappend toggles $toggle $dep
    }
    return $toggles
}

# Every subset of toggles, by increasing size, then in bitmask order.
proc jgu::kind::subsets {toggles} {
    set count [llength $toggles]
    set masks {}
    for {set mask 0} {$mask < (1 << $count)} {incr mask} {
        set members {}
        for {set bit 0} {$bit < $count} {incr bit} {
            if {$mask & (1 << $bit)} {
                lappend members [lindex $toggles $bit]
            }
        }
        lappend masks [list [llength $members] $mask $members]
    }
    set ordered {}
    foreach entry [lsort -integer -index 0 [lsort -integer -index 1 $masks]] {
        lappend ordered [lindex $entry 2]
    }
    return $ordered
}

# True when subset contains every toggle of some member of known.
proc jgu::kind::covers_known {subset known} {
    foreach smaller $known {
        set missing 0
        foreach toggle $smaller {
            if {$toggle ni $subset} {
                set missing 1
                break
            }
        }
        if {!$missing} {
            return 1
        }
    }
    return 0
}

# pass, cex or unknown for a finished check at depth k.
proc jgu::kind::classify {status min_length k} {
    if {$status eq "proven"} {
        return pass
    }
    if {$status eq "cex"} {
        return cex
    }
    if {$status eq "undetermined" && [string is integer -strict $min_length]
            && $min_length >= $k + 2} {
        return pass
    }
    return unknown
}

proc jgu::kind::split_names {text} {
    return [split [string map {, { }} $text] { }]
}

# The k values of a sweep: KIND_K_LIST, else 1..KIND_KMAX.
proc jgu::kind::k_values {} {
    set listed [jgu::env KIND_K_LIST ""]
    if {$listed ne ""} {
        return $listed
    }
    set values {}
    for {set k 1} {$k <= [jgu::env KIND_KMAX 10]} {incr k} {
        lappend values $k
    }
    return $values
}

# Free every flop once per elaboration, so that the first of the k+1 states is arbitrary.
proc jgu::kind::free_init {} {
    variable freed
    if {$freed} {
        return
    }
    ::abstract -init_value *
    set freed 1
    set freed_count ?
    set flop_count ?
    catch {set freed_count [llength [::abstract -init_value -list -silent]]}
    catch {set flop_count [llength [get_design_info -list flop]]}
    puts "JGU_KIND_INIT freed=$freed_count flops=$flop_count"
}

# Enable exactly the twins of one subset; every other dependency twin is disabled.
proc jgu::kind::select_twins {all_deps members} {
    foreach dep $all_deps {
        set flag [expr {$dep in $members ? "-enable" : "-disable"}]
        ::jgu::kind::real_assume $flag [jgu::twin $dep]
    }
}

# One step-case check of prop at depth k: {class time_s}.
proc jgu::kind::check_k {prop k engines limit_s} {
    set assumption [::jgu::kind::real_assume -from_assert $prop -bound $k]
    set_max_trace_length [expr {$k + 1}]
    set_engine_mode $engines
    set_prove_time_limit [jgu::limit $limit_s]
    set start [jgu::now_ms]
    ::prove -property [list $prop]
    set elapsed [format %.3f [expr {([jgu::now_ms] - $start) / 1000.0}]]
    set class [jgu::kind::classify [get_status $prop] [jgu::field $prop min_length] $k]
    ::jgu::kind::real_assume -remove $assumption
    return [list $class $elapsed]
}

# The smallest passing k of one (prop, subset): {k checks}, k = "" when none passed.
proc jgu::kind::find_k {prop engines limit_s} {
    set ks [jgu::kind::k_values]
    set early_stop [expr {[jgu::env KIND_K_LIST ""] eq ""}]
    set found ""
    set checks {}
    foreach k $ks {
        lassign [jgu::kind::check_k $prop $k $engines $limit_s] class elapsed
        lappend checks [list $k $class $elapsed]
        if {$class eq "pass" && $found eq ""} {
            set found $k
        }
        if {$early_stop && ($class eq "pass" || $class eq "unknown")} {
            break
        }
    }
    return [list $found $checks]
}

proc jgu::kind::add_result {prop toggles subset k source checks} {
    variable results
    lappend results [dict create prop $prop toggles $toggles assumed $subset k $k \
        source $source checks $checks]
    puts "JGU_KIND prop=[jgu::token [jgu::short $prop]] assumed=[jgu::token [join $subset ,]]\
        k=[jgu::token $k] source=$source"
}

# True when KIND_NODES (if set) selects this prop, by its ledger id, name or last name component.
proc jgu::kind::selected {prop} {
    variable ids
    set wanted [jgu::kind::split_names [jgu::env KIND_NODES ""]]
    if {![llength $wanted]} {
        return 1
    }
    set name [jgu::short $prop]
    set candidates [list $name [lindex [split $name .] end]]
    if {[dict exists $ids $prop]} {
        lappend candidates [dict get $ids $prop]
    }
    foreach candidate $candidates {
        if {$candidate in $wanted} {
            return 1
        }
    }
    return 0
}

# The subsets to measure: all of them, or only KIND_ASSUMED.
proc jgu::kind::wanted_subsets {toggles} {
    set restriction [jgu::env KIND_ASSUMED ""]
    if {$restriction eq ""} {
        return [jgu::kind::subsets $toggles]
    }
    set one [lsort [expr {$restriction eq "none" ? {} : [jgu::kind::split_names $restriction]}]]
    foreach toggle $one {
        if {$toggle ni $toggles} {
            puts "JGU_KIND_WARN KIND_ASSUMED toggle $toggle is not a dependency of [llength $toggles]-toggle node"
            return {}
        }
    }
    return [list $one]
}

# Measure k for every subset of the dependency toggles of one assert.
proc jgu::kind::sweep {prop} {
    if {![jgu::kind::selected $prop]} {
        return
    }
    set deps [jgu::kind::enabled_deps]
    set toggle_members [jgu::kind::toggle_map $deps \
        [jgu::kind::parse_groups [jgu::env KIND_GROUPS ""]]]
    set toggles [lsort [dict keys $toggle_members]]
    set engines [jgu::env KIND_ENGINES "Ht Bm"]
    set limit_s [jgu::env KIND_LIMIT_S 60]
    set prune [expr {[jgu::env KIND_K_LIST ""] eq "" && [jgu::env KIND_ASSUMED ""] eq ""}]
    jgu::kind::free_init
    set inductive {}
    foreach subset [jgu::kind::wanted_subsets $toggles] {
        if {$prune && [jgu::kind::covers_known $subset $inductive]} {
            jgu::kind::add_result $prop $toggles $subset 1 implied {}
            continue
        }
        set members {}
        foreach toggle $subset {
            lappend members {*}[dict get $toggle_members $toggle]
        }
        jgu::kind::select_twins $deps $members
        lassign [jgu::kind::find_k $prop $engines $limit_s] k checks
        jgu::kind::add_result $prop $toggles $subset $k measured $checks
        if {$k eq "1"} {
            lappend inductive $subset
        }
    }
    jgu::kind::select_twins $deps $deps
    jgu::kind::write_results
}

# --- JSON ----------------------------------------------------------------------------

proc jgu::kind::json_check {check} {
    lassign $check k class elapsed
    return "\{\"k\": $k, \"status\": [jgu::json_string $class], \"time_s\": $elapsed\}"
}

proc jgu::kind::json_result {result} {
    variable ids
    set prop [dict get $result prop]
    set node [expr {[dict exists $ids $prop] ? [dict get $ids $prop] : [jgu::short $prop]}]
    set k [dict get $result k]
    set checks {}
    foreach check [dict get $result checks] {
        lappend checks [jgu::kind::json_check $check]
    }
    return "    \{\"node\": [jgu::json_string $node], \"toggles\": [jgu::json_list [dict get $result toggles]],\
        \"assumed\": [jgu::json_list [dict get $result assumed]],\
        \"k\": [expr {$k eq "" ? "null" : $k}], \"source\": [jgu::json_string [dict get $result source]],\
        \"checks\": \[[join $checks {, }]\]\}"
}

proc jgu::kind::results_json {} {
    variable results
    set entries {}
    foreach result $results {
        lappend entries [jgu::kind::json_result $result]
    }
    return "\{\"kmax\": [jgu::env KIND_KMAX 10], \"limit_s\": [jgu::env KIND_LIMIT_S 60],\
        \"results\": \[\n[join $entries ",\n"]\n\]\}\n"
}

# kind-results.json in the run directory, plus a copy in out/ (the part jgu fetch packs).
proc jgu::kind::write_results {} {
    set text [jgu::kind::results_json]
    set paths kind-results.json
    if {[file isdirectory out]} {
        lappend paths out/kind-results.json
    }
    foreach path $paths {
        set channel [open $path w]
        puts -nonewline $channel $text
        close $channel
    }
}

# --- overridden jglib procs --------------------------------------------------------

# Sweep every assert in props (covers are skipped); engines and limit_s are ignored.
proc jgu::prove {props engines limit_s} {
    set start [jgu::now_ms]
    foreach prop $props {
        if {[jgu::kind $prop] eq "assert"} {
            jgu::kind::sweep $prop
        }
    }
    return [format %.3f [expr {([jgu::now_ms] - $start) / 1000.0}]]
}

# Remember the ledger id of a node; nothing is recorded in results.json.
proc jgu::record_prop {prop engine assumed {id ""}} {
    if {$id ne ""} {
        dict set jgu::kind::ids $prop $id
    }
}

proc jgu::prove_node {prop deps engine limit_s {id ""} {premises {}}} {
    if {$id ne ""} {
        dict set jgu::kind::ids $prop $id
    }
    foreach dep $deps {
        assume -enable [jgu::twin $dep]
    }
    jgu::prove [list $prop] [list $engine] $limit_s
    foreach dep $deps {
        assume -disable [jgu::twin $dep]
    }
    return kind
}

proc jgu::finish {{path results.json}} {
    jgu::kind::write_results
    puts "JGU_DONE"
    exit -force
}
