"""Run kind.tcl on top of jglib.tcl in tclsh against stub Jasper commands."""

import json
import shutil
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from support import JGLIB, KIND_TCL, TempDirTest

STUBS = r"""
set ::calls {}
array set ::kind {}
array set ::status {}
array set ::minlen {}
array set ::en {}
array set ::selfk {}
array set ::rules {}
set ::maxlen 0
proc short {p} { return [string map {<embedded>:: {}} $p] }
proc assert {args} {
    set ::kind([lindex $args 1]) assert
    set ::status([lindex $args 1]) unprocessed
}
proc cover {args} {
    set ::kind([lindex $args 1]) cover
    set ::status([lindex $args 1]) unprocessed
}
proc assume {args} {
    lappend ::calls [list assume {*}$args]
    switch -- [lindex $args 0] {
        -name { set ::en([lindex $args 1]) 1 }
        -enable { set ::en([lindex $args 1]) 1 }
        -disable { set ::en([lindex $args 1]) 0 }
        -from_assert {
            set ::selfk([lindex $args 1]) [lindex $args 3]
            return [lindex $args 1]:assume
        }
        -remove { unset ::selfk([string map {:assume {}} [lindex $args 1]]) }
    }
}
proc elaborate {args} { lappend ::calls [list elaborate {*}$args] }
proc abstract {args} {
    lappend ::calls [list abstract {*}$args]
    if {"-list" in $args} { return {a b c} }
}
proc get_design_info {args} { return {x y z} }
proc set_max_trace_length {n} { set ::maxlen $n }
rename exit ::exit_real
proc exit {args} {
    foreach call $::calls { puts "CALL $call" }
    ::exit_real 0
}
foreach command {set_engine_mode set_prove_time_limit set_proven_directive
                 set_prove_invariants_import} {
    proc $command {args} "lappend ::calls \[list $command {*}\$args\]"
}
proc get_status {p} { return $::status([short $p]) }
proc get_property_info {p flag field} {
    switch -- $field {
        type { return $::kind([short $p]) }
        min_length { return $::minlen([short $p]) }
        default { return {} }
    }
}
proc depth_needed {name} {
    set enabled {}
    foreach twin [array names ::en] {
        if {$::en($twin)} { lappend enabled [string map {__twin {}} $twin] }
    }
    set best 99
    foreach {required k} $::rules($name) {
        set missing 0
        foreach item $required { if {$item ni $enabled} { set missing 1 } }
        if {!$missing && ![string is integer $k]} { return $k }
        if {!$missing && $k < $best} { set best $k }
    }
    return $best
}
proc prove {flag props} {
    foreach p $props {
        set name [short $p]
        set k [expr {$::maxlen - 1}]
        lappend ::calls [list prove $name $k]
        if {$::selfk($name) != $k} { error "self assume bound $::selfk($name) != $k" }
        set needed [depth_needed $name]
        if {$needed eq "slow" } {
            set ::status($name) undetermined
            set ::minlen($name) 2
        } elseif {$needed eq "bounded"} {
            set ::status($name) undetermined
            set ::minlen($name) [expr {$k + 2}]
        } elseif {$k >= $needed} {
            set ::status($name) proven
            set ::minlen($name) infinite
        } else {
            set ::status($name) cex
            set ::minlen($name) [expr {$k + 1}]
        }
    }
}
"""


def session_script(overlays: Sequence[Path], body: str) -> str:
    """A tclsh script: jglib.tcl, the stub Jasper commands, the overlays, then ``body``.

    The stubs come after jglib.tcl so that its assume guard, which starts only when
    ``prove`` and ``elaborate`` already exist, stays off as in the task copies of jglib.tcl
    that the sweeps run with.
    """
    sources = "".join(f"source {{{overlay}}}\n" for overlay in overlays)

    return f"source {{{JGLIB}}}\n{STUBS}{sources}{body}"


DEFAULT_SCENARIO = r"""
elaborate -top t
jgu::dag_init
foreach lemma {a b c d_1 d_2} { jgu::lemma $lemma x }
assert -name target x
cover -name cov x
set ::rules(target) {{} 12 {a} 3 {c} 2 {a b} 1}
jgu::prove_node a {} Hp 9
jgu::prove_node target {a b c} Hp 9 ledger_target
jgu::prove_node cov {} Ht 9
jgu::finish
"""


