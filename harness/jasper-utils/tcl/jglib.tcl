# jglib.tcl: helpers for JasperGold Tcl sessions (tested with Jasper 2024.06, Tcl 8.6).
#
# `jgu run` uploads this file and exports its path as JGU_LIB:
#     source $::env(JGU_LIB)
# Every machine-readable line starts with JGU_ so `jgu summary` can parse jg.log.
#
# Pitfalls these procs encode:
#   - Adding any assume/stopat clears proof results: declare lemmas, twins and rigid
#     constants before the first prove, and read statuses (jgu::snapshot) before adding more.
#   - Jasper's `clock` command shadows Tcl's: time with jgu::now_ms.
#   - set_proofgrid_max_jobs does not bind automatic engine mode: always name engines.
#   - set_proven_directive defaults to true, so properties proven in the same session
#     silently become assumptions; jgu::dag_init turns that off for honest per-node results.
#   - Undriven registers are free inputs on every cycle; jgu::rigid holds one constant.
#   - `info script` is empty under jg -tcl; locate files with jgu::script_dir.
#   - A comment line ending in a backslash continues onto the next line.
#
# Sourcing this file also starts the assume guard (see "assume guard" below): a run whose
# proofs rest on an added assumption that the run did not prove fails.

namespace eval jgu {
    variable records {}
    variable record_ids {}
    variable windows 0
}

proc jgu::env {name default} {
    if {[info exists ::env($name)] && $::env($name) ne ""} {
        return $::env($name)
    }
    return $default
}

proc jgu::now_ms {} {
    return [::tcl::clock::milliseconds]
}

# Absolute directory of the script jgu started ($JGU_TCL); `info script` is empty under jg -tcl.
proc jgu::script_dir {} {
    return [file dirname [file normalize [jgu::env JGU_TCL [info script]]]]
}

# Property name without the top task prefix "<embedded>::".
proc jgu::short {prop} {
    return [string map {<embedded>:: {}} $prop]
}

# One whitespace-free token for JGU_ lines ("-" when empty).
proc jgu::token {value} {
    set token [regsub -all {\s+} [string trim $value] _]
    if {$token eq ""} {
        return -
    }
    return $token
}

proc jgu::has_prefix {prefix name} {
    return [string equal -length [string length $prefix] $prefix $name]
}

# Cap proofgrid jobs (default $JGU_JOBS, else 2). Returns the cap.
proc jgu::caps {{jobs ""}} {
    if {$jobs eq ""} {
        set jobs [jgu::env JGU_JOBS 2]
    }
    set_proofgrid_max_jobs $jobs
    set_proofgrid_per_engine_max_jobs $jobs
    return $jobs
}

# Seconds as Jasper's time-limit syntax: 900 -> 900s; values with units pass through.
proc jgu::limit {seconds} {
    if {[string is integer -strict $seconds]} {
        return ${seconds}s
    }
    return $seconds
}

# Properties of one type (assert, assume, cover) whose short name matches a glob.
proc jgu::props {type {pattern *}} {
    set matching {}
    foreach prop [get_property_list -include [list type $type]] {
        if {[string match $pattern [jgu::short $prop]]} {
            lappend matching $prop
        }
    }
    return $matching
}

# One get_property_info field, or "" when Jasper has none for this property.
proc jgu::field {prop field} {
    if {[catch {get_property_info $prop -list $field} value]} {
        return ""
    }
    return $value
}

# assert or cover (or assume), as results.json expects.
proc jgu::kind {prop} {
    set type [jgu::field $prop type]
    if {$type ne ""} {
        return $type
    }
    foreach kind {assert cover assume} {
        if {[lsearch -exact [get_property_list -include [list type $kind]] $prop] >= 0} {
            return $kind
        }
    }
    return unknown
}

# The leading number of a Jasper time value such as "0.03 s", or "".
proc jgu::seconds {value} {
    if {[regexp {^\s*([0-9]+(\.[0-9]+)?)} $value -> number]} {
        return $number
    }
    return ""
}

