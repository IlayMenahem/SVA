"""Run minsup.tcl on top of jglib.tcl and kind.tcl in tclsh against stub Jasper commands."""

import json
import shutil
import subprocess
import unittest
from typing import Any

from support import KIND_TCL, MINSUP_TCL, TempDirTest
from test_kind_tcl import session_script

OVERLAYS = (KIND_TCL, MINSUP_TCL)
TCLSH_PATH = "/usr/bin:/bin:/opt/homebrew/bin"
LEMMAS = "a b c d_1 d_2"
GROUPS = r"d_k=^d_\d+$"

# The stub prover passes a k = 1 check of a node when some rule {required 1} of the node has
# all of its required lemmas enabled.
SCENARIO = """
elaborate -top t
jgu::dag_init
foreach lemma {{{lemmas}}} {{ jgu::lemma $lemma x }}
assert -name target x
cover -name cov x
set ::rules(target) {{{rules}}}
jgu::prove_node target {{{declared}}} Hp 9 ledger_target
jgu::prove_node cov {{}} Ht 9
jgu::finish
"""


def scenario(rules: str, declared: str = "a b", lemmas: str = LEMMAS) -> str:
    return SCENARIO.format(lemmas=lemmas, rules=rules, declared=declared)


def implied(check: dict[str, Any], earlier: list[dict[str, Any]]) -> bool:
    """True when the answer of ``check`` follows from an earlier check by monotonicity."""
    assumed = set(check["assumed"])

    return any(
        (old["status"] == "pass" and set(old["assumed"]) <= assumed)
        or (old["status"] != "pass" and assumed <= set(old["assumed"]))
        for old in earlier
    )


