"""Run the assume guard of tcl/jglib.tcl in tclsh against a small model of Jasper's
property database (skipped without tclsh).

In the model an assert is proven when every assumption named in ::needs(<assert>) is
enabled, and any change to the assumptions clears all statuses, as in Jasper.
"""

import shutil
import subprocess
import unittest

from support import PACKAGE_ROOT, TempDirTest

JGLIB = PACKAGE_ROOT / "tcl" / "jglib.tcl"
VERDICT = "assume_guard.txt"

MODEL = r"""
set ::props [dict create]
array set ::needs {}
proc short {p} { return [string map {<embedded>:: {}} $p] }
proc clear_statuses {} {
    dict for {name prop} $::props { dict set ::props $name status unprocessed }
}
proc add_prop {type name expr tcl converted} {
    dict set ::props $name [dict create name $name type $type expression $expr tcl $tcl \
        converted $converted disabled 0 status unprocessed]
}
proc declare {type args} {
    if {[lindex $args 0] ne "-name"} { error "model: $type $args" }
    add_prop $type [lindex $args 1] [lindex $args 2] 1 0
}
proc assert {args} { declare assert {*}$args }
proc cover {args} { declare cover {*}$args }
proc assume {args} {
    clear_statuses
    switch -- [lindex $args 0] {
        -enable { dict set ::props [lindex $args 1] disabled 0 }
        -disable { dict set ::props [lindex $args 1] disabled 1 }
        -from_assert {
            set source [short [lindex $args 1]]
            add_prop assume $source:assume [dict get $::props $source expression] 0 1
        }
        default { declare assume {*}$args }
    }
}
proc hdl_assume {name} { add_prop assume $name $name 0 0 }
proc enabled {name} {
    return [expr {[dict exists $::props $name] && ![dict get $::props $name disabled]}]
}
proc prove {flag names} {
    foreach name $names {
        set name [short $name]
        set needed [expr {[info exists ::needs($name)] ? $::needs($name) : {}}]
        set holds 1
        foreach assume $needed { set holds [expr {$holds && [enabled $assume]}] }
        set cover [expr {[dict get $::props $name type] eq "cover"}]
        dict set ::props $name status \
            [expr {$holds ? ($cover ? "unreachable" : "proven") : ($cover ? "covered" : "cex")}]
    }
}
proc elaborate {args} { set ::props [dict create] }
rename exit tcl_exit
proc exit {args} { tcl_exit 0 }
proc task {flag} { return <embedded> }
proc get_status {p} { return [dict get $::props [short $p] status] }
proc get_property_info {p args} {
    set prop [dict get $::props [short $p]]
    if {[llength $args]} { return [dict get $prop [lindex $args 1]] }
    return $prop
}
proc get_property_list {args} {
    set spec [lindex $args end]
    set names {}
    dict for {name prop} $::props {
        set match 1
        foreach {field allowed} $spec {
            set match [expr {$match && [dict get $prop $field] in $allowed}]
        }
        if {$match} { lappend names <embedded>::$name }
    }
    return $names
}
foreach command {set_engine_mode set_prove_time_limit set_proven_directive
                 set_prove_invariants_import stopat} {
    proc $command {args} {}
}
"""

PROLOGUE = "source {JGLIB}\nelaborate -top design\njgu::dag_init\n"


