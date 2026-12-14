"""Planning of a support sweep (timed_sweep.py)."""

import sys
import unittest
from pathlib import Path
from typing import Any, ClassVar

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
    def test_ledger_target_is_matched_by_name_or_by_its_last_part(self) -> None:
        targets = ["top.chk._assert_1", "top.chk._assert_16"]
        self.assertEqual(
            ts.certificate_target(targets, "top.chk._assert_16"), "top.chk._assert_16"
        )
        self.assertEqual(
            ts.certificate_target(targets, "assert_1"), "top.chk._assert_1"
        )
        self.assertEqual(
            ts.certificate_target(["top.chk._assert_3"], "target"), "top.chk._assert_3"
        )

    def test_ledger_target_that_fits_no_single_target_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            ts.certificate_target(["top.chk._assert_1", "top.chk._assert_2"], "target")
        with self.assertRaises(ValueError):
            ts.certificate_target(["a.chk._assert_1", "b.chk._assert_1"], "assert_1")

    def test_only_the_nodes_under_the_target_are_swept(self) -> None:
        parents = {"target": {"a"}, "a": set(), "b": set(), "top.other": {"b"}}
        self.assertEqual(ts.proof_of_target(parents), {"target": {"a"}, "a": set()})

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

    def test_bounded_session_takes_a_slot_that_jasper_does_not_inherit(self) -> None:
        self.assertNotIn("flock", self.script())
        bounded = ts.session_script(
            "/tmp/b",
            ts.Session("c_k", "h1", ("c_k",)),
            "rvf/setup.tcl",
            [],
            GROUPS,
            TARGET,
            ts.Budget(scope="declared", max_checks=7, slots=3),
        )
        waiting, running = bounded.split("env -i")
        self.assertIn("for slot in $(seq 3)", waiting)
        self.assertIn("flock -n 9 && break 2", waiting)
        self.assertIn(ts.SLOTS_DIR, waiting)
        self.assertIn("9>&-", running)
        self.assertTrue(running.endswith("echo $? > exit_code)"))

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


class Retried(unittest.TestCase):
    SWEPT: ClassVar[dict[str, Any]] = {
        "kmax": 4,
        "limit_s": 60,
        "scope": "ancestors",
        "results": [
            {"node": "a", "members": [{"id": "a"}], "settled": True},
            {"node": "c_k", "members": [{"id": "c1"}], "settled": False},
        ],
        "proofs": [{"id": "a", "k": 1}, {"id": "c1", "k": None}],
    }
    AGAIN: ClassVar[dict[str, Any]] = {
        "kmax": 4,
        "limit_s": 300,
        "scope": "ancestors",
        "results": [
            {"node": "c_k", "members": [{"id": "c1"}, {"id": "c2"}], "settled": True}
        ],
        "proofs": [{"id": "c1", "k": None}, {"id": "c2", "k": None}],
    }

    def test_retried_node_replaces_the_first_result_and_carries_its_limit(self) -> None:
        merged = ts.with_retried(self.SWEPT, self.AGAIN)
        self.assertEqual(
            merged["results"],
            [
                self.SWEPT["results"][0],
                {**self.AGAIN["results"][0], "limit_s": 300},
            ],
        )
        self.assertEqual((merged["limit_s"], merged["kmax"]), (60, 4))

    def test_proofs_of_a_retried_node_are_replaced(self) -> None:
        merged = ts.with_retried(self.SWEPT, self.AGAIN)
        self.assertEqual(merged["proofs"], [{"id": "a", "k": 1}, *self.AGAIN["proofs"]])

    def test_retrying_twice_keeps_one_result_per_node(self) -> None:
        once = ts.with_retried(self.SWEPT, self.AGAIN)
        twice = ts.with_retried(once, {**self.AGAIN, "limit_s": 600})
        self.assertEqual([r["node"] for r in twice["results"]], ["a", "c_k"])
        self.assertEqual(twice["results"][1]["limit_s"], 600)
        self.assertEqual(len(twice["proofs"]), 3)


if __name__ == "__main__":
    unittest.main()