# Prove props with the given engines and per-property limit in seconds;
# returns the elapsed wall seconds. Props proven in the same call may assume
# each other unless jgu::dag_init ran (set_proven_directive false).
proc jgu::prove {props engines limit_s} {
    set_engine_mode $engines
    set_prove_time_limit [jgu::limit $limit_s]
    set start [jgu::now_ms]
    ::prove -property $props
    return [format %.3f [expr {([jgu::now_ms] - $start) / 1000.0}]]
}

# One JGU_RESULT line per property.
proc jgu::report {tag props} {
    foreach prop $props {
        puts [format "JGU_RESULT tag=%s id=%s kind=%s status=%s engine=%s time_s=%s depth=%s" \
            [jgu::token $tag] [jgu::token [jgu::short $prop]] [jgu::kind $prop] \
            [jgu::token [get_status $prop]] [jgu::token [jgu::field $prop engine]] \
            [jgu::token [jgu::seconds [jgu::field $prop time]]] \
            [jgu::token [jgu::field $prop min_length]]]
    }
}

# Dict of short name -> status; take it before any change that clears results.
proc jgu::snapshot {props} {
    set statuses [dict create]
    foreach prop $props {
        dict set statuses [jgu::short $prop] [get_status $prop]
    }
    return $statuses
}

# Add one results.json entry. Each id may be recorded once.
proc jgu::record {id kind status engine assumed {time_s ""}} {
    variable records
    variable record_ids
    if {[lsearch -exact $record_ids $id] >= 0} {
        error "jgu::record: $id already recorded"
    }
    lappend record_ids $id
    lappend records [dict create id $id kind $kind status $status engine $engine \
        assumed $assumed time_s $time_s]
}

# Record a property's current status. engine is used when Jasper names no solving engine;
# assumed lists the ledger ids (lemmas and premises) that were enabled as assumptions.
proc jgu::record_prop {prop engine assumed {id ""}} {
    if {$id eq ""} {
        set id [jgu::short $prop]
    }
    set solver [jgu::field $prop engine]
    if {$solver eq ""} {
        set solver $engine
    }
    jgu::record $id [jgu::kind $prop] [get_status $prop] $solver $assumed \
        [jgu::seconds [jgu::field $prop time]]
}

