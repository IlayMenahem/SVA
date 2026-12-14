"""Selection of the smallest 1-inductive DAG in minimize.py."""

import random
import sys
import unittest
from collections.abc import Mapping
from itertools import combinations, pairwise, product
from pathlib import Path
from typing import Any
from unittest import mock

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

import minimize as mz

Cost = tuple[int, int, int]
RANDOM_CASES = 300
RANDOM_SEED = 7
MANY_LEMMAS = 40


def sets(*groups: str) -> tuple[mz.Support, ...]:
    """Supports written as strings of one-letter lemma ids: ``sets("ab", "")``."""
    return tuple(frozenset(group) for group in groups)


def problem(
    supports: Mapping[str, tuple[mz.Support, ...]],
    declared: Mapping[str, str] | None = None,
) -> mz.Problem:
    """A problem with target ``t`` whose lemmas are the other keys of ``supports``."""
    return mz.Problem(
        target="t",
        lemmas=tuple(node for node in supports if node != "t"),
        supports=supports,
        declared={node: frozenset(deps) for node, deps in (declared or {}).items()},
    )


def reference_cost(case: mz.Problem) -> Cost | None:
    """Lowest (lemmas, edges, undeclared edges) over every acyclic DAG, by brute force."""
    best: Cost | None = None
    for size in range(len(case.lemmas) + 1):
        for kept in combinations(case.lemmas, size):
            nodes = ("t", *kept)
            options = [
                [s for s in case.supports.get(node, ()) if s <= set(kept)]
                for node in nodes
            ]
            for picked in product(*options):
                edges = dict(zip(nodes, picked))
                used = frozenset().union(*picked)
                if used != frozenset(kept) or not mz.is_acyclic(edges):
                    continue
                cost = (size, *mz.edge_cost(edges, case.declared))
                best = cost if best is None or cost < best else best
        if best is not None:
            return best

    return None


def random_problem(rng: random.Random) -> mz.Problem:
    """A random problem whose target needs at least one lemma."""
    lemmas = "abcde"[: rng.randint(1, 5)]

    def random_supports(node: str) -> tuple[mz.Support, ...]:
        others = [lemma for lemma in lemmas if lemma != node]
        smallest = 1 if node == "t" else 0
        drawn = [
            frozenset(
                rng.sample(others, rng.randint(min(smallest, len(others)), len(others)))
            )
            for _ in range(rng.randint(smallest, 3))
        ]

        return mz.minimal_sets(drawn)

    supports = {node: random_supports(node) for node in ("t", *lemmas)}
    declared = {
        node: "".join(rng.sample(lemmas, rng.randint(0, len(lemmas))))
        for node in supports
    }

    return problem(supports, declared)


