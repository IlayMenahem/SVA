# minsup.tcl: overlay loaded after kind.tcl. For every assert node P of an UNCHANGED DAG replay
# script it finds all minimal supports of P: the minimal sets S of lemmas such that P is
# 1-inductive when the twins of S are assumed (the k = 1 step check of kind.tcl).
#
# Candidates are all declared lemmas except P itself and the members of P's own group, so a
# support may use lemmas that P does not depend on in the script. With KIND_GROUPS a lemma
# family is one candidate (a toggle) whose members are enabled together.
#
# Search (MARCO on the monotone predicate "P is 1-inductive under S"): take an unexplored seed,
# shrink it to a minimal support when it passes or grow it to a maximal failing set when it
# fails, until every subset is explored. A set is explored when it contains a minimal support or
# lies inside a known failing set, and no check is run for a set whose answer follows from an
# earlier one. An unexplored set misses a toggle of every minimal support found so far, so the
# seeds are the full set minus one toggle per support. A timed-out check counts as failing and
# is reported as unknown.
#
# Before the search, a few probes use the dependencies D that the script declares for P:
#   - D empty: the empty set. When it passes, P is inductive alone (1 check in total).
#   - D not empty: the full candidate set, the full set minus each member of D, and then the set
#     N of the members whose removal failed. When N passes it is the only minimal support and
#     the search ends without another check (at most |D| + 2 checks in total, whatever the
#     number of candidates).
#
# Environment: KIND_LIMIT_S, KIND_NODES, KIND_GROUPS and KIND_ENGINES as in kind.tcl.
# Output: minsup-results.json in the run directory and in out/ (jgu fetch copies out/).

namespace eval jgu::minsup {
    variable results {}
    variable max_candidates 64
    variable step_depth 1

    # State of the node being searched. Sets of toggles are bit masks over `toggles`.
    variable prop ""
    variable toggles {}
    variable toggle_members [dict create]
    variable lemmas {}
    variable passing {}
    variable failing {}
    variable checks {}
}

# Ids of every lemma that has a twin, sorted.
proc jgu::minsup::lemma_ids {} {
    variable ::jgu::kind::twin_on
    variable ::jgu::kind::twin_suffix
    set ids {}
    foreach twin [dict keys $twin_on] {
        lappend ids [string range $twin 0 end-[string length $twin_suffix]]
    }
    return [lsort $ids]
}

# The toggle a lemma id belongs to: its group, or the id itself.
proc jgu::minsup::toggle_of {id groups} {
    dict for {group pattern} $groups {
        if {[regexp -- $pattern $id]} {
            return $group
        }
    }
    return $id
}

# Sorted toggles of a list of lemma ids.
proc jgu::minsup::toggles_of {ids groups} {
    set toggles {}
    foreach id $ids {
        lappend toggles [jgu::minsup::toggle_of $id $groups]
    }
    return [lsort -unique $toggles]
}

# Names of the toggles in a mask.
proc jgu::minsup::names {mask} {
    variable toggles
    set names {}
    set bit 1
    foreach toggle $toggles {
        if {$mask & $bit} {
            lappend names $toggle
        }
        set bit [expr {$bit << 1}]
    }
    return $names
}

# Mask of a list of toggle names; names that are not candidates are ignored.
proc jgu::minsup::mask_of {names} {
    variable toggles
    set mask 0
    foreach name $names {
        set index [lsearch -exact $toggles $name]
        if {$index >= 0} {
            set mask [expr {$mask | (1 << $index)}]
        }
    }
    return $mask
}

# True when mask contains some member of sets.
proc jgu::minsup::contains_one_of {mask sets} {
    foreach subset $sets {
        if {($mask & $subset) == $subset} {
            return 1
        }
    }
    return 0
}

# True when mask lies inside some member of sets.
proc jgu::minsup::inside_one_of {mask sets} {
    foreach superset $sets {
        if {($mask & $superset) == $mask} {
            return 1
        }
    }
    return 0
}

