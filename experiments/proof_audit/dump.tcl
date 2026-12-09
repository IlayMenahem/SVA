# dump.tcl: appended to a copy of jglib.tcl by extract_cert.py. A replay script then records what
# each `prove` would prove, and under which assumes and abstractions, instead of proving it.
# One JSON object per line goes to out/dump.jsonl:
#   {"prove": {"props": [{name, type, tcl, expression}], "assumes": [{name, tcl, converted,
#     expression}], "stopats": [...], "iva": [...], "counters": [...], "engines": [...],
#     "limit": "...", "task": "...", "instance": "..."}}
#   {"record": {"prop": "...", "id": "..."}}       a ledger id given to a property
#   {"analyze": [...]}                             the arguments of an analyze call
#   {"elaborate": [...]}                           the arguments of an elaborate call
# Nothing here is trusted: the certificates built from this file are checked by proof-check.

namespace eval jgu::dump {
    variable engines {}
    variable limit ""
    variable path out/dump.jsonl
}

if {[namespace exists ::jgu::guard]} {
    foreach {jgu_dump_command jgu_dump_op jgu_dump_handler} {
        prove enter on_prove_enter prove leave on_prove_leave
        elaborate leave on_elaborate exit enter on_exit
    } {
        catch {::trace remove execution ::$jgu_dump_command $jgu_dump_op \
            ::jgu::guard::$jgu_dump_handler}
    }
    unset jgu_dump_command jgu_dump_op jgu_dump_handler
    proc jgu::setup_done {} {}
}

foreach jgu_dump_command {prove set_engine_mode set_prove_time_limit analyze elaborate} {
    if {[info commands ::jgu::dump::real_$jgu_dump_command] eq ""} {
        rename ::$jgu_dump_command ::jgu::dump::real_$jgu_dump_command
    }
}
unset jgu_dump_command

# Append one line to the dump file.
proc jgu::dump::emit {line} {
    variable path
    file mkdir [file dirname $path]
    set out [open $path a]
    puts $out $line
    close $out
}

# A JSON object from a flat key/value list whose values are already JSON.
proc jgu::dump::object {pairs} {
    set fields {}
    foreach {key value} $pairs {
        lappend fields "[jgu::json_string $key]: $value"
    }

    return "{[join $fields {, }]}"
}

# The JSON description of one property: name, type, whether Tcl created it, and its expression.
proc jgu::dump::property {prop} {
    return [object [list \
        name [jgu::json_string [jgu::short $prop]] \
        type [jgu::json_string [jgu::field $prop type]] \
        tcl [jgu::json_string [jgu::field $prop tcl]] \
        converted [jgu::json_string [jgu::field $prop converted]] \
        expression [jgu::json_string [join [jgu::field $prop expression]]]]]
}

# The value of a Jasper listing command, or an empty list when it fails.
proc jgu::dump::listing {args} {
    if {[catch {uplevel #0 $args} value]} {
        return {}
    }

    return $value
}

proc set_engine_mode {args} {
    set jgu::dump::engines [lindex $args end]

    return [::jgu::dump::real_set_engine_mode {*}$args]
}

proc set_prove_time_limit {args} {
    set jgu::dump::limit [lindex $args end]

    return [::jgu::dump::real_set_prove_time_limit {*}$args]
}

proc analyze {args} {
    jgu::dump::emit [jgu::dump::object [list analyze [jgu::json_list $args]]]

    return [::jgu::dump::real_analyze {*}$args]
}

proc elaborate {args} {
    jgu::dump::emit [jgu::dump::object [list elaborate [jgu::json_list $args]]]

    return [::jgu::dump::real_elaborate {*}$args]
}

# Record the properties a prove call names (or every assert and cover for -all) with the
# enabled assumes and the abstractions of the current task. Nothing is proven.
proc prove {args} {
    set index [lsearch -exact $args -property]
    if {$index >= 0} {
        set props [lindex $args [expr {$index + 1}]]
    } else {
        set props [get_property_list -include {type {assert cover} disabled 0}]
    }
    set described {}
    foreach prop $props {
        lappend described [jgu::dump::property $prop]
    }
    set assumes {}
    foreach prop [get_property_list -include {type assume disabled 0}] {
        lappend assumes [jgu::dump::property $prop]
    }
    set instance [expr {[info exists ::rvf_inst] ? $::rvf_inst : ""}]
    jgu::dump::emit [jgu::dump::object [list prove [jgu::dump::object [list \
        props "\[[join $described {, }]\]" \
        assumes "\[[join $assumes {, }]\]" \
        stopats [jgu::json_list [jgu::dump::listing stopat -list]] \
        iva [jgu::json_list [jgu::dump::listing abstract -init_value -list -silent]] \
        counters [jgu::json_list [jgu::dump::listing abstract -counter -list -silent]] \
        engines [jgu::json_list $jgu::dump::engines] \
        limit [jgu::json_string $jgu::dump::limit] \
        arguments [jgu::json_list $args] \
        instance [jgu::json_string $instance]]]]]
}

proc jgu::record_prop {prop engine assumed {id ""}} {
    jgu::dump::emit [jgu::dump::object [list record [jgu::dump::object [list \
        prop [jgu::json_string [jgu::short $prop]] id [jgu::json_string $id]]]]]
}

proc jgu::record {args} {}

proc jgu::finish {{path results.json}} {
    puts "JGU_DONE"
    exit -force
}