@unittest.skipUnless(shutil.which("tclsh"), "tclsh not installed")
class AssumeGuard(TempDirTest):
    def run_scenario(self, body: str) -> str:
        """Run body after the model and jglib; return the script's standard output."""
        text = MODEL + PROLOGUE.replace("{JGLIB}", "{" + str(JGLIB) + "}") + body
        script = self.write("scenario.tcl", text)
        (self.tmp / VERDICT).unlink(missing_ok=True)
        run = subprocess.run(
            ["tclsh", str(script)],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env={"PATH": "/usr/bin:/bin:/opt/homebrew/bin"},
            check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)

        return run.stdout

    def verdict(self) -> list[str]:
        return (self.tmp / VERDICT).read_text().splitlines()

    def test_proven_lemma_twin_passes_and_keeps_results(self) -> None:
        self.run_scenario(
            """
            jgu::lemma l1 {a}
            assert -name target {b}
            set ::needs(target) {l1__twin}
            jgu::prove_node l1 {} Hp 60
            jgu::prove_node target {l1} Hp 60
            jgu::finish
            """
        )
        self.assertEqual(self.verdict(), ["JGU_ASSUME_GUARD status=pass unproved=0"])
        self.assertTrue((self.tmp / "results.json").is_file())

    def test_unproved_twin_fails_and_rejects_results(self) -> None:
        out = self.run_scenario(
            """
            jgu::lemma bogus {q <=   4'd7}
            assert -name target {b}
            assert -name side {c}
            set ::needs(target) {bogus__twin}
            jgu::prove_node target {bogus} Hp 60
            jgu::prove_node side {} Hp 60
            jgu::finish
            """
        )
        self.assertEqual(
            self.verdict(),
            [
                "JGU_ASSUME_GUARD status=fail unproved=1",
                "JGU_ASSUME_UNPROVED name=bogus__twin proofs=target",
                "JGU_ASSUME_EXPR name=bogus__twin q <= 4'd7",
            ],
        )
        self.assertIn("JGU_ASSUME_GUARD status=fail unproved=1", out)
        self.assertFalse((self.tmp / "results.json").exists())
        self.assertTrue((self.tmp / "results.rejected.json").is_file())

    def test_circular_lemmas_justify_nothing(self) -> None:
        self.run_scenario(
            """
            jgu::lemma a {x}
            jgu::lemma b {y}
            set ::needs(a) {b__twin}
            set ::needs(b) {a__twin}
            jgu::prove_node a {b} Hp 60
            jgu::prove_node b {a} Hp 60
            exit
            """
        )
        self.assertEqual(self.verdict()[0], "JGU_ASSUME_GUARD status=fail unproved=2")

    def test_lemma_chain_is_justified_in_any_order(self) -> None:
        self.run_scenario(
            """
            jgu::lemma a {x}
            jgu::lemma b {y}
            assert -name target {z}
            jgu::prove_node target {b} Hp 60
            jgu::prove_node b {a} Hp 60
            jgu::prove_node a {} Hp 60
            exit
            """
        )
        self.assertEqual(self.verdict(), ["JGU_ASSUME_GUARD status=pass unproved=0"])

    def test_counterexample_under_an_added_assume_passes(self) -> None:
        self.run_scenario(
            """
            assume -name narrow {en}
            assert -name target {b}
            cover -name reach {c}
            set ::needs(target) {missing}
            set ::needs(reach) {missing}
            prove -property {target reach}
            puts "STATUS [get_status target] [get_status reach]"
            exit
            """
        )
        self.assertEqual(self.verdict(), ["JGU_ASSUME_GUARD status=pass unproved=0"])

    def test_unreachable_cover_under_an_added_assume_fails(self) -> None:
        self.run_scenario(
            """
            assume -name narrow {en}
            cover -name reach {c}
            prove -property reach
            exit
            """
        )
        self.assertEqual(
            self.verdict()[:2],
            [
                "JGU_ASSUME_GUARD status=fail unproved=1",
                "JGU_ASSUME_UNPROVED name=narrow proofs=reach",
            ],
        )

    def test_setup_assumes_belong_to_the_benchmark_only_after_setup_done(self) -> None:
        body = """
            hdl_assume top.env
            set premise [jgu::rigid k]
            {SETUP}
            assert -name target {b}
            prove -property target
            exit
            """
        out = self.run_scenario(
            body.replace("{SETUP}", 'puts "SETUP [jgu::setup_done]"')
        )
        self.assertIn("SETUP jgu_rigid_k", out)
        self.assertIn("JGU_ASSUME_SETUP name=jgu_rigid_k", out)
        self.assertEqual(self.verdict(), ["JGU_ASSUME_GUARD status=pass unproved=0"])
        self.run_scenario(body.replace("{SETUP}", ""))
        self.assertEqual(
            self.verdict()[:2],
            [
                "JGU_ASSUME_GUARD status=fail unproved=1",
                "JGU_ASSUME_UNPROVED name=jgu_rigid_k proofs=target",
            ],
        )

    def test_setup_done_is_once_and_before_the_first_prove(self) -> None:
        out = self.run_scenario(
            """
            jgu::setup_done
            puts "TWICE [catch {jgu::setup_done} message] $message"
            elaborate -top design
            assert -name target {b}
            prove -property target
            puts "LATE [catch {jgu::setup_done} message] $message"
            """
        )
        self.assertIn("TWICE 1 jgu::setup_done: the setup", out)
        self.assertIn("LATE 1 jgu::setup_done: call it before the first prove", out)

    def test_a_proof_from_before_an_elaboration_justifies_nothing_after_it(
        self,
    ) -> None:
        self.run_scenario(
            """
            jgu::lemma l1 {a}
            jgu::prove_node l1 {} Hp 60
            elaborate -top design
            jgu::lemma l1 {a}
            assert -name target {b}
            jgu::prove_node target {l1} Hp 60 target2
            exit
            """
        )
        self.assertEqual(
            self.verdict()[:2],
            [
                "JGU_ASSUME_GUARD status=fail unproved=1",
                "JGU_ASSUME_UNPROVED name=l1__twin proofs=target",
            ],
        )

    def test_converted_assume_needs_its_source_assert_proven(self) -> None:
        body = """
            assert -name src {a}
            assert -name target {b}
            {PROVE_SOURCE}
            assume -from_assert <embedded>::src
            prove -property target
            exit
            """
        self.run_scenario(body.replace("{PROVE_SOURCE}", "prove -property src"))
        self.assertEqual(self.verdict(), ["JGU_ASSUME_GUARD status=pass unproved=0"])
        self.run_scenario(body.replace("{PROVE_SOURCE}", ""))
        self.assertEqual(
            self.verdict()[:2],
            [
                "JGU_ASSUME_GUARD status=fail unproved=1",
                "JGU_ASSUME_UNPROVED name=src:assume proofs=target",
            ],
        )

    def test_reproving_under_a_new_assume_is_attributed_to_it(self) -> None:
        self.run_scenario(
            """
            assert -name target {b}
            prove -property target
            assume -name narrow {en}
            prove -property target
            exit
            """
        )
        self.assertEqual(self.verdict()[0], "JGU_ASSUME_GUARD status=fail unproved=1")


if __name__ == "__main__":
    unittest.main()