proc jgu::json_string {text} {
    set escaped [string map {\\ \\\\ \" \\\" \n \\n \r \\r \t \\t} $text]
    return "\"[regsub -all {[\x00-\x1f]} $escaped {}]\""
}

proc jgu::json_list {items} {
    set strings {}
    foreach item $items {
        lappend strings [jgu::json_string $item]
    }
    return "\[[join $strings {, }]\]"
}

proc jgu::json_record {record} {
    set fields {}
    foreach key {id kind status engine} {
        lappend fields "[jgu::json_string $key]: [jgu::json_string [dict get $record $key]]"
    }
    lappend fields "\"assumed\": [jgu::json_list [dict get $record assumed]]"
    set time_s [dict get $record time_s]
    if {[string is double -strict $time_s]} {
        lappend fields "\"time_s\": $time_s"
    }
    return "\{[join $fields {, }]\}"
}

# The recorded entries as the results.json document that accelerate-sva-proofs reads.
proc jgu::results_json {} {
    variable records
    set entries {}
    foreach record $records {
        lappend entries "    [jgu::json_record $record]"
    }
    return "\{\"properties\": \[\n[join $entries ",\n"]\n\]\}\n"
}

proc jgu::write_results {{path results.json}} {
    set out [open $path w]
    puts -nonewline $out [jgu::results_json]
    close $out
    puts "JGU_RESULTS path=$path"
    return $path
}

# --- assume-guarantee DAG replay -------------------------------------------------

# No hidden lemmas: proven properties and engine invariants are not reused.
proc jgu::dag_init {} {
    set_proven_directive false
    set_prove_invariants_import off
}

proc jgu::twin {id} {
    return ${id}__twin
}

# Declare lemma id as an assert plus a disabled assume twin of the same expression.
# Declare every lemma before the first prove.
proc jgu::lemma {id expr} {
    assert -name $id $expr
    assume -name [jgu::twin $id] $expr
    assume -disable [jgu::twin $id]
    return $id
}

# Prove one node assuming only the twins of its dependency lemmas, record it, and
# disable the twins again. premises: ids of always-on assumptions to list as assumed.
# Returns the status.
proc jgu::prove_node {prop deps engine limit_s {id ""} {premises {}}} {
    foreach dep $deps {
        assume -enable [jgu::twin $dep]
    }
    jgu::prove [list $prop] [list $engine] $limit_s
    jgu::record_prop $prop $engine [concat $deps $premises] $id
    jgu::report node [list $prop]
    set status [get_status $prop]
    foreach dep $deps {
        assume -disable [jgu::twin $dep]
    }
    return $status
}

# --- environment helpers ---------------------------------------------------------

# Hold sig at one free value from the first checked cycle on. With cut=1 the signal
# is first cut (stopat), for driven signals. Returns the assumption name.
proc jgu::rigid {sig {cut 0}} {
    if {$cut} {
        stopat $sig
    }
    set name jgu_rigid_[regsub -all {[^A-Za-z0-9_]} $sig _]
    assume -name $name "##1 \$stable($sig)"
    return $name
}

# The automatically created precondition covers (<assert>:precondition*) of props.
proc jgu::precondition_covers {props} {
    set covers {}
    set all [get_property_list -include {type cover}]
    foreach prop $props {
        set prefix [jgu::short $prop]:precondition
        foreach cover $all {
            if {[jgu::has_prefix $prefix [jgu::short $cover]]} {
                lappend covers $cover
            }
        }
    }
    return $covers
}

# --- traces ------------------------------------------------------------------------

# Open the counterexample (assert) or witness (cover) of prop in a new batch window.
proc jgu::open_trace {prop} {
    variable windows
    set window jgu_trace[incr windows]
    if {[jgu::kind $prop] eq "cover"} {
        visualize -cover -property $prop -new_window $window -batch -silent
    } else {
        visualize -violation -property $prop -new_window $window -batch -silent
    }
    return $window
}

# Tab-separated table of signals per cycle (Jasper numbers trace cycles from 1) of prop's trace, written to path
# (or printed as JGU_TRACE lines when path is ""). Returns the trace length.
proc jgu::trace_table {prop signals {path ""}} {
    set window [jgu::open_trace $prop]
    set length [visualize -get_length -window $window]
    set rows [list [join [concat cycle $signals] \t]]
    for {set cycle 1} {$cycle <= $length} {incr cycle} {
        set row [list $cycle]
        foreach signal $signals {
            if {[catch {visualize -get_value $signal $cycle -radix hex -window $window} value]} {
                set value ?
            }
            lappend row $value
        }
        lappend rows [join $row \t]
    }
    if {$path eq ""} {
        foreach row $rows {
            puts "JGU_TRACE [jgu::short $prop]\t$row"
        }
    } else {
        set out [open $path w]
        puts $out [join $rows \n]
        close $out
    }
    return $length
}

# Save prop's trace as VCD (read it with `jgu vcd`).
proc jgu::save_vcd {prop path} {
    set window [jgu::open_trace $prop]
    visualize -save -vcd $path -window $window -force
    return $path
}

# --- assume guard ------------------------------------------------------------------
#
# A proof counts only when each assumption it used belongs to the benchmark or was proven
# in the same session. The guard watches every prove and writes its verdict when the
# script exits; `jgu run` then fails the run (exit 65) and results.json becomes
# results.rejected.json.
#
# An assumption belongs to the benchmark when
#   - it is written in the analyzed HDL, or
#   - it existed when the benchmark's setup script called jgu::setup_done.
# Any other assumption is "added". An added assumption is proven when an assert with the
# same expression (jgu::lemma twins) or its source assert (assume -from_assert) reached
# `proven` after the same elaboration, itself using only benchmark or proven assumptions.
#
# Only proofs depend on assumptions: `proven` asserts and `unreachable` covers.
# Counterexamples and covered covers found under added assumptions are real traces of the
# benchmark, so they never fail a run.
#
# Limits: the guard reads assume properties only. It does not judge stopats, abstractions,
# a changed reset or clock, or edited HDL files.

namespace eval jgu::guard {
    if {![info exists started]} {
        variable started 0
        variable closed 0
        variable setup_done 0
        variable proved 0
        variable setup_keys [dict create]
        variable attributed [dict create]
        variable proofs {}
        variable unproved [dict create]
    }
    variable verdict_file assume_guard.txt
    variable results_file results.json
    variable rejected_file results.rejected.json
    variable converted_suffix :assume
}

proc jgu::guard::normal {expr} {
    return [join [regexp -all -inline {\S+} $expr] " "]
}

# What must be proven to justify assumption prop: its source assert for a converted
# assumption (assume -from_assert names it <assert>:assume), else an assert with the same
# expression.
proc jgu::guard::assume_key {prop info} {
    variable converted_suffix
    set name [dict get $info name]
    if {[dict get $info converted] && [string match *$converted_suffix $name]} {
        return [list name [string range $name 0 end-[string length $converted_suffix]]]
    }
    return [list expr [normal [dict get $info expression]]]
}

# The keys a proven assert justifies: its own name and its expression.
proc jgu::guard::assert_keys {info} {
    return [list [list name [dict get $info name]] \
        [list expr [normal [dict get $info expression]]]]
}

proc jgu::guard::from_hdl {info} {
    return [expr {![dict get $info tcl] && ![dict get $info converted]}]
}

# The assumptions of task that were created by Tcl commands, as a list of
# {name key enabled} dicts.
proc jgu::guard::tcl_assumes {task} {
    set assumes {}
    foreach prop [get_property_list -task $task -include {type assume}] {
        set info [get_property_info $prop]
        if {[from_hdl $info]} {
            continue
        }
        lappend assumes [dict create name [jgu::short $prop] key [assume_key $prop $info] \
            enabled [expr {![dict get $info disabled]}]]
    }
    return $assumes
}

# The enabled assumptions of task that do not belong to the benchmark.
proc jgu::guard::added_assumes {task} {
    variable setup_keys
    set added {}
    foreach assume [tcl_assumes $task] {
        if {[dict get $assume enabled] && ![dict exists $setup_keys [dict get $assume key]]} {
            lappend added $assume
        }
    }
    return $added
}

proc jgu::guard::proof_results {task} {
    return [get_property_list -task $task \
        -include {type {assert cover} status {proven unreachable}}]
}

# Record the proof results that appeared since the last call, with the added assumptions
# enabled in their task.
proc jgu::guard::observe {} {
    variable attributed
    variable proofs
    set current [dict create]
    foreach task [task -list] {
        set fresh {}
        set established {}
        foreach prop [proof_results $task] {
            dict set current $prop 1
            if {[dict exists $attributed $prop]} {
                continue
            }
            lappend fresh [jgu::short $prop]
            set info [get_property_info $prop]
            if {[dict get $info type] eq "assert"} {
                lappend established {*}[assert_keys $info]
            }
        }
        if {[llength $fresh]} {
            lappend proofs [dict create props $fresh established $established \
                assumed [added_assumes $task]]
        }
    }
    set attributed $current
}

# The assumptions of one recorded proof whose key is not justified.
proc jgu::guard::unjustified {proof justified} {
    set missing {}
    foreach assume [dict get $proof assumed] {
        if {![dict exists $justified [dict get $assume key]]} {
            lappend missing $assume
        }
    }
    return $missing
}

# The keys justified by the recorded proofs: the least set that holds the keys of every
# proof whose own added assumptions are all in the set. Circular proofs justify nothing.
proc jgu::guard::justified_keys {proofs} {
    set justified [dict create]
    set grew 1
    while {$grew} {
        set grew 0
        foreach proof $proofs {
            if {[llength [unjustified $proof $justified]]} {
                continue
            }
            foreach key [dict get $proof established] {
                if {![dict exists $justified $key]} {
                    dict set justified $key 1
                    set grew 1
                }
            }
        }
    }
    return $justified
}

# Judge the proofs recorded since the last elaboration and forget them: add each
# unproved assumption to `unproved` as name -> {expr <text> props <proof results using it>}.
proc jgu::guard::settle {} {
    variable proofs
    variable unproved
    set justified [justified_keys $proofs]
    foreach proof $proofs {
        foreach assume [unjustified $proof $justified] {
            set name [dict get $assume name]
            dict set unproved $name expr [lindex [dict get $assume key] 1]
            dict set unproved $name props [lsort -unique [concat \
                [expr {[dict exists $unproved $name props] ? [dict get $unproved $name props] : {}}] \
                [dict get $proof props]]]
        }
    }
    set proofs {}
}

proc jgu::guard::verdict_lines {} {
    variable unproved
    set status [expr {[dict size $unproved] ? "fail" : "pass"}]
    set lines [list "JGU_ASSUME_GUARD status=$status unproved=[dict size $unproved]"]
    dict for {name entry} $unproved {
        set proofs {}
        foreach prop [dict get $entry props] {
            lappend proofs [jgu::token $prop]
        }
        lappend lines "JGU_ASSUME_UNPROVED name=[jgu::token $name] proofs=[join $proofs ,]"
        lappend lines "JGU_ASSUME_EXPR name=[jgu::token $name] [dict get $entry expr]"
    }
    return $lines
}

# Write the verdict to assume_guard.txt and the log. On a failed verdict results.json is
# renamed, so no ledger can cite it.
proc jgu::guard::conclude {} {
    variable closed
    variable unproved
    variable verdict_file
    variable results_file
    variable rejected_file
    if {$closed} {
        return
    }
    set closed 1
    observe
    settle
    set lines [verdict_lines]
    set out [open $verdict_file w]
    puts $out [join $lines \n]
    close $out
    puts [join $lines \n]
    if {[dict size $unproved] && [file exists $results_file]} {
        file rename -force $results_file $rejected_file
    }
}

proc jgu::guard::on_prove_enter {args} {
    variable proved
    set proved 1
    observe
}

proc jgu::guard::on_prove_leave {args} {
    observe
}

# Elaboration deletes every property, so proofs made before it justify nothing after it.
proc jgu::guard::on_elaborate {args} {
    variable setup_done
    variable proved
    variable attributed
    settle
    set setup_done 0
    set proved 0
    set attributed [dict create]
}

proc jgu::guard::on_exit {args} {
    if {[catch {jgu::guard::conclude} message]} {
        puts "JGU_ASSUME_GUARD status=error message=[jgu::token $message]"
    }
}

# Watch prove, elaborate and exit. Does nothing outside Jasper or when already started.
proc jgu::guard::start {} {
    variable started
    if {$started || [info commands ::prove] eq "" || [info commands ::elaborate] eq ""} {
        return
    }
    set started 1
    ::trace add execution ::prove enter ::jgu::guard::on_prove_enter
    ::trace add execution ::prove leave ::jgu::guard::on_prove_leave
    ::trace add execution ::elaborate leave ::jgu::guard::on_elaborate
    ::trace add execution ::exit enter ::jgu::guard::on_exit
}

# Declare the benchmark's setup complete: the assumptions that exist now (rigid constants
# and other premises added by the setup script) belong to the benchmark. Call it once per
# elaboration, at the end of the setup script and before any prove; it is an error after a
# prove or a second time. Prints one JGU_ASSUME_SETUP line per assumption and returns
# their names.
#     source $harness/setup.tcl   ;# analyze, elaborate, clock, reset, premises, jgu::setup_done
proc jgu::setup_done {} {
    variable guard::setup_done
    variable guard::proved
    variable guard::setup_keys
    if {$setup_done} {
        error "jgu::setup_done: the setup of this elaboration is already complete"
    }
    if {$proved} {
        error "jgu::setup_done: call it before the first prove"
    }
    set setup_done 1
    set names {}
    foreach task [task -list] {
        foreach assume [jgu::guard::tcl_assumes $task] {
            dict set setup_keys [dict get $assume key] 1
            lappend names [dict get $assume name]
            puts "JGU_ASSUME_SETUP name=[jgu::token [dict get $assume name]]"
        }
    }
    return $names
}

jgu::guard::start

# Write results.json when anything was recorded, then leave Jasper.
proc jgu::finish {{path results.json}} {
    variable records
    if {[llength $records]} {
        jgu::write_results $path
    }
    puts "JGU_DONE"
    exit -force
}