@unittest.skipUnless(shutil.which("tclsh"), "tclsh not installed")
class MinsupOverlay(TempDirTest):
    def run_scenario(self, text: str, **env: str) -> dict[str, Any]:
        script = self.write("scenario.tcl", session_script(OVERLAYS, text))
        (self.tmp / "out").mkdir(exist_ok=True)
        run = subprocess.run(
            ["tclsh", str(script)],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env={"PATH": TCLSH_PATH, **env},
            check=False,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.stdout = run.stdout
        data: dict[str, Any] = json.loads(
            (self.tmp / "minsup-results.json").read_text()
        )
        self.assertEqual(
            data, json.loads((self.tmp / "out" / "minsup-results.json").read_text())
        )

        return data

    def target(self, data: dict[str, Any]) -> dict[str, Any]:
        (result,) = [r for r in data["results"] if r["node"] == "ledger_target"]

        return result

    def test_every_minimal_support_is_found(self) -> None:
        data = self.run_scenario(scenario("{a b} 1 {c} 1 {a} 3 {a b c} 1"))
        result = self.target(data)
        self.assertEqual(result["candidates"], ["a", "b", "c", "d_1", "d_2"])
        self.assertEqual(result["declared"], ["a", "b"])
        self.assertEqual(sorted(result["supports"]), [["a", "b"], ["c"]])

    def test_unique_support_inside_the_declared_dependencies_costs_them_plus_two(
        self,
    ) -> None:
        for declared in ("a b", "a b c", "a b c d_1 d_2"):
            result = self.target(self.run_scenario(scenario("{a b} 1", declared)))
            self.assertEqual(result["supports"], [["a", "b"]])
            self.assertLessEqual(len(result["checks"]), len(declared.split()) + 2)

    def test_node_without_declared_dependencies_inductive_alone_costs_one_check(
        self,
    ) -> None:
        result = self.target(self.run_scenario(scenario("{} 1", declared="")))
        self.assertEqual(result["supports"], [[]])
        self.assertEqual([c["assumed"] for c in result["checks"]], [[]])

    def test_supports_outside_the_declared_dependencies_are_found(self) -> None:
        result = self.target(self.run_scenario(scenario("{c d_1} 1", declared="a")))
        self.assertEqual(result["supports"], [["c", "d_1"]])

    def test_no_check_is_repeated_or_implied_by_an_earlier_one(self) -> None:
        for rules in ("{a b} 1 {c} 1", "{a} 1 {b} 1 {c} 1 {d_1 d_2} 1", "{} 1", "{} 7"):
            for declared in ("a b", "", "c d_1"):
                checks = self.target(self.run_scenario(scenario(rules, declared)))[
                    "checks"
                ]
                for index, check in enumerate(checks):
                    self.assertFalse(
                        implied(check, checks[:index]), (rules, declared, check)
                    )

    def test_supports_are_minimal_and_complete_against_the_rules(self) -> None:
        rules = "{a b} 1 {b c} 1 {a c d_1} 1 {d_2} 1 {a b c} 1"
        for declared in ("a b", "", "d_2", "a b c d_1 d_2"):
            result = self.target(self.run_scenario(scenario(rules, declared)))
            self.assertEqual(
                sorted(result["supports"]),
                [["a", "b"], ["a", "c", "d_1"], ["b", "c"], ["d_2"]],
                declared,
            )

    def test_node_without_support_costs_one_check(self) -> None:
        result = self.target(self.run_scenario(scenario("{} 2 {a b} 3")))
        self.assertEqual(result["supports"], [])
        self.assertEqual(
            [(c["assumed"], c["status"]) for c in result["checks"]],
            [(["a", "b", "c", "d_1", "d_2"], "cex")],
        )

    def test_node_inductive_alone_has_the_empty_support(self) -> None:
        result = self.target(self.run_scenario(scenario("{} 1")))
        self.assertEqual(result["supports"], [[]])

    def test_timeout_counts_as_failing_and_is_reported(self) -> None:
        result = self.target(self.run_scenario(scenario("{} slow")))
        self.assertEqual(result["supports"], [])
        self.assertEqual([c["status"] for c in result["checks"]], ["unknown"])

    def test_group_is_one_candidate_and_excluded_from_its_own_members(self) -> None:
        text = scenario("{d_1 d_2} 1 {a d_1} 1").replace(
            "jgu::prove_node cov",
            "set ::rules(d_1) {{a d_2} 1 {b} 1}\n"
            "jgu::prove_node d_1 {a} Hp 9\n"
            "jgu::prove_node cov",
        )
        data = self.run_scenario(text, KIND_GROUPS=GROUPS)
        target = self.target(data)
        self.assertEqual(target["candidates"], ["a", "b", "c", "d_k"])
        self.assertEqual(target["supports"], [["d_k"]])
        (member,) = [r for r in data["results"] if r["node"] == "d_1"]
        self.assertEqual(member["candidates"], ["a", "b", "c"])
        self.assertEqual(member["supports"], [["b"]])

    def test_only_k1_checks_are_run(self) -> None:
        self.run_scenario(scenario("{a b} 1 {c} 2"))
        proves = [
            line for line in self.stdout.splitlines() if line.startswith("CALL prove")
        ]
        self.assertTrue(proves)
        self.assertEqual({line.split()[-1] for line in proves}, {"1"})

    def test_enabled_twins_are_restored_after_a_node(self) -> None:
        text = scenario("{c} 1").replace(
            "jgu::prove_node target {a b} Hp 9 ledger_target",
            "assume -enable a__twin\njgu::prove [list target] Hp 9",
        )
        self.run_scenario(text)
        assumes = [
            line.removeprefix("CALL assume ")
            for line in self.stdout.splitlines()
            if line.startswith("CALL assume -")
        ]
        self.assertEqual(
            assumes[-len(LEMMAS.split()) :],
            [
                "-enable a__twin",
                "-disable b__twin",
                "-disable c__twin",
                "-disable d_1__twin",
                "-disable d_2__twin",
            ],
        )

    def test_lemmas_of_an_earlier_elaboration_are_not_candidates(self) -> None:
        text = scenario("{c} 1").replace(
            "jgu::prove_node cov",
            "elaborate -top t\n"
            "foreach lemma {x y} { jgu::lemma $lemma x }\n"
            "assert -name second x\n"
            "set ::rules(second) {{y} 1}\n"
            "jgu::prove_node second {x y} Hp 9\n"
            "jgu::prove_node cov",
        )
        data = self.run_scenario(text)
        (second,) = [r for r in data["results"] if r["node"] == "second"]
        self.assertEqual(second["candidates"], ["x", "y"])
        self.assertEqual(second["supports"], [["y"]])

    def test_nodes_restrict_the_sweep(self) -> None:
        text = scenario("{a b} 1").replace(
            "jgu::prove_node cov", "jgu::prove_node a {} Hp 9\njgu::prove_node cov"
        )
        data = self.run_scenario("set ::rules(a) {{} 1}\n" + text, KIND_NODES="a")
        self.assertEqual([r["node"] for r in data["results"]], ["a"])

    def test_many_candidates_cost_no_more_than_the_declared_dependencies(self) -> None:
        lemmas = " ".join(f"l{i}" for i in range(40))
        result = self.target(
            self.run_scenario(scenario("{l3 l7} 1", "l3 l7 l9", lemmas))
        )
        self.assertEqual(result["supports"], [["l3", "l7"]])
        self.assertLessEqual(len(result["checks"]), 5)

    def test_several_supports_among_many_candidates_are_all_found(self) -> None:
        lemmas = " ".join(f"l{i}" for i in range(20))
        rules = "{l0 l1} 1 {l1 l2 l3} 1 {l19} 1"
        result = self.target(self.run_scenario(scenario(rules, "l0 l1", lemmas)))
        self.assertEqual(
            sorted(result["supports"]), [["l0", "l1"], ["l1", "l2", "l3"], ["l19"]]
        )

    def test_too_many_candidates_are_refused(self) -> None:
        lemmas = " ".join(f"l{i}" for i in range(65))
        body = scenario("{} 1", declared="", lemmas=lemmas)
        script = self.write("many.tcl", session_script(OVERLAYS, body))
        run = subprocess.run(
            ["tclsh", str(script)],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env={"PATH": TCLSH_PATH},
            check=False,
        )
        self.assertIn("group lemma families", run.stderr)
        self.assertFalse((self.tmp / "minsup-results.json").exists())


if __name__ == "__main__":
    unittest.main()