class Selection(unittest.TestCase):
    def test_unused_lemmas_are_removed(self) -> None:
        case = problem({"t": sets("ab"), "a": sets(""), "b": sets(""), "c": sets("")})
        result = mz.minimize(case)
        assert result is not None
        self.assertEqual(set(result.edges), {"t", "a", "b"})
        self.assertEqual(result.edges["t"], frozenset("ab"))

    def test_paper_running_example_keeps_only_the_acyclic_msis(self) -> None:
        case = problem(
            {
                "t": sets("ab", "ac"),
                "a": sets(""),
                "b": sets("d", "f"),
                "c": sets("e"),
                "d": sets("be"),
                "e": sets("c"),
                "f": sets(""),
            }
        )
        self.assertEqual(mz.smallest_lemma_sets(case), [frozenset("abf")])

    def test_mutual_support_is_not_a_proof(self) -> None:
        case = problem({"t": sets("a"), "a": sets("b"), "b": sets("a")})
        self.assertIsNone(mz.minimize(case))
        self.assertEqual(mz.derive(frozenset("ab"), case.supports), frozenset())

    def test_cycle_is_avoided_when_an_acyclic_support_exists(self) -> None:
        case = problem(
            {"t": sets("a"), "a": sets("b"), "b": sets("a", "c"), "c": sets("")}
        )
        result = mz.minimize(case)
        assert result is not None
        self.assertEqual(set(result.edges), {"t", "a", "b", "c"})
        self.assertEqual(result.edges["b"], frozenset("c"))

    def test_the_smaller_of_two_target_supports_wins(self) -> None:
        case = problem(
            {"t": sets("ab", "c"), "a": sets(""), "b": sets(""), "c": sets("")}
        )
        result = mz.minimize(case)
        assert result is not None
        self.assertEqual(set(result.edges), {"t", "c"})
        self.assertEqual(result.alternatives, 1)

    def test_a_lemma_with_deep_support_costs_its_whole_chain(self) -> None:
        case = problem(
            {
                "t": sets("a", "bc"),
                "a": sets("d"),
                "d": sets("e"),
                "e": sets(""),
                "b": sets(""),
                "c": sets(""),
            }
        )
        result = mz.minimize(case)
        assert result is not None
        self.assertEqual(set(result.edges), {"t", "b", "c"})

    def test_ties_prefer_fewer_edges_then_declared_edges(self) -> None:
        supports = {"t": sets("ab"), "a": sets(""), "b": sets("a", "")}
        result = mz.minimize(problem(supports))
        assert result is not None
        self.assertEqual(result.edges["b"], frozenset())
        supports = {"t": sets("a", "b"), "a": sets(""), "b": sets("")}
        result = mz.minimize(problem(supports, {"t": "b"}))
        assert result is not None
        self.assertEqual(set(result.edges), {"t", "b"})
        self.assertEqual(result.alternatives, 2)

    def test_target_without_support_has_no_dag(self) -> None:
        self.assertIsNone(mz.minimize(problem({"t": sets(), "a": sets("")})))

    def test_target_inductive_alone_keeps_no_lemma(self) -> None:
        result = mz.minimize(problem({"t": sets(""), "a": sets("")}))
        assert result is not None
        self.assertEqual(dict(result.edges), {"t": frozenset()})

    def test_many_optional_lemmas_are_searched(self) -> None:
        lemmas = [f"l{i:02}" for i in range(MANY_LEMMAS)]
        case = mz.Problem(
            target="t",
            lemmas=tuple(lemmas),
            supports={
                "t": tuple(frozenset({lemma}) for lemma in lemmas),
                **{lemma: (frozenset(),) for lemma in lemmas},
            },
            declared={},
        )
        self.assertEqual(
            mz.smallest_lemma_sets(case), [frozenset({lemma}) for lemma in lemmas]
        )

    def test_a_long_chain_under_alternative_supports_is_kept_whole(self) -> None:
        chain = [f"l{i:02}" for i in range(MANY_LEMMAS)]
        supports = {
            "t": (frozenset({chain[0], "x"}), frozenset({chain[0], "y"})),
            **{a: (frozenset({b}),) for a, b in pairwise(chain)},
            chain[-1]: (frozenset(),),
            "x": (frozenset({"y"}),),
            "y": (frozenset(),),
        }
        result = mz.minimize(mz.Problem("t", (*chain, "x", "y"), supports, {}))
        assert result is not None
        self.assertEqual(set(result.edges), {"t", *chain, "y"})

    def test_support_that_cannot_be_derived_is_not_chosen(self) -> None:
        case = problem(
            {"t": sets("a", "b"), "a": sets(""), "b": sets("c"), "c": sets("b")}
        )
        self.assertEqual(mz.smallest_lemma_sets(case), [frozenset("a")])

    def test_search_over_too_many_support_choices_is_refused(self) -> None:
        case = problem({"t": sets("a", "b"), "a": sets(""), "b": sets("")})
        with (
            mock.patch.object(mz, "MAX_SEARCH_STATES", 1),
            self.assertRaises(ValueError),
        ):
            mz.smallest_lemma_sets(case)

    def test_greedy_edges_are_acyclic_and_supported(self) -> None:
        case = problem(
            {"t": sets("ab"), "a": sets("b", "c"), "b": sets("c"), "c": sets("")}
        )
        edges = mz.greedy_edges(frozenset("abc"), case)
        self.assertTrue(mz.is_acyclic(edges))
        self.assertEqual(edges["a"], frozenset("c"))

    def test_random_problems_match_brute_force(self) -> None:
        rng = random.Random(RANDOM_SEED)
        solved = 0
        for _ in range(RANDOM_CASES):
            case = random_problem(rng)
            result = mz.minimize(case)
            expected = reference_cost(case)
            if result is None:
                self.assertIsNone(expected, case)
                continue
            solved += 1
            self.assertTrue(mz.is_acyclic(result.edges), case)
            for node, support in result.edges.items():
                self.assertIn(support, case.supports[node], case)
            cost = (len(result.edges) - 1, *mz.edge_cost(result.edges, case.declared))
            self.assertEqual(cost, expected, case)
        self.assertGreater(solved, RANDOM_CASES // 10)


class Supports(unittest.TestCase):
    def test_minimal_sets_drop_supersets(self) -> None:
        self.assertEqual(mz.minimal_sets(sets("ab", "a", "c", "a")), sets("a", "c"))

    def test_group_supports_cover_every_member(self) -> None:
        self.assertEqual(
            mz.group_supports([sets("a"), sets("b", "ac")]), sets("ab", "ac")
        )
        self.assertEqual(mz.group_supports([sets("a"), sets()]), ())
        self.assertEqual(mz.group_supports([sets("a"), sets("a")]), sets("a"))

    def test_table_supports_are_the_minimal_k1_subsets(self) -> None:
        node = {"id": "t", "deps": ["a", "b", "c"]}
        table = {
            "t": {
                "": {"k": None},
                "a": {"k": 3},
                "c": {"k": 1},
                "a,b": {"k": 1},
                "a,c": {"k": 1},
                "a,b,c": {"k": 1},
            }
        }
        self.assertEqual(mz.table_supports(node, table), sets("c", "ab"))

    def test_problem_from_minsup_merges_group_members(self) -> None:
        nodes: list[dict[str, Any]] = [
            {"id": "t", "deps": ["d_k"]},
            {"id": "d_k", "deps": ["a"], "members": ["d_0", "d_1"]},
            {"id": "a", "deps": []},
            {"id": "b", "deps": []},
        ]
        results = [
            {"node": "t", "supports": [["d_k"]]},
            {"node": "d_0", "supports": [["a"], ["b"]]},
            {"node": "d_1", "supports": [["b"]]},
            {"node": "a", "supports": [[]]},
            {"node": "b", "supports": [[]]},
        ]
        case = mz.problem_from_minsup(nodes, "t", results)
        self.assertEqual(case.supports["d_k"], (frozenset({"b"}),))
        result = mz.minimize(case)
        assert result is not None
        self.assertEqual(set(result.edges), {"t", "d_k", "b"})
        document = mz.report("x", "rewire", case, result)
        self.assertEqual(document["lemmas_before"], 2)
        self.assertEqual(document["removed"], ["a"])
        self.assertEqual(document["new_edges"], 1)
        with self.assertRaises(ValueError):
            mz.problem_from_minsup(nodes, "t", results[:-1])

    def test_supports_through_lemmas_outside_the_dag_are_dropped(self) -> None:
        nodes: list[dict[str, Any]] = [
            {"id": "t", "deps": ["a"]},
            {"id": "a", "deps": []},
        ]
        results = [
            {"node": "t", "supports": [["a"], ["other"]], "checks": []},
            {"node": "a", "supports": [[]], "checks": [{"status": "unknown"}]},
            {"node": "other", "supports": [[]], "checks": []},
        ]
        case = mz.problem_from_minsup(nodes, "t", results)
        self.assertEqual(case.supports["t"], (frozenset({"a"}),))
        self.assertEqual(mz.incomplete_nodes(nodes, results), ["a"])

    def test_own_limits_names_the_drawn_nodes_swept_with_another_limit(self) -> None:
        nodes: list[dict[str, Any]] = [{"id": "a", "deps": []}, {"id": "b", "deps": []}]
        results: list[dict[str, Any]] = [
            {"node": "a"},
            {"node": "b", "limit_s": 300},
            {"node": "not_drawn", "limit_s": 300},
        ]
        self.assertEqual(mz.own_limits(nodes, results), {"b": 300})

    def test_problem_from_timed_takes_a_family_as_one_node(self) -> None:
        nodes: list[dict[str, Any]] = [
            {"id": "t", "deps": ["d_k"]},
            {"id": "d_k", "deps": ["a"], "members": ["d_0", "d_1"]},
            {"id": "a", "deps": []},
        ]
        results = [
            {"node": "t", "supports": [["d_k"], ["a"], ["a", "d_k"], ["other"]]},
            {"node": "d_k", "supports": [["a"]]},
            {"node": "a", "supports": [[]]},
        ]
        case = mz.problem_from_timed(nodes, "t", results)
        self.assertEqual(case.supports["t"], sets("a") + (frozenset({"d_k"}),))
        result = mz.minimize(case)
        assert result is not None
        self.assertEqual(dict(result.edges), {"t": frozenset("a"), "a": frozenset()})
        with self.assertRaises(ValueError):
            mz.problem_from_timed(nodes, "t", results[:-1])

    def test_proof_times_come_from_the_check_that_passed_with_the_support(self) -> None:
        result = {
            "node": "d_k",
            "members": [
                {"id": "d_0", "base_s": 0.5, "budget_s": 1.0},
                {"id": "d_1", "base_s": 1.5, "budget_s": 3.0},
            ],
            "checks": [
                {"assumed": ["a", "b"], "status": "pass", "time_s": 2.0},
                {"assumed": ["a"], "status": "unknown", "time_s": 4.0},
                {"assumed": ["b"], "status": "pass", "time_s": 2.5},
            ],
        }
        self.assertEqual(
            mz.proof_times(result, {"b"}),
            {"base_s": 2.0, "budget_s": 4.0, "time_s": 2.5},
        )
        with self.assertRaises(ValueError):
            mz.proof_times(result, {"a"})
        self.assertTrue(mz.measured_under(result, {"b"}))
        self.assertFalse(mz.measured_under(result, {"a"}))
        self.assertFalse(mz.measured_under(result, set()))

    def test_with_needs_adds_the_needed_lemmas_to_every_support_of_the_node(
        self,
    ) -> None:
        case = problem({"t": sets("a", "b"), "a": sets(""), "b": sets("")})
        needed = mz.with_needs(case, {"t": ["b"]})
        self.assertEqual(needed.supports["t"], sets("b"))
        self.assertEqual(needed.supports["a"], sets(""))
        self.assertEqual(mz.with_needs(case, {}), case)
        result = mz.minimize(needed)
        assert result is not None
        self.assertEqual(result.edges["t"], frozenset("b"))

    def test_beyond_depth_names_the_needed_lemmas_no_kept_support_holds(self) -> None:
        case = problem(
            {"t": sets("a", "b"), "a": sets(""), "b": sets(""), "c": sets("")}
        )
        edges = {"t": frozenset("ac"), "a": frozenset(), "c": frozenset()}
        self.assertEqual(mz.beyond_depth(case, edges, {"t": ["a", "c"]}), {"t": ["c"]})
        self.assertEqual(mz.beyond_depth(case, edges, {"t": ["a"]}), {})
        self.assertEqual(mz.beyond_depth(case, edges, {"b": ["c"]}), {})

    def test_with_needs_rejects_a_node_or_a_lemma_outside_the_dag(self) -> None:
        case = problem({"t": sets("a"), "a": sets("")})
        with self.assertRaises(ValueError):
            mz.with_needs(case, {"t": ["z"]})
        with self.assertRaises(ValueError):
            mz.with_needs(case, {"z": ["a"]})


class Report(unittest.TestCase):
    def test_maximal_sets_drop_proper_subsets_and_repeats(self) -> None:
        found = mz.maximal_sets(
            [frozenset("a"), frozenset("ab"), frozenset("c"), frozenset("ab")]
        )
        self.assertEqual(found, (frozenset("ab"), frozenset("c")))

    def test_depth_finding_of_a_node_with_a_depth(self) -> None:
        result = {
            "node": "n",
            "declared": ["a", "b"],
            "members": [{"id": "n", "k": 2}],
            "supports": [["a"], ["b", "undrawn"]],
            "checks": [
                {"assumed": ["a", "b"], "status": "pass"},
                {"assumed": ["b"], "status": "fail"},
                {"assumed": [], "status": "fail"},
                {"assumed": ["c"], "status": "unknown"},
            ],
        }
        self.assertEqual(
            mz.depth_finding(result, [], 4, frozenset("abc")),
            {"k": 2, "passed": [["a"]], "failed": [["b"]], "open": [["c"]]},
        )

    def test_depth_finding_keeps_the_declared_lemmas_as_passed(self) -> None:
        result = {
            "node": "n",
            "declared": ["a", "b"],
            "members": [{"id": "n", "k": 1}],
            "supports": [["c"]],
            "checks": [],
        }
        self.assertEqual(
            mz.depth_finding(result, [], 4, frozenset("abc"))["passed"],
            [["c"], ["a", "b"]],
        )

    def test_depth_finding_of_members_with_different_depths_has_no_failed_sets(
        self,
    ) -> None:
        result = {
            "node": "n_k",
            "declared": ["a"],
            "members": [{"id": "n_0", "k": 1}, {"id": "n_1", "k": 2}],
            "supports": [["a"]],
            "checks": [{"assumed": [], "status": "fail"}],
        }
        self.assertEqual(
            mz.depth_finding(result, [], 4, frozenset("a")),
            {"k": 2, "passed": [["a"]], "failed": [], "open": []},
        )

    def test_depth_finding_of_a_node_whose_step_fails_at_every_depth(self) -> None:
        result = {
            "node": "n",
            "declared": ["a"],
            "members": [{"id": "n", "k": None}],
            "supports": [[]],
            "checks": [{"assumed": [], "status": "pass"}],
        }
        steps = [{"id": "n", "status": "cex", "k": k} for k in (1, 2, 3)]
        own_proof = {"id": "n", "status": "proven", "k": None}
        self.assertEqual(
            mz.depth_finding(result, [*steps, own_proof], 3, frozenset("a")),
            {"k": 3, "passed": [], "failed": [["a"]], "open": [], "proved": [[]]},
        )
        self.assertIsNone(mz.depth_finding(result, steps, 4, frozenset("a")))
        self.assertIsNone(mz.depth_finding(result, [own_proof], 3, frozenset("a")))

    def test_depth_finding_of_an_unsettled_node_names_no_proved_set(self) -> None:
        result = {
            "node": "n",
            "declared": ["a"],
            "members": [{"id": "n", "k": None}],
            "supports": [["a"]],
            "checks": [],
            "settled": False,
        }
        steps = [{"id": "n", "status": "cex", "k": k} for k in (1, 2)]
        self.assertEqual(
            mz.depth_finding(result, steps, 2, frozenset("a")),
            {"k": 2, "passed": [], "failed": [["a"]], "open": [], "proved": []},
        )

    def test_target_node_of_a_sweep_gets_the_id_of_the_ledger(self) -> None:
        measured = {
            "kmax": 4,
            "results": [{"node": "target", "supports": [["a"]]}, {"node": "a"}],
        }
        renamed = mz.with_target(measured, "top.t")
        self.assertEqual([r["node"] for r in renamed["results"]], ["top.t", "a"])
        self.assertEqual(renamed["kmax"], 4)
        self.assertEqual(mz.with_target(measured, "target"), measured)

    def test_node_is_settled_unless_the_sweep_says_otherwise(self) -> None:
        self.assertTrue(mz.is_settled({"node": "n"}))
        self.assertTrue(mz.is_settled({"node": "n", "settled": True}))
        self.assertFalse(mz.is_settled({"node": "n", "settled": False}))

    def test_depth_findings_leave_out_nodes_without_one(self) -> None:
        measured = {
            "kmax": 2,
            "proofs": [],
            "results": [
                {
                    "node": "t",
                    "declared": ["h"],
                    "members": [{"id": "t", "k": 1}],
                    "supports": [["h"]],
                    "checks": [{"assumed": [], "status": "fail"}],
                },
                {
                    "node": "h",
                    "declared": [],
                    "members": [{"id": "h", "k": None}],
                    "supports": [[]],
                    "checks": [],
                },
            ],
        }
        nodes = [{"id": "t", "deps": ["h"]}, {"id": "h", "deps": []}]
        self.assertEqual(
            mz.depth_findings(measured, nodes),
            {"t": {"k": 1, "passed": [["h"]], "failed": [[]], "open": []}},
        )

    def test_not_one_inductive_names_the_unsupported_nodes(self) -> None:
        case = problem({"t": sets(), "a": sets("")}, {"t": "a"})
        document = mz.report("x", "declared", case, mz.minimize(case))
        self.assertEqual(document["status"], "not_one_inductive")
        self.assertEqual(document["unsupported"], ["t"])
        self.assertIn("no support for t", mz.summary_line(document))

    def test_counts_before_and_after(self) -> None:
        case = problem(
            {"t": sets("a"), "a": sets(""), "b": sets("")},
            {"t": "ab", "a": "", "b": ""},
        )
        document = mz.report("x", "declared", case, mz.minimize(case))
        self.assertEqual((document["lemmas_before"], document["lemmas_after"]), (2, 1))
        self.assertEqual((document["edges_before"], document["edges_after"]), (2, 1))
        self.assertEqual(document["removed"], ["b"])
        self.assertIn("lemmas  2 -> 1", mz.summary_line(document))


if __name__ == "__main__":
    unittest.main()
