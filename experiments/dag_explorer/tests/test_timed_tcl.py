"""Run timed.tcl in tclsh against stub Jasper commands."""

import json
import shutil
import subprocess
import unittest
from typing import Any

from support import PACKAGE_ROOT, TempDirTest

TIMED_TCL = PACKAGE_ROOT / "timed.tcl"
TCLSH_PATH = "/usr/bin:/bin:/opt/homebrew/bin"
TARGET = "top.t"

# The stub prover: ::rules(<property>) lists {required seconds} pairs. Among the rules whose
# required lemmas are all assumed, the one that requires the most lemmas applies (on a tie, the
# slowest): the property is proven in its seconds when they are within the time limit, and
# "cex" in place of the seconds gives a counterexample. ::needs_cut(<property>) names a signal
# that must be cut for the property to be proven.
#
# Induction steps: ::steps(<property>) lists {required depth seconds} triples (none when it is
# not set). The step of depth k passes when a triple with all its lemmas assumed has depth <= k
# and seconds within the time limit (reported, as the bounded engines do, as undetermined with
# a minimal length of k + 2), runs out of time when only slower triples match, and gives a
# counterexample when none matches. A step without free initial values or the trace limit, or
# a proof with them, is an error.
STUBS = r"""
array set ::status {}
array set ::seconds {}
array set ::en {}
array set ::rules {}
array set ::needs_cut {}
array set ::steps {}
array set ::step {}
array set ::min_length {}
array set ::exprs {}
set ::cuts {}
set ::limit 0
set ::proves {}
set ::free_init 0
set ::max_trace 0
proc assert {flag name expr} { set ::status($name) unprocessed }
proc assume {flag name args} {
    foreach property [array names ::status] { set ::status($property) unprocessed }
    switch -- $flag {
        -from_assert { set ::step($name) [lindex $args 1]; return hypothesis:$name }
        -remove { unset ::step([string range $name [string length hypothesis:] end]); return }
        -name { set ::exprs($name) [lindex $args 0] }
    }
    set ::en($name) [expr {$flag ne "-disable"}]
}
proc stopat {signal} {
    if {$signal eq "-clear"} { set ::cuts {} } else { lappend ::cuts $signal }
}
proc abstract {kind signal} {
    if {$kind eq "-init_value" && $signal in {* -clear}} {
        set ::free_init [expr {$signal eq "*"}]
        return
    }
    if {$signal eq "-clear"} { return }
    lappend ::cuts $signal
}
proc set_prove_time_limit {limit} { set ::limit [string trimright $limit s] }
proc set_max_trace_length {length} { set ::max_trace $length }
foreach command {set_engine_mode set_proven_directive set_prove_invariants_import} {
    proc $command {args} {}
}
proc get_status {property} { return $::status($property) }
proc get_property_info {property flag field} {
    return [expr {$field eq "min_length" ? $::min_length($property) : $::seconds($property)}]
}
proc enabled {} {
    set names {}
    foreach name [array names ::en] { if {$::en($name)} { lappend names $name } }
    return [lsort $names]
}
proc assumed {} {
    set lemmas {}
    foreach name [enabled] { lappend lemmas [string map {__steptwin {} __twin {}} $name] }
    return [lsort $lemmas]
}
proc prove_step {property k} {
    if {!$::free_init || $::max_trace != $k + 1} { error "stub: bad step of $property" }
    lappend ::proves [list $property [assumed] k=$k [enabled]]
    set best ""
    set triples [expr {[info exists ::steps($property)] ? $::steps($property) : {}}]
    foreach {required depth seconds} $triples {
        set missing 0
        foreach lemma $required { if {$lemma ni [assumed]} { set missing 1 } }
        if {!$missing && $depth <= $k && ($best eq "" || $seconds < $best)} { set best $seconds }
    }
    set ::seconds($property) 0.0
    set ::status($property) [expr {$best eq "" ? "cex" : "undetermined"}]
    set ::min_length($property) [expr {$best ne "" && $best <= $::limit ? $k + 2 : $k + 1}]
}
proc prove {flag property} {
    if {[info exists ::step($property)]} { return [prove_step $property $::step($property)] }
    if {$::free_init || $::max_trace != 0} { error "stub: bad proof of $property" }
    lappend ::proves [list $property [assumed]]
    set best ""
    set size -1
    foreach {required seconds} $::rules($property) {
        set missing 0
        foreach lemma $required { if {$lemma ni [assumed]} { set missing 1 } }
        if {$missing || [llength $required] < $size} { continue }
        if {[llength $required] > $size || $seconds eq "cex" || ($best ne "cex" && $seconds > $best)} {
            set best $seconds
        }
        set size [llength $required]
    }
    if {[info exists ::needs_cut($property)] && $::needs_cut($property) ni $::cuts} { set best "" }
    if {$best eq "cex"} {
        set ::status($property) cex
        set ::seconds($property) 0.1
    } elseif {$best ne "" && $best <= $::limit} {
        set ::status($property) proven
        set ::seconds($property) $best
    } else {
        set ::status($property) undetermined
        set ::seconds($property) $::limit
    }
}
rename exit ::exit_real
proc exit {args} {
    foreach call $::proves { puts "PROVE $call" }
    foreach name [lsort [array names ::exprs *__steptwin]] { puts "STEPTWIN $name $::exprs($name)" }
    set code [lindex $args end]
    ::exit_real [expr {[string is integer -strict $code] ? $code : 0}]
}
"""
# The benchmark setup: the design brings the target.
SETUP = "set ::status(top.t) unprocessed\n"