@unittest.skipUnless(shutil.which("tclsh"), "tclsh not installed")
class KindOverlay(TempDirTest):
    def run_scenario(
        self, scenario: str = DEFAULT_SCENARIO, **env: str
    ) -> dict[str, Any]:
        text = session_script([KIND_TCL], "set ::rules(a) {{} 1}\n" + scenario)
        script = self.write("scenario.tcl", text)
        (self.tmp / "out").mkdir(exist_ok=True)
        run = subprocess.run(
            ["tclsh", str(script)],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env={"PATH": "/usr/bin:/bin:/opt/homebrew/bin", **env},
            check=False,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.stdout = run.stdout
        data: dict[str, Any] = json.loads((self.tmp / "kind-results.json").read_text())
        self.assertEqual(
            data, json.loads((self.tmp / "out" / "kind-results.json").read_text())
        )
        return data

    def results_of(self, data: dict[str, Any], node: str) -> dict[tuple[str, ...], Any]:
        return {tuple(r["assumed"]): r for r in data["results"] if r["node"] == node}

    def test_every_subset_gets_its_smallest_k(self) -> None:
        data = self.run_scenario()
        target = self.results_of(data, "ledger_target")
        self.assertEqual(len(target), 8)
        ks = {assumed: result["k"] for assumed, result in target.items()}
        self.assertEqual(
            ks,
            {
                (): None,
                ("a",): 3,
                ("b",): None,
                ("c",): 2,
                ("a", "b"): 1,
                ("a", "c"): 2,
                ("b", "c"): 2,
                ("a", "b", "c"): 1,
            },
        )

    def test_node_ids_follow_prove_node_and_covers_are_skipped(self) -> None:
        data = self.run_scenario()
        self.assertEqual({r["node"] for r in data["results"]}, {"a", "ledger_target"})
        self.assertEqual(data["kmax"], 10)

    def test_early_stop_and_check_records(self) -> None:
        data = self.run_scenario()
        checks = self.results_of(data, "ledger_target")[("a",)]["checks"]
        self.assertEqual([c["k"] for c in checks], [1, 2, 3])
        self.assertEqual([c["status"] for c in checks], ["cex", "cex", "pass"])
        never = self.results_of(data, "ledger_target")[()]["checks"]
        self.assertEqual([c["k"] for c in never], list(range(1, 11)))
        self.assertTrue(all(c["status"] == "cex" for c in never))

    def test_supersets_of_a_one_inductive_subset_are_implied(self) -> None:
        data = self.run_scenario()
        target = self.results_of(data, "ledger_target")
        self.assertEqual(target[("a", "b")]["source"], "measured")
        self.assertEqual(target[("a", "b", "c")]["source"], "implied")
        self.assertEqual(target[("a", "b", "c")]["checks"], [])
        self.assertEqual(target[("a", "b", "c")]["k"], 1)
        self.assertEqual(target[("c",)]["source"], "measured")
        self.assertEqual(self.results_of(data, "a")[()]["source"], "measured")

    def test_subsets_are_visited_by_increasing_size(self) -> None:
        data = self.run_scenario()
        sizes = [len(r["assumed"]) for r in data["results"] if r["node"] != "a"]
        self.assertEqual(sizes, sorted(sizes))

    def test_groups_toggle_together(self) -> None:
        scenario = DEFAULT_SCENARIO.replace("{a b c}", "{a d_1 d_2}").replace(
            "{a b} 1", "{d_1 d_2} 1 {a d_1} 5"
        )
        data = self.run_scenario(scenario, KIND_GROUPS=r"d_k=^d_\d+$")
        target = self.results_of(data, "ledger_target")
        self.assertEqual(len(target), 4)
        self.assertEqual(target[("a",)]["toggles"], ["a", "d_k"])
        self.assertEqual(target[("d_k",)]["k"], 1)
        self.assertEqual(target[("a", "d_k")]["source"], "implied")
        self.assertEqual(target[()]["k"], None)

    def test_group_members_are_enabled_together_in_jasper_calls(self) -> None:
        scenario = DEFAULT_SCENARIO.replace("{a b c}", "{d_1 d_2}")
        self.run_scenario(scenario, KIND_GROUPS=r"d_k=^d_\d+$", KIND_ASSUMED="d_k")
        self.assertIn("assume -enable d_1__twin", self.stdout + self.calls_text())
        self.assertIn("assume -enable d_2__twin", self.calls_text())

    def calls_text(self) -> str:
        return "\n".join(
            line for line in self.stdout.splitlines() if line.startswith("CALL ")
        )

    def test_timeout_is_unknown_and_stops_the_search(self) -> None:
        scenario = DEFAULT_SCENARIO.replace("{} 12 {a} 3", "{} slow {a} 3")
        data = self.run_scenario(scenario)
        result = self.results_of(data, "ledger_target")[()]
        self.assertIsNone(result["k"])
        self.assertEqual(
            [(c["k"], c["status"]) for c in result["checks"]],
            [(1, "unknown")],
        )

    def test_undetermined_beyond_the_depth_passes(self) -> None:
        scenario = DEFAULT_SCENARIO.replace("{} 12", "{} bounded")
        data = self.run_scenario(scenario)
        result = self.results_of(data, "ledger_target")[()]
        self.assertEqual(result["k"], 1)
        self.assertEqual(result["checks"][0]["status"], "pass")

    def test_k_list_checks_exactly_those_k_without_early_stop_or_implication(
        self,
    ) -> None:
        data = self.run_scenario(KIND_K_LIST="2 3")
        target = self.results_of(data, "ledger_target")
        self.assertEqual({r["source"] for r in target.values()}, {"measured"})
        checks = target[("a",)]["checks"]
        self.assertEqual(
            [(c["k"], c["status"]) for c in checks], [(2, "cex"), (3, "pass")]
        )
        all_pass = target[("a", "b", "c")]["checks"]
        self.assertEqual([c["status"] for c in all_pass], ["pass", "pass"])
        self.assertEqual(target[("a", "b", "c")]["k"], 2)

    def test_nodes_and_assumed_restrict_the_sweep(self) -> None:
        data = self.run_scenario(KIND_NODES="ledger_target", KIND_ASSUMED="c a")
        self.assertEqual(
            [(r["node"], r["assumed"]) for r in data["results"]],
            [("ledger_target", ["a", "c"])],
        )

    def test_assumed_none_is_the_empty_subset(self) -> None:
        data = self.run_scenario(KIND_ASSUMED="none")
        self.assertEqual(
            [(r["node"], r["assumed"]) for r in data["results"]],
            [("a", []), ("ledger_target", [])],
        )

    def test_kmax_and_limit_are_applied(self) -> None:
        data = self.run_scenario(KIND_KMAX="2", KIND_LIMIT_S="7")
        never = self.results_of(data, "ledger_target")[()]
        self.assertEqual([c["k"] for c in never["checks"]], [1, 2])
        self.assertEqual(data["limit_s"], 7)
        self.assertIn("set_prove_time_limit 7s", self.calls_text())

    def test_initial_state_is_freed_once_per_elaboration(self) -> None:
        scenario = DEFAULT_SCENARIO + ""
        scenario = scenario.replace(
            "jgu::prove_node cov {} Ht 9",
            "elaborate -top t\n"
            "foreach lemma {a b c} { jgu::lemma $lemma x }\n"
            "jgu::prove_node a {} Hp 9\n",
        )
        self.run_scenario(scenario)
        frees = [
            line
            for line in self.calls_text().splitlines()
            if "abstract -init_value *" in line
        ]
        self.assertEqual(len(frees), 2)
        self.assertIn("JGU_KIND_INIT freed=3 flops=3", self.stdout)

    def test_self_assumption_and_twins_are_cleaned_up(self) -> None:
        self.run_scenario()
        lines = self.calls_text().splitlines()
        added = [line for line in lines if "-from_assert" in line]
        removed = [line for line in lines if "-remove" in line]
        self.assertEqual(len(added), len(removed))
        self.assertIn("prove target 1", self.calls_text())
        self.assertIn("-bound 3", " ".join(added))

    def test_pure_helpers(self) -> None:
        script = r"""
puts [jgu::kind::subsets {x y z}]
puts [jgu::kind::covers_known {a b} {{b} {q}}]
puts [jgu::kind::covers_known {a} {{b}}]
puts [jgu::kind::classify proven infinite 1]
puts [jgu::kind::classify cex 3 1]
puts [jgu::kind::classify undetermined 3 1]
puts [jgu::kind::classify undetermined 2 1]
puts [jgu::kind::classify undetermined infinite 1]
puts [jgu::kind::classify error {} 1]
puts [jgu::kind::toggle_map {s_a d_1 d_2} [jgu::kind::parse_groups {d_k=^d_\d+$}]]
jgu::finish
"""
        self.run_scenario(script)
        lines = self.stdout.splitlines()
        self.assertEqual(lines[0], "{} x y z {x y} {x z} {y z} {x y z}")
        self.assertEqual(lines[1:3], ["1", "0"])
        self.assertEqual(
            lines[3:9], ["pass", "cex", "pass", "unknown", "unknown", "unknown"]
        )
        self.assertEqual(lines[9], "s_a s_a d_k {d_1 d_2}")


if __name__ == "__main__":
    unittest.main()
