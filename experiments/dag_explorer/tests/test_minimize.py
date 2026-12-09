"""Selection of the smallest 1-inductive DAG in minimize.py."""

import random
import sys
import unittest
from collections.abc import Mapping
from itertools import combinations, product
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

import minimize as mz

Cost = tuple[int, int, int]
RANDOM_CASES = 300
RANDOM_SEED = 7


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

    def test_too_many_lemmas_are_refused(self) -> None:
        lemmas = [f"l{i}" for i in range(mz.MAX_LEMMAS + 1)]
        case = mz.Problem(
            target="t",
            lemmas=tuple(lemmas),
            supports={"t": (frozenset(lemmas),), **{l: (frozenset(),) for l in lemmas}},
            declared={},
        )
        with self.assertRaises(ValueError):
            mz.minimize(case)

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


class Report(unittest.TestCase):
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