# a, b, c and the family d_1, d_2 are lemmas without parents; d_2 assumes d_1.
LEMMAS = """
lemma a {x} {} {} {Hp 60}
lemma b {x} {} {} {Hp 60}
lemma c {x} {} {} {Hp 60}
lemma d_1 {x} {} {} {Hp 60}
lemma d_2 {x} {d_1} {} {Hp 60}
"""
FREE = "set ::rules(a) {{} 0.1}\nset ::rules(b) {{} 0.1}\nset ::rules(c) {{} 0.1}\n"
FAMILY = "set ::rules(d_1) {{} 0.1}\nset ::rules(d_2) {{d_1} 0.1}\n"
GROUPS = r"d_k=^d_\d+$"
FREE_STEPS = "".join(
    f"set ::steps({name}) {{{{}} 1 0.1}}\n" for name in ("a", "b", "c", "d_1", "d_2")
)


@unittest.skipUnless(shutil.which("tclsh"), "tclsh not installed")
class TimedSupports(TempDirTest):
    def run_timed(
        self, target_line: str, rules: str, lemmas: str = LEMMAS, **env: str
    ) -> dict[str, Any]:
        """Run timed.tcl on a certificate of ``lemmas`` plus ``target_line``.

        The lemmas of ``LEMMAS`` are 1-inductive. A property that ``rules`` gives no step
        triples has no induction depth, so it is checked by its own proof.
        """
        cert = self.write("cert/certificate.tcl", lemmas + target_line + "\n")
        setup = self.write("setup.tcl", SETUP)
        script = self.write(
            "session.tcl",
            f"{STUBS}{FREE}{FAMILY}{FREE_STEPS}{rules}\nsource {{{TIMED_TCL}}}\n",
        )
        run = subprocess.run(
            ["tclsh", str(script)],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env={
                "PATH": TCLSH_PATH,
                "TIMED_TCL": str(TIMED_TCL),
                "CHECK_CERT": str(cert),
                "CHECK_SETUP": str(setup),
                "TIMED_OUT": str(self.tmp / "timed.json"),
                "TIMED_GROUPS": GROUPS,
                "TIMED_TARGET": TARGET,
                **env,
            },
            check=False,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.stdout = run.stdout
        data: dict[str, Any] = json.loads((self.tmp / "timed.json").read_text())

        return data

    def node(self, data: dict[str, Any], name: str = "target") -> dict[str, Any]:
        (result,) = [r for r in data["results"] if r["node"] == name]

        return result

    def test_parent_whose_removal_keeps_the_proof_within_the_limit_is_dropped(
        self,
    ) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a b}} 2.0 {{a}} 3.5 {{}} 50}}",
            TIMED_SCOPE="declared",
            TIMED_LIMIT_S="4",
        )
        result = self.node(data)
        self.assertEqual(result["declared"], ["a", "b"])
        self.assertEqual(result["candidates"], ["a", "b"])
        self.assertEqual(result["supports"], [["a"]])
        self.assertEqual(
            result["members"],
            [{"id": TARGET, "base_s": 2.0, "budget_s": 4, "k": None}],
        )

    def test_parent_whose_removal_exceeds_the_limit_is_kept(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a b}} 2.0 {{a}} 4.5 {{b}} 9}}",
            TIMED_SCOPE="declared",
            TIMED_LIMIT_S="4",
        )
        self.assertEqual(self.node(data)["supports"], [["a", "b"]])

    def test_rewire_finds_a_support_outside_the_declared_parents(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a b}} 2.0 {{c}} 1.0}}",
            TIMED_SCOPE="rewire",
        )
        result = self.node(data)
        self.assertEqual(result["candidates"], ["a", "b", "c", "d_k"])
        self.assertEqual(sorted(result["supports"]), [["a", "b"], ["c"]])

    def test_lemma_that_slows_the_proof_down_is_not_a_candidate(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a c}} 30 {{a b}} 1.0 {{a}} 2.0 {{b}} 3.0}}",
            TIMED_SCOPE="rewire",
            TIMED_LIMIT_S="4",
        )
        result = self.node(data)
        self.assertEqual(result["candidates"], ["a", "b", "d_k"])
        self.assertEqual(sorted(result["supports"]), [["a"], ["b"]])

    def test_counterexample_is_reported_as_fail(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a}} {{stopat s}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a}} 1.0 {{}} cex}}\nset ::needs_cut({TARGET}) s",
            TIMED_SCOPE="declared",
        )
        result = self.node(data)
        self.assertEqual(result["supports"], [["a"]])
        self.assertEqual(
            [(c["assumed"], c["status"]) for c in result["checks"]],
            [(["a"], "pass"), ([], "fail")],
        )

    def test_slow_proof_is_reported_as_unknown(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a}} 1.0 {{}} 2.5}}",
            TIMED_SCOPE="declared",
            TIMED_LIMIT_S="2",
        )
        self.assertEqual(
            [(c["assumed"], c["status"]) for c in self.node(data)["checks"]],
            [(["a"], "pass"), ([], "unknown")],
        )

    def test_family_is_one_node_whose_members_keep_their_inner_parents(self) -> None:
        lemmas = (
            LEMMAS
            + "lemma e_1 {x} {a d_1} {} {Hp 60}\nlemma e_2 {x} {e_1 d_2 b} {} {Hp 60}\n"
        )
        rules = (
            "set ::rules(e_1) {{a d_1} 0.2 {d_1} 0.3}\n"
            "set ::rules(e_2) {{e_1 d_2 b} 0.2 {e_1 d_2} 5}\n"
        )
        data = self.run_timed(
            f"target {TARGET} {{e_2}} {{}} {{Hp 60}}",
            rules + f"set ::rules({TARGET}) {{{{e_2}} 0.1}}",
            lemmas=lemmas,
            TIMED_GROUPS=GROUPS + r" e_k=^e_\d+$",
            TIMED_SCOPE="declared",
            TIMED_LIMIT_S="1",
        )
        family = self.node(data, "e_k")
        self.assertEqual(family["declared"], ["a", "b", "d_k"])
        self.assertEqual(family["supports"], [["b", "d_k"]])
        self.assertEqual([m["id"] for m in family["members"]], ["e_1", "e_2"])
        self.assertIn("PROVE e_2 {b d_2 e_1}", self.stdout)
        self.assertNotIn("PROVE e_2 {b d_1 d_2 e_1}", self.stdout)

    def test_undeclared_family_is_assumed_whole(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a}} 1.0 {{d_1 d_2}} 1.0}}",
            TIMED_SCOPE="rewire",
        )
        self.assertEqual(sorted(self.node(data)["supports"]), [["a"], ["d_k"]])

    def test_ancestors_are_candidates_and_other_lemmas_are_not(self) -> None:
        lemmas = LEMMAS + "lemma m {x} {a} {} {Hp 60}\n"
        data = self.run_timed(
            f"target {TARGET} {{m}} {{}} {{Hp 60}}",
            f"set ::rules(m) {{{{a}} 0.1}}\nset ::rules({TARGET}) {{{{m}} 1.0 {{a}} 1.5 {{b}} 0.1}}",
            lemmas=lemmas,
        )
        result = self.node(data)
        self.assertEqual(result["candidates"], ["a", "m"])
        self.assertEqual(sorted(result["supports"]), [["a"], ["m"]])
        self.assertTrue(result["complete"])

    def test_search_stops_at_the_check_limit_with_the_declared_support(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a b}} 2.0 {{c}} 1.0}}",
            TIMED_SCOPE="rewire",
            TIMED_MAX_CHECKS="3",
        )
        result = self.node(data)
        self.assertEqual(result["supports"], [["a", "b"]])
        self.assertFalse(result["complete"])

    def test_node_without_parents_has_the_empty_support_and_one_proof(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a}} 1.0}}",
        )
        lemma = self.node(data, "a")
        self.assertEqual(lemma["supports"], [[]])
        self.assertEqual(self.stdout.count("PROVE a "), 1)

    def test_same_member_under_the_same_lemmas_is_proved_once(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a b}} 2.0 {{c}} 1.0}}",
            TIMED_SCOPE="rewire",
        )
        proofs = [(p["id"], tuple(p["lemmas"]), p["k"]) for p in data["proofs"]]
        self.assertEqual(len(proofs), len(set(proofs)))

    def test_only_the_wanted_nodes_are_searched(self) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a}} {{}} {{Hp 60}}",
            f"set ::rules({TARGET}) {{{{a}} 1.0}}",
            TIMED_NODES="target,d_k",
        )
        self.assertEqual([r["node"] for r in data["results"]], ["d_k", "target"])

    def run_induction(
        self, target_line: str, steps: str, rules: str = "", **env: str
    ) -> dict[str, Any]:
        """Run timed.tcl; ``steps`` are the target's step triples."""
        return self.run_timed(
            target_line, f"set ::steps({TARGET}) {{{steps}}}\n{rules}", **env
        )

    def test_induction_drops_a_parent_that_the_step_does_not_need(self) -> None:
        data = self.run_induction(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}", "{a} 1 0.1"
        )
        target = self.node(data)
        self.assertEqual(target["supports"], [["a"]])
        self.assertEqual(target["members"][0]["k"], 1)

    def test_induction_keeps_a_parent_whose_removal_raises_the_depth(self) -> None:
        data = self.run_induction(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}", "{a b} 1 0.1 {a} 2 0.1 {} 3 0.1"
        )
        self.assertEqual(self.node(data)["supports"], [["a", "b"]])

    def test_induction_depth_above_one_is_kept_and_not_lowered(self) -> None:
        data = self.run_induction(
            f"target {TARGET} {{a b}} {{}} {{Hp 60}}", "{a b} 2 0.1 {a} 2 0.1 {} 3 0.1"
        )
        target = self.node(data)
        self.assertEqual(target["members"][0]["k"], 2)
        self.assertEqual(target["supports"], [["a"]])

    def test_step_that_runs_out_of_time_is_unknown(self) -> None:
        data = self.run_induction(
            f"target {TARGET} {{a}} {{}} {{Hp 60}}",
            "{a} 1 0.1 {} 1 90",
            TIMED_LIMIT_S="60",
        )
        target = self.node(data)
        self.assertEqual(target["supports"], [["a"]])
        self.assertEqual(
            [(c["assumed"], c["status"]) for c in target["checks"]],
            [(["a"], "pass"), ([], "unknown")],
        )

    def test_node_without_an_induction_depth_is_checked_by_its_own_proof(self) -> None:
        data = self.run_induction(
            f"target {TARGET} {{a b}} {{}} {{Hp 600}}",
            "",
            f"set ::rules({TARGET}) {{{{a b}} 2.0 {{a}} 50 {{}} 70}}",
            TIMED_KMAX="3",
            TIMED_LIMIT_S="60",
        )
        target = self.node(data)
        self.assertIsNone(target["members"][0]["k"])
        self.assertEqual(target["supports"], [["a"]])
        steps = [
            line
            for line in self.stdout.splitlines()
            if line.startswith(f"PROVE {TARGET}") and "k=" in line
        ]
        self.assertEqual(len(steps), 3)

    def test_induction_checks_every_member_of_a_family_at_its_own_depth(self) -> None:
        lemmas = (
            LEMMAS + "lemma e_1 {x} {a} {} {Hp 60}\nlemma e_2 {x} {e_1 a} {} {Hp 60}\n"
        )
        data = self.run_timed(
            f"target {TARGET} {{e_2}} {{}} {{Hp 60}}",
            "set ::steps(e_1) {{} 1 0.1}\n"
            "set ::steps(e_2) {{e_1 a} 2 0.1 {e_1} 3 0.1}\n"
            f"set ::steps({TARGET}) {{{{e_2}} 1 0.1}}",
            lemmas=lemmas,
            TIMED_GROUPS=GROUPS + r" e_k=^e_\d+$",
        )
        family = self.node(data, "e_k")
        self.assertEqual([m["k"] for m in family["members"]], [1, 2])
        self.assertEqual(family["supports"], [["a"]])

    def test_lemma_that_reads_earlier_cycles_is_assumed_late_in_a_step(self) -> None:
        lemmas = LEMMAS + "lemma p {v |-> $past(x, 2) && $stable(y)} {} {} {Hp 60}\n"
        data = self.run_timed(
            f"target {TARGET} {{p a}} {{}} {{Hp 60}}",
            f"set ::rules(p) {{{{}} 0.1}}\nset ::steps({TARGET}) {{{{p a}} 1 0.1}}",
            lemmas=lemmas,
        )
        self.assertEqual(self.node(data)["supports"], [["a", "p"]])
        self.assertIn(
            "STEPTWIN p__steptwin 1'b1 ##2 1'b1 |-> (v |-> $past(x, 2) && $stable(y))",
            self.stdout,
        )
        steps = [
            line
            for line in self.stdout.splitlines()
            if line.startswith(f"PROVE {TARGET}") and "k=1" in line
        ]
        self.assertTrue(steps)
        for line in steps:
            self.assertNotIn("p__twin", line)

    def test_lemma_that_reads_earlier_cycles_has_no_depth_as_a_node(self) -> None:
        lemmas = LEMMAS + "lemma p {$past($past(x)) |=> y} {a} {} {Hp 60}\n"
        data = self.run_timed(
            f"target {TARGET} {{p}} {{}} {{Hp 60}}",
            f"set ::rules(p) {{{{a}} 0.1 {{}} 0.2}}\n"
            f"set ::steps({TARGET}) {{{{p}} 1 0.1}}",
            lemmas=lemmas,
        )
        node = self.node(data, "p")
        self.assertIsNone(node["members"][0]["k"])
        self.assertEqual(node["supports"], [[]])
        self.assertIn("STEPTWIN p__steptwin 1'b1 ##3 1'b1 |-> (", self.stdout)
        self.assertNotIn("PROVE p {} k=", self.stdout)

    def test_node_whose_proof_exceeds_the_limit_keeps_its_declared_parents(
        self,
    ) -> None:
        data = self.run_timed(
            f"target {TARGET} {{a b}} {{}} {{Hp 600}}",
            f"set ::rules({TARGET}) {{{{a b}} 70 {{a}} 1.0}}",
            TIMED_LIMIT_S="60",
        )
        target = self.node(data)
        self.assertFalse(target["settled"])
        self.assertEqual(target["supports"], [["a", "b"]])
        self.assertEqual(target["candidates"], ["a", "b"])
        self.assertEqual(target["checks"], [])
        self.assertTrue(target["complete"])
        self.assertTrue(self.node(data, "a")["settled"])
        proofs = [p for p in data["proofs"] if p["id"] == TARGET and p["k"] is None]
        self.assertEqual(
            [(p["lemmas"], p["status"], p["limit_s"]) for p in proofs],
            [(["a", "b"], "undetermined", 62)],
        )

    def test_family_stops_at_its_first_member_that_exceeds_the_limit(self) -> None:
        lemmas = (
            LEMMAS
            + "lemma e_1 {x} {a} {} {Hp 600}\nlemma e_2 {x} {a} {} {Hp 600}\n"
            + "lemma e_3 {x} {a} {} {Hp 600}\n"
        )
        data = self.run_timed(
            f"target {TARGET} {{e_3}} {{}} {{Hp 60}}",
            "set ::steps(e_1) {{a} 1 0.1}\nset ::rules(e_2) {{a} 70}\n"
            f"set ::rules(e_3) {{{{a}} 0.1}}\nset ::rules({TARGET}) {{{{e_3}} 1.0}}",
            lemmas=lemmas,
            TIMED_GROUPS=GROUPS + r" e_k=^e_\d+$",
            TIMED_NODES="e_k",
        )
        family = self.node(data, "e_k")
        self.assertFalse(family["settled"])
        self.assertEqual(family["supports"], [["a"]])
        self.assertEqual(
            [(member["id"], member["k"]) for member in family["members"]],
            [("e_1", 1), ("e_2", None)],
        )
        self.assertNotIn("PROVE e_3", self.stdout)

    def test_counterexample_under_the_declared_parents_stops_the_run(self) -> None:
        cert = self.write(
            "cert/certificate.tcl", LEMMAS + f"target {TARGET} {{a}} {{}} {{Hp 60}}\n"
        )
        script = self.write(
            "session.tcl",
            f"{STUBS}{FREE}{FAMILY}{FREE_STEPS}set ::rules({TARGET}) {{{{a}} cex}}\n"
            f"source {{{TIMED_TCL}}}\n",
        )
        run = subprocess.run(
            ["tclsh", str(script)],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env={
                "PATH": TCLSH_PATH,
                "TIMED_TCL": str(TIMED_TCL),
                "CHECK_CERT": str(cert),
                "CHECK_SETUP": str(self.write("setup.tcl", SETUP)),
                "TIMED_OUT": str(self.tmp / "timed.json"),
                "TIMED_TARGET": TARGET,
            },
            check=False,
        )
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("counterexample under its declared parents", run.stderr)


if __name__ == "__main__":
    unittest.main()
