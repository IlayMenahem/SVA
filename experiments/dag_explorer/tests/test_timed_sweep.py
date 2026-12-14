"""Planning of a support sweep (timed_sweep.py)."""

import sys
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

import timed_sweep as ts

GROUPS = {"s_k": r"^s\d$", "c_k": r"^c\d$"}
TARGET = "top.t1"
CERTIFICATE = """aux {obs.sv}
lemma s0 {x == y} {} {} {{N} 3600}
lemma a {p |-> {q, r}} {} {stopat m.sig} {{Hp} 300}
lemma c1 {u} {s0} {} {{N} 300}
lemma c2 {v} {c1 a} {} {{N} 300}
target top.t0 {} {} {{Hp N} 900}
target top.t1 {c2 a} {stopat m.sig} {{N} 600}
"""
BUDGET = ts.Budget(scope="declared", max_checks=7, kmax=3, limit_s=45)


class DeclaredParents(unittest.TestCase):
    def test_families_are_nodes_and_their_inner_parents_are_left_out(self) -> None:
        self.assertEqual(
            ts.declared_parents(CERTIFICATE, GROUPS, TARGET),
            {"s_k": set(), "a": set(), "c_k": {"s_k", "a"}, "target": {"c_k", "a"}},
        )

    def test_target_without_parents_is_not_a_node(self) -> None:
        self.assertNotIn("top.t0", ts.declared_parents(CERTIFICATE, GROUPS, TARGET))


class PlanSessions(unittest.TestCase):
    def test_nodes_without_parents_share_a_session_and_hosts_take_turns(self) -> None:
        parents = {"s_k": set(), "a": set(), "c_k": {"s_k"}, "target": {"c_k"}}
        self.assertEqual(
            ts.plan_sessions(parents, ["h1", "h2"]),
            [
                ts.Session("base", "h1", ("s_k", "a")),
                ts.Session("c_k", "h2", ("c_k",)),
                ts.Session("target", "h1", ("target",)),
            ],
        )

    def test_no_shared_session_when_every_node_has_parents(self) -> None:
        sessions = ts.plan_sessions({"target": {"a"}}, ["h1"])
        self.assertEqual(sessions, [ts.Session("target", "h1", ("target",))])


class SessionScript(unittest.TestCase):
    def script(self) -> str:
        return ts.session_script(
            "/tmp/b",
            ts.Session("c_k", "h1", ("c_k",)),
            "rvf/setup.tcl",
            ["RVF_SRC_ROOT=../../rvf/src"],
            GROUPS,
            TARGET,
            BUDGET,
        )

    def test_session_runs_in_its_own_directory_and_records_its_exit(self) -> None:
        script = self.script()
        self.assertTrue(
            script.startswith("mkdir -p /tmp/b/run/c_k && cd /tmp/b/run/c_k")
        )
        self.assertTrue(script.endswith("echo $? > exit_code)"))

    def test_budget_nodes_and_settings_reach_the_driver(self) -> None:
        script = self.script()
        for assignment in (
            "CHECK_SETUP=/tmp/b/rvf/setup.tcl",
            "CHECK_CERT=/tmp/b/cert/1/certificate.tcl",
            "TIMED_OUT=/tmp/b/run/c_k/timed.json",
            "TIMED_NODES=c_k",
            "TIMED_TARGET=top.t1",
            "TIMED_SCOPE=declared",
            "TIMED_MAX_CHECKS=7",
            "TIMED_KMAX=3",
            "TIMED_LIMIT_S=45",
            "RVF_SRC_ROOT=../../rvf/src",
        ):
            self.assertIn(f" {assignment} ", script)

    def test_group_patterns_are_quoted_for_the_shell(self) -> None:
        self.assertIn(r"TIMED_GROUPS='s_k=^s\d$ c_k=^c\d$'", self.script())


class Merge(unittest.TestCase):
    def test_results_and_proofs_of_the_sessions_are_joined_with_the_budget(
        self,
    ) -> None:
        merged = ts.merge(
            [
                {"results": [{"node": "a"}], "proofs": [{"id": "a"}]},
                {"results": [{"node": "c_k"}], "proofs": [{"id": "c1"}, {"id": "c2"}]},
            ],
            BUDGET,
        )
        self.assertEqual(
            merged,
            {
                "kmax": 3,
                "limit_s": 45,
                "scope": "declared",
                "results": [{"node": "a"}, {"node": "c_k"}],
                "proofs": [{"id": "a"}, {"id": "c1"}, {"id": "c2"}],
            },
        )


if __name__ == "__main__":
    unittest.main()