# Run the k = 1 step check of the current node under the toggles of mask: 1 when it passes.
proc jgu::minsup::run_check {mask} {
    variable prop
    variable toggle_members
    variable lemmas
    variable checks
    variable step_depth
    set assumed [jgu::minsup::names $mask]
    set members {}
    foreach toggle $assumed {
        lappend members {*}[dict get $toggle_members $toggle]
    }
    jgu::kind::select_twins $lemmas $members
    lassign [jgu::kind::check_k $prop $step_depth [jgu::env KIND_ENGINES "Ht Bm"] \
        [jgu::env KIND_LIMIT_S 60]] class elapsed
    lappend checks [list $assumed $class $elapsed]
    return [expr {$class eq "pass"}]
}

# Whether the current node is 1-inductive under mask, from earlier answers when they decide it.
proc jgu::minsup::passes {mask} {
    variable passing
    variable failing
    if {[jgu::minsup::contains_one_of $mask $passing]} {
        return 1
    }
    if {[jgu::minsup::inside_one_of $mask $failing]} {
        return 0
    }
    if {[jgu::minsup::run_check $mask]} {
        lappend passing $mask
        return 1
    }
    lappend failing $mask
    return 0
}

# A minimal passing subset of the passing set mask; bits are tried for deletion in order.
proc jgu::minsup::shrink {mask order} {
    foreach bit $order {
        if {($mask & $bit) && [jgu::minsup::passes [expr {$mask & ~$bit}]]} {
            set mask [expr {$mask & ~$bit}]
        }
    }
    return $mask
}

# A maximal failing superset of the failing set mask.
proc jgu::minsup::grow {mask order} {
    foreach bit $order {
        if {!($mask & $bit) && ![jgu::minsup::passes [expr {$mask | $bit}]]} {
            set mask [expr {$mask | $bit}]
        }
    }
    return $mask
}

# A set that neither contains a known minimal support nor lies inside a known failing set;
# -1 when every set is explored. The seeds tried are the full set minus one toggle of each
# support: every other unexplored set lies inside one of them.
proc jgu::minsup::next_seed {count supports} {
    variable failing
    set full [expr {(1 << $count) - 1}]
    set removals [list 0]
    foreach support $supports {
        set extended {}
        foreach removed $removals {
            if {$removed & $support} {
                lappend extended $removed
                continue
            }
            foreach bit [jgu::minsup::bits_of $count $support] {
                lappend extended [expr {$removed | $bit}]
            }
        }
        set removals [lsort -unique $extended]
    }
    foreach removed $removals {
        set seed [expr {$full & ~$removed}]
        if {![jgu::minsup::inside_one_of $seed $failing]} {
            return $seed
        }
    }
    return -1
}

# The single-bit masks of the toggles in mask, lowest first.
proc jgu::minsup::bits_of {count mask} {
    set bits {}
    for {set index 0} {$index < $count} {incr index} {
        set bit [expr {1 << $index}]
        if {$mask & $bit} {
            lappend bits $bit
        }
    }
    return $bits
}

# Checks that settle the common cases early (see the header); declared_bits are the bits of
# the toggles the script enables for the node.
proc jgu::minsup::probe {full declared_bits} {
    if {![llength $declared_bits]} {
        jgu::minsup::passes 0
        return
    }
    if {![jgu::minsup::passes $full]} {
        return
    }
    set needed 0
    foreach bit $declared_bits {
        if {![jgu::minsup::passes [expr {$full & ~$bit}]]} {
            set needed [expr {$needed | $bit}]
        }
    }
    jgu::minsup::passes $needed
}

# All minimal supports of the current node as masks; declared_mask holds the toggles the
# script enables for the node.
proc jgu::minsup::minimal_supports {declared_mask} {
    variable toggles
    set count [llength $toggles]
    set full [expr {(1 << $count) - 1}]
    set declared_bits [jgu::minsup::bits_of $count $declared_mask]
    set order [concat $declared_bits [jgu::minsup::bits_of $count [expr {$full & ~$declared_mask}]]]
    set supports {}
    jgu::minsup::probe $full $declared_bits
    if {![jgu::minsup::passes $full]} {
        return $supports
    }
    while {[set seed [jgu::minsup::next_seed $count $supports]] >= 0} {
        if {[jgu::minsup::passes $seed]} {
            lappend supports [jgu::minsup::shrink $seed $order]
        } else {
            jgu::minsup::grow $seed $order
        }
    }
    return $supports
}

# Load the candidates of prop into the search state and clear the answers of the last node.
proc jgu::minsup::start_node {node_prop} {
    variable prop $node_prop
    variable toggles
    variable toggle_members
    variable lemmas [jgu::minsup::lemma_ids]
    variable passing {}
    variable failing {}
    variable checks {}
    variable max_candidates
    set groups [jgu::kind::parse_groups [jgu::env KIND_GROUPS ""]]
    set own [jgu::minsup::toggle_of [lindex [split [jgu::short $prop] .] end] $groups]
    set toggle_members [dict remove [jgu::kind::toggle_map $lemmas $groups] $own]
    set toggles [lsort [dict keys $toggle_members]]
    if {[llength $toggles] > $max_candidates} {
        error "jgu::minsup: [llength $toggles] candidate lemmas for [jgu::short $prop] exceed\
            $max_candidates; group lemma families with KIND_GROUPS"
    }
}

# Find the minimal supports of one assert and record them.
proc jgu::kind::sweep {prop} {
    if {![jgu::kind::selected $prop]} {
        return
    }
    set enabled [jgu::kind::enabled_deps]
    set groups [jgu::kind::parse_groups [jgu::env KIND_GROUPS ""]]
    jgu::minsup::start_node $prop
    jgu::kind::free_init
    set declared [jgu::minsup::toggles_of $enabled $groups]
    set supports {}
    foreach mask [jgu::minsup::minimal_supports [jgu::minsup::mask_of $declared]] {
        lappend supports [jgu::minsup::names $mask]
    }
    jgu::kind::select_twins $jgu::minsup::lemmas $enabled
    lappend jgu::minsup::results [dict create prop $prop candidates $jgu::minsup::toggles \
        declared $declared supports $supports checks $jgu::minsup::checks]
    puts "JGU_MINSUP prop=[jgu::token [jgu::short $prop]]\
        candidates=[llength $jgu::minsup::toggles] supports=[llength $supports]\
        checks=[llength $jgu::minsup::checks]"
    jgu::kind::write_results
}

# --- JSON ----------------------------------------------------------------------------

proc jgu::minsup::json_lists {lists} {
    set items {}
    foreach list $lists {
        lappend items [jgu::json_list $list]
    }
    return "\[[join $items {, }]\]"
}

proc jgu::minsup::json_check {check} {
    lassign $check assumed class elapsed
    return "\{\"assumed\": [jgu::json_list $assumed], \"status\": [jgu::json_string $class],\
        \"time_s\": $elapsed\}"
}

proc jgu::minsup::json_result {result} {
    variable ::jgu::kind::ids
    set prop [dict get $result prop]
    set node [expr {[dict exists $ids $prop] ? [dict get $ids $prop] : [jgu::short $prop]}]
    set checks {}
    foreach check [dict get $result checks] {
        lappend checks [jgu::minsup::json_check $check]
    }
    return "    \{\"node\": [jgu::json_string $node],\
        \"candidates\": [jgu::json_list [dict get $result candidates]],\
        \"declared\": [jgu::json_list [dict get $result declared]],\
        \"supports\": [jgu::minsup::json_lists [dict get $result supports]],\
        \"checks\": \[[join $checks {, }]\]\}"
}

proc jgu::minsup::results_json {} {
    variable results
    set entries {}
    foreach result $results {
        lappend entries [jgu::minsup::json_result $result]
    }
    return "\{\"limit_s\": [jgu::env KIND_LIMIT_S 60], \"results\": \[\n[join $entries ",\n"]\n\]\}\n"
}

# minsup-results.json in the run directory, plus a copy in out/ (the part jgu fetch packs).
proc jgu::kind::write_results {} {
    set text [jgu::minsup::results_json]
    set paths minsup-results.json
    if {[file isdirectory out]} {
        lappend paths out/minsup-results.json
    }
    foreach path $paths {
        set channel [open $path w]
        puts -nonewline $channel $text
        close $channel
    }
}
