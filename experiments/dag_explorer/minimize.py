"""Find the smallest proof DAG in which every node is still 1-inductive.

A node is 1-inductive under a set of lemmas when its k = 1 induction step passes with those
lemmas assumed on every cycle. The input gives, per node, its minimal supports: the minimal
lemma sets under which it is 1-inductive. The output keeps the fewest lemmas such that the
target and every kept lemma has a support among the kept lemmas and the supports form an
acyclic graph; ties are broken by the fewest edges, then by the fewest edges that the
original DAG did not declare.

Three sources of minimal supports:

    --scope declared   the k tables of the explorer (kind/ and reasoned/); a support is a
                       subset of the node's declared dependencies. Needs no Jasper run.
    --scope rewire     minsup/<instance>.json written by `kind_sweep.py --mode minsup`; a
                       support may use any other lemma.
    --scope timed      induction/<instance>.json written by `timed_sweep.py`: a node is
                       supported by a lemma set under which it keeps its induction depth
                       (the check of timed.tcl).

Usage::

    /opt/homebrew/bin/python3.12 minimize.py --scope declared [--instances ex15,fifo_ref-16]

Each instance is written to <run>/dag-explorer-data/minimized/<scope>/<instance>.json.
With `--scope timed --supports NAME` the supports are read from NAME/ and the instance is
written to minimized/NAME/.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import combinations, product
from math import prod
from pathlib import Path
from typing import Any

import build_site

Json = dict[str, Any]
Support = frozenset[str]

HERE = Path(__file__).resolve().parent
MAX_SEARCH_STATES = 1_000_000
MAX_EDGE_CHOICES = 100_000
ONE_INDUCTIVE = build_site.ONE_INDUCTIVE
SCOPES = ("declared", "rewire", "timed")
MINSUP_DIR = "minsup"
TIMED_DIR = "induction"
TIMED_TARGET = "target"
BUDGET_KEYS = ("kmax", "limit_s")
OWN_LIMIT = "limit_s"
NEEDS_KEY = "checker_needs"
OUTPUT_DIR = build_site.MINIMIZED_DIR
PASS = "pass"
FAIL = "fail"
UNKNOWN = "unknown"
COUNTEREXAMPLE = "cex"


@dataclass(frozen=True)
class Problem:
    """One proof DAG and the minimal supports of its nodes.

    Attributes:
        target: id of the target node.
        lemmas: ids of the lemma nodes that may be kept, in ledger order.
        supports: node id -> its minimal supports (each a set of lemma ids). A node that is
            missing or maps to an empty tuple is never 1-inductive.
        declared: node id -> the dependencies of the original DAG.
    """

    target: str
    lemmas: tuple[str, ...]
    supports: Mapping[str, tuple[Support, ...]]
    declared: Mapping[str, Support]


@dataclass(frozen=True)
class Minimized:
    """A smallest 1-inductive DAG.

    Attributes:
        edges: kept node id -> the support chosen for it; the keys are the target and the
            kept lemmas.
        alternatives: number of lemma sets of the same smallest size, this one included.
    """

    edges: Mapping[str, Support]
    alternatives: int


def minimal_sets(sets: Iterable[Support]) -> tuple[Support, ...]:
    """Return the sets that contain no other given set, smallest first.

    Example: ``minimal_sets([{a, b}, {a}, {c}])`` is ``({a}, {c})``.
    """
    kept: list[Support] = []
    for candidate in sorted(set(sets), key=lambda item: (len(item), sorted(item))):
        if not any(smaller <= candidate for smaller in kept):
            kept.append(candidate)

    return tuple(kept)


def group_supports(members: Sequence[Sequence[Support]]) -> tuple[Support, ...]:
    """Return the minimal supports of a group: the minimal sets that support every member.

    Args:
        members: the minimal supports of each member.

    Example: members supported by ``[{a}]`` and ``[{b}, {a, c}]`` give ``({a, b}, {a, c})``.
    """
    merged: tuple[Support, ...] = (frozenset(),)
    for supports in members:
        merged = minimal_sets(left | right for left in merged for right in supports)

    return merged


def supported_by(supports: Sequence[Support], available: Support) -> bool:
    """True when some support lies inside ``available``."""
    return any(support <= available for support in supports)


def derive(lemmas: Support, supports: Mapping[str, Sequence[Support]]) -> Support:
    """Return the lemmas of ``lemmas`` that an acyclic choice of supports can justify.

    This is a least fixpoint: a lemma is added once one of its supports is already derived,
    so lemmas that only support each other in a cycle are left out.
    """
    derived: Support = frozenset()
    while True:
        added = frozenset(
            lemma
            for lemma in lemmas - derived
            if supported_by(supports.get(lemma, ()), derived)
        )
        if not added:
            return derived
        derived |= added


def contains_valid_dag(lemmas: Support, problem: Problem) -> bool:
    """True when the target has a support among the lemmas derivable inside ``lemmas``.

    The predicate is monotone in ``lemmas``, and its minimal sets are exactly the lemma sets
    of the minimal 1-inductive DAGs.
    """
    derived = derive(lemmas, problem.supports)

    return supported_by(problem.supports.get(problem.target, ()), derived)


def smallest_lemma_sets(problem: Problem) -> list[Support]:
    """Return every smallest lemma set that contains a valid DAG (empty when none does).

    A smallest set is what its DAG uses: the support of the target, the supports of the
    lemmas in it, and so on. So the search picks one support for the target and for every
    lemma picked so far, in every possible way, and leaves a branch once it holds more
    lemmas than the smallest set found.

    Raises:
        ValueError: the search passes ``MAX_SEARCH_STATES`` partial choices; group lemma
            families into single nodes first.

    Example: target supports ``[{a, b}, {c}]`` with ``a``, ``b`` and ``c`` supported by
    ``[{}]`` give ``[{c}]``.
    """
    usable = derive(frozenset(problem.lemmas), problem.supports)
    if not contains_valid_dag(usable, problem):
        return []
    options = {
        node: [support for support in problem.supports[node] if support <= usable]
        for node in (problem.target, *usable)
    }
    smallest: set[Support] = {usable}
    seen: set[tuple[Support, Support]] = set()
    pending: list[tuple[Support, Support]] = [(frozenset(), frozenset())]
    while pending:
        kept, chosen = pending.pop()
        size = len(next(iter(smallest)))
        if len(kept) > size or (kept, chosen) in seen:
            continue
        seen.add((kept, chosen))
        if len(seen) > MAX_SEARCH_STATES:
            raise ValueError(
                f"more than {MAX_SEARCH_STATES} support choices; group the lemmas"
            )
        undecided = sorted((kept | {problem.target}) - chosen)
        if undecided:
            pending.extend(
                (kept | support, chosen | {undecided[0]})
                for support in options[undecided[0]]
            )
        elif contains_valid_dag(kept, problem):
            smallest = (smallest if len(kept) == size else set()) | {kept}

    return sorted(smallest, key=sorted)


def is_acyclic(edges: Mapping[str, Support]) -> bool:
    """True when the dependency graph ``node -> support`` has no cycle."""
    return derive(
        frozenset(edges), {node: (deps,) for node, deps in edges.items()}
    ) == frozenset(edges)


def edge_cost(
    edges: Mapping[str, Support], declared: Mapping[str, Support]
) -> tuple[int, int]:
    """Return (number of edges, number of edges the original DAG did not declare)."""
    total = sum(len(deps) for deps in edges.values())
    new = sum(
        len(deps - declared.get(node, frozenset())) for node, deps in edges.items()
    )

    return total, new


def edge_choices(
    options: Mapping[str, Sequence[Support]],
) -> Iterator[dict[str, Support]]:
    """Yield every way of picking one support per node."""
    nodes = list(options)
    for picked in product(*(options[node] for node in nodes)):
        yield dict(zip(nodes, picked))


def greedy_edges(lemmas: Support, problem: Problem) -> dict[str, Support]:
    """Pick supports along the derivation order: each node takes its cheapest support
    among the lemmas derived before it. Used when the exact search is too large."""

    def cheapest(node: str, available: Support) -> Support:
        usable = [s for s in problem.supports[node] if s <= available]
        declared = problem.declared.get(node, frozenset())

        return min(usable, key=lambda s: (len(s), len(s - declared), sorted(s)))

    edges: dict[str, Support] = {}
    derived: Support = frozenset()
    while derived != lemmas:
        ready = [
            lemma
            for lemma in sorted(lemmas - derived)
            if supported_by(problem.supports[lemma], derived)
        ]
        edges.update({lemma: cheapest(lemma, derived) for lemma in ready})
        derived |= frozenset(ready)
    edges[problem.target] = cheapest(problem.target, lemmas)

    return edges


def choose_edges(lemmas: Support, problem: Problem) -> dict[str, Support]:
    """Return an acyclic choice of one support per kept node with the lowest edge cost.

    Args:
        lemmas: a lemma set returned by ``smallest_lemma_sets``.
        problem: the problem it belongs to.

    The search is exact up to ``MAX_EDGE_CHOICES`` combinations and greedy beyond that.
    """
    options = {
        node: [support for support in problem.supports[node] if support <= lemmas]
        for node in (problem.target, *sorted(lemmas))
    }
    if prod(len(choices) for choices in options.values()) > MAX_EDGE_CHOICES:
        return greedy_edges(lemmas, problem)
    acyclic = (edges for edges in edge_choices(options) if is_acyclic(edges))

    return min(acyclic, key=lambda edges: edge_cost(edges, problem.declared))


def minimize(problem: Problem) -> Minimized | None:
    """Return a smallest 1-inductive DAG of ``problem``, or None when there is none.

    Among the smallest lemma sets, the one with the lowest edge cost is returned (fewest
    edges, then fewest undeclared edges, then the alphabetically first lemma set).

    Raises:
        ValueError: see ``smallest_lemma_sets``.

    Example: with target supports ``[{a, b}]``, ``a`` supported by ``[{}]`` and ``b`` by
    ``[{a}, {c}]``, the result keeps ``a`` and ``b`` with edges target -> a, b and b -> a.
    """
    candidates = smallest_lemma_sets(problem)
    if not candidates:
        return None
    choices = [(choose_edges(lemmas, problem), lemmas) for lemmas in candidates]
    edges, _ = min(
        choices,
        key=lambda choice: (edge_cost(choice[0], problem.declared), sorted(choice[1])),
    )

    return Minimized(edges=edges, alternatives=len(candidates))


def original_lemmas(problem: Problem) -> Support:
    """The lemmas the original DAG reaches from the target through declared edges."""
    seen: set[str] = set()
    stack = [problem.target]
    while stack:
        node = stack.pop()
        fresh = problem.declared.get(node, frozenset()) - seen
        seen |= fresh
        stack.extend(fresh)

    return frozenset(seen)


def table_supports(
    node: Json, table: Mapping[str, Mapping[str, Json]]
) -> tuple[Support, ...]:
    """Minimal subsets of a node's declared dependencies whose table entry has k = 1."""
    deps = sorted(node["deps"])
    cells = table.get(node["id"], {})
    passing = [
        frozenset(subset)
        for size in range(len(deps) + 1)
        for subset in combinations(deps, size)
        if cells.get(build_site.subset_key(subset), {}).get("k") == ONE_INDUCTIVE
    ]

    return minimal_sets(passing)


def problem_from_tables(instance: Json) -> Problem:
    """Build the declared-scope problem of one explorer instance (see ``build_site``)."""
    nodes = instance["nodes"]

    return Problem(
        target=instance["target"],
        lemmas=tuple(node["id"] for node in nodes if node["id"] != instance["target"]),
        supports={node["id"]: table_supports(node, instance["k"]) for node in nodes},
        declared={node["id"]: frozenset(node["deps"]) for node in nodes},
    )


def problem_from_minsup(
    nodes: Sequence[Json], target: str, results: Sequence[Json]
) -> Problem:
    """Build the rewire-scope problem from the minimal supports measured in Jasper.

    Args:
        nodes: ``build_site.build_nodes`` output (grouped families are single nodes).
        target: id of the target node.
        results: ``results`` of a minsup document; one entry per assert, with ``node`` and
            ``supports`` (lists of node ids). Supports that use a lemma outside ``nodes``
            are dropped: the rest are exactly the minimal supports inside this DAG.

    Raises:
        ValueError: a member of a grouped node, or an ungrouped node, has no result.
    """
    drawn = frozenset(node["id"] for node in nodes)
    measured = {
        result["node"]: tuple(
            support
            for support in map(frozenset, result["supports"])
            if support <= drawn
        )
        for result in results
    }
    missing = [
        member
        for node in nodes
        for member in node.get("members", [node["id"]])
        if member not in measured
    ]
    if missing:
        raise ValueError(f"no minimal supports measured for {missing[:5]}")
    supports = {
        node["id"]: group_supports(
            [measured[m] for m in node.get("members", [node["id"]])]
        )
        for node in nodes
    }

    return Problem(
        target=target,
        lemmas=tuple(node["id"] for node in nodes if node["id"] != target),
        supports=supports,
        declared={node["id"]: frozenset(node["deps"]) for node in nodes},
    )


def problem_from_timed(
    nodes: Sequence[Json], target: str, results: Sequence[Json]
) -> Problem:
    """Build the timed-scope problem from the supports measured by ``timed.tcl``.

    Args:
        nodes: ``build_site.build_nodes`` output (grouped families are single nodes).
        target: id of the target node.
        results: ``results`` of a timed document; one entry per node (a family is one
            entry), with ``node`` and ``supports``. Supports that use a lemma outside
            ``nodes`` are dropped.

    Raises:
        ValueError: a node has no result.
    """
    drawn = frozenset(node["id"] for node in nodes)
    measured = {
        result["node"]: minimal_sets(
            support
            for support in map(frozenset, result["supports"])
            if support <= drawn
        )
        for result in results
    }
    missing = [node["id"] for node in nodes if node["id"] not in measured]
    if missing:
        raise ValueError(f"no timed supports measured for {missing[:5]}")

    return Problem(
        target=target,
        lemmas=tuple(node["id"] for node in nodes if node["id"] != target),
        supports={node["id"]: measured[node["id"]] for node in nodes},
        declared={node["id"]: frozenset(node["deps"]) for node in nodes},
    )


def with_needs(problem: Problem, needs: Mapping[str, Iterable[str]]) -> Problem:
    """The problem in which a node's supports also hold the lemmas its engine needs.

    A node can keep its induction depth without a lemma and still not be proven by any
    engine of the checker without it. Adding the lemma to a support leaves it a support,
    because more assumptions never raise the depth.

    Args:
        problem: A minimization problem.
        needs: Node id -> the lemmas the checker's engines need to prove the node.

    Returns:
        ``problem`` with every support of a node of ``needs`` extended by its lemmas.

    Raises:
        ValueError: a node of ``needs`` has no supports in the problem, or a needed lemma
            is not a lemma of the problem.

    Example: the supports ``{a}`` and ``{b}`` of a node that needs ``b`` become ``{b}``
    alone, since ``{a, b}`` holds it.
    """
    known = set(problem.lemmas)
    unknown = sorted(
        node
        for node, lemmas in needs.items()
        if node not in problem.supports or not set(lemmas) <= known
    )
    if unknown:
        raise ValueError(f"needs name nodes or lemmas outside the DAG: {unknown}")
    extended = {
        node: minimal_sets(support | frozenset(needs[node]) for support in supports)
        if node in needs
        else supports
        for node, supports in problem.supports.items()
    }

    return replace(problem, supports=extended)


def beyond_depth(
    problem: Problem,
    edges: Mapping[str, Support],
    needs: Mapping[str, Iterable[str]],
) -> dict[str, list[str]]:
    """The needed lemmas a node keeps only for the checker's engines.

    Args:
        problem: The problem before ``with_needs``.
        edges: Kept node id -> its chosen support, from the problem after ``with_needs``.
        needs: Node id -> the lemmas the checker's engines need to prove the node.

    Returns:
        Kept node id -> its needed lemmas outside the support of ``problem`` within its
        chosen support that holds most of them; nodes with none are left out.

    Example: a node with the supports ``{a}`` and ``{b}`` that needs ``a`` and ``c`` and
    keeps ``{a, c}`` gives ``{node: ["c"]}``, since ``{a}`` keeps its depth.
    """
    extra = {
        node: min(
            (
                frozenset(needs[node]) - support
                for support in problem.supports[node]
                if support <= edges[node]
            ),
            key=len,
        )
        for node in needs
        if node in edges
    }

    return {node: sorted(lemmas) for node, lemmas in extra.items() if lemmas}


def with_target(measured: Json, target: str) -> Json:
    """A timed document whose target node, which ``timed.tcl`` calls ``target``, has the id
    the ledger gives it.

    Example: results for the nodes ``target`` and ``a`` and the id ``top.t`` give results
    for ``top.t`` and ``a``.
    """
    return {
        **measured,
        "results": [
            {**result, "node": target} if result["node"] == TIMED_TARGET else result
            for result in measured["results"]
        ],
    }


def is_settled(result: Json) -> bool:
    """Whether a node passed its check under its declared parents, so that it was searched."""
    settled: bool = result.get("settled", True)

    return settled


def measured_under(result: Json, support: Iterable[str]) -> bool:
    """Whether a check of the node passed with exactly ``support``, so ``proof_times`` has a time."""
    assumed = sorted(support)

    return any(
        check["status"] == PASS and sorted(check["assumed"]) == assumed
        for check in result["checks"]
    )


def proof_times(result: Json, support: Iterable[str]) -> Json:
    """Proof times of a node of a timed document, summed over the members of a family.

    Returns ``base_s`` (under the declared parents), ``budget_s`` (the sum of the members'
    budgets) and ``time_s`` (under ``support``, from the check that passed with it).

    Raises:
        ValueError: no check passed with exactly ``support``.
    """
    assumed = sorted(support)
    passed = [
        check["time_s"]
        for check in result["checks"]
        if check["status"] == PASS and sorted(check["assumed"]) == assumed
    ]
    if not passed:
        raise ValueError(f"{result['node']}: no passing check under {assumed}")

    return {
        "base_s": sum(member["base_s"] for member in result["members"]),
        "budget_s": sum(member["budget_s"] for member in result["members"]),
        "time_s": passed[0],
    }


def maximal_sets(sets: Iterable[Support]) -> tuple[Support, ...]:
    """The sets that are a proper subset of no other one, without repeats, in sorted order.

    Example: ``{a}``, ``{a, b}`` and ``{c}`` give ``{a, b}`` and ``{c}``.
    """
    distinct = set(sets)

    return tuple(
        sorted(
            (one for one in distinct if not any(one < other for other in distinct)),
            key=sorted,
        )
    )


def step_fails_to(member: str, proofs: Sequence[Json], kmax: int) -> bool:
    """Whether the induction step of a lemma has a counterexample at every depth up to ``kmax``.

    Args:
        member: Lemma or target name.
        proofs: ``proofs`` of a timed document; a step has its depth as ``k``.
        kmax: The largest depth the sweep tries.
    """
    failed = {
        proof["k"]
        for proof in proofs
        if proof["id"] == member and proof["status"] == COUNTEREXAMPLE
    }

    return failed >= set(range(1, kmax + 1))


def depth_finding(
    result: Json, proofs: Sequence[Json], kmax: int, drawn: Support
) -> Json | None:
    """What a timed document says about the induction depth of a node.

    Args:
        result: The node's entry in ``results``.
        proofs: ``proofs`` of the document.
        kmax: The largest depth the sweep tries.
        drawn: The lemmas of the DAG; other lemmas are left out of the sets returned.

    Returns:
        ``{"k", "passed", "failed", "open"}``: the node is k-inductive under every
        superset of a ``passed`` set of lemmas, not k-inductive under any subset of a
        ``failed`` one, and its check ended without a verdict under each ``open`` one.
        A node with a depth has it as ``k`` (the largest over its members), its minimal
        supports and its declared lemmas as ``passed``, and the sets whose check found
        a counterexample as ``failed`` (none when its members differ in depth). A node
        whose step fails at every depth up to ``kmax`` has ``kmax`` as ``k``, its
        declared lemmas as the one ``failed`` set and also ``proved``, the minimal sets
        under which its own proof ends in time (none for a node that is not settled).
        None when the sweep ran no induction step that settles the node.

    Example: a node of depth 2 with the minimal support ``{a}``, declared lemmas
    ``{a, b}``, a failed check assuming ``{b}`` and none without a verdict gives
    ``{"k": 2, "passed": [["a"]], "failed": [["b"]], "open": []}``.
    """

    def listed(sets: Iterable[Support]) -> list[list[str]]:
        return [sorted(one) for one in sets]

    def assumed(status: str) -> list[Support]:
        return [
            frozenset(check["assumed"]) & drawn
            for check in result["checks"]
            if check["status"] == status
        ]

    declared = frozenset(result["declared"]) & drawn
    depths = {member["k"] for member in result["members"]}
    supports = minimal_sets(
        [
            *(one for one in map(frozenset, result["supports"]) if one <= drawn),
            declared,
        ]
    )
    if None not in depths:
        return {
            "k": max(depths),
            "passed": listed(supports),
            "failed": listed(maximal_sets(assumed(FAIL) if len(depths) == 1 else [])),
            "open": listed(maximal_sets(assumed(UNKNOWN))),
        }
    beyond = any(
        member["k"] is None and step_fails_to(member["id"], proofs, kmax)
        for member in result["members"]
    )
    if not beyond:
        return None

    return {
        "k": kmax,
        "passed": [],
        "failed": [sorted(declared)],
        "open": [],
        "proved": listed(supports) if is_settled(result) else [],
    }


def depth_findings(measured: Json, nodes: Sequence[Json]) -> dict[str, Json]:
    """Node id -> ``depth_finding``, for the nodes of ``nodes`` that have one.

    Args:
        measured: A timed document.
        nodes: ``build_site.build_nodes`` output for the DAG to draw.
    """
    drawn = frozenset(node["id"] for node in nodes)
    by_node = {result["node"]: result for result in measured["results"]}
    findings = {
        node["id"]: depth_finding(
            by_node[node["id"]], measured["proofs"], measured["kmax"], drawn
        )
        for node in nodes
    }

    return {node: finding for node, finding in findings.items() if finding}


def count_checks(results: Sequence[Json]) -> dict[str, int]:
    """Number of Jasper checks in a minsup document and how many of them timed out."""
    checks = [check for result in results for check in result["checks"]]

    return {
        "checks": len(checks),
        "unknown_checks": sum(check["status"] == UNKNOWN for check in checks),
    }


def incomplete_nodes(nodes: Sequence[Json], results: Sequence[Json]) -> list[str]:
    """Ids of the nodes whose support search had a timed-out check (a member's, for a group)."""
    timed_out = {
        result["node"]
        for result in results
        if any(check["status"] == UNKNOWN for check in result["checks"])
    }

    return [
        node["id"]
        for node in nodes
        if timed_out & set(node.get("members", [node["id"]]))
    ]


def own_limits(nodes: Sequence[Json], results: Sequence[Json]) -> dict[str, int]:
    """Node id -> the time limit of its checks, for the nodes swept again with another limit.

    Args:
        nodes: ``build_site.build_nodes`` output for the DAG to draw.
        results: ``results`` of a timed document; a result that ``timed_sweep.with_retried``
            took from another sweep has that sweep's limit as ``limit_s``.

    Example: the results ``{"node": "a"}`` and ``{"node": "b", "limit_s": 300}`` of the
    drawn nodes ``a`` and ``b`` give ``{"b": 300}``.
    """
    drawn = {node["id"] for node in nodes}

    return {
        result["node"]: result[OWN_LIMIT]
        for result in results
        if OWN_LIMIT in result and result["node"] in drawn
    }


def report(
    instance_id: str, scope: str, problem: Problem, minimized: Minimized | None
) -> Json:
    """Describe the outcome for one instance as a JSON object.

    ``status`` is ``minimized`` or ``not_one_inductive``; in the second case ``unsupported``
    lists the nodes that have no support at all (it is empty when supports exist but only
    in cycles).
    """
    before = original_lemmas(problem)
    document: Json = {
        "instance": instance_id,
        "scope": scope,
        "target": problem.target,
        "lemmas_before": len(before),
        "edges_before": sum(
            len(problem.declared.get(node, frozenset()))
            for node in (problem.target, *before)
        ),
    }
    if minimized is None:
        unsupported = [
            node
            for node in (problem.target, *problem.lemmas)
            if not problem.supports.get(node)
        ]

        return {**document, "status": "not_one_inductive", "unsupported": unsupported}
    kept = [lemma for lemma in problem.lemmas if lemma in minimized.edges]
    total_edges, new_edges = edge_cost(minimized.edges, problem.declared)

    return {
        **document,
        "status": "minimized",
        "lemmas_after": len(kept),
        "edges_after": total_edges,
        "new_edges": new_edges,
        "kept": kept,
        "removed": [
            lemma for lemma in problem.lemmas if lemma in before and lemma not in kept
        ],
        "alternatives": minimized.alternatives,
        "nodes": [
            {
                "id": node,
                "support": sorted(minimized.edges[node]),
                "new_edges": sorted(
                    minimized.edges[node] - problem.declared.get(node, frozenset())
                ),
            }
            for node in (problem.target, *kept)
        ],
    }


def summary_line(document: Json) -> str:
    """One line of the summary table."""
    name = f"{document['instance']:<20}"
    if document["status"] != "minimized":
        culprits = ", ".join(document["unsupported"]) or "an acyclic choice"
        return f"{name} not 1-inductive: no support for {culprits}"
    checks = f"  checks {document['checks']}" if "checks" in document else ""
    timeouts = (
        f" ({document['unknown_checks']} timed out)"
        if document.get("unknown_checks")
        else ""
    )

    return (
        f"{name} lemmas {document['lemmas_before']:>2} -> {document['lemmas_after']:<2} "
        f"edges {document['edges_before']:>2} -> {document['edges_after']:<2} "
        f"new edges {document['new_edges']}  alternatives {document['alternatives']}"
        f"{checks}{timeouts}"
    )


def declared_documents(
    manifest: Json, run_dir: Path, data_dir: Path, labels: Json
) -> Iterator[Json]:
    """Yield the declared-scope report of every manifest instance."""
    data = build_site.build_data(
        manifest, run_dir, data_dir, labels, with_minimal=False
    )
    for task in data["tasks"]:
        for instance in task["instances"]:
            problem = problem_from_tables(instance)
            yield report(instance["id"], "declared", problem, minimize(problem))


def rewire_documents(manifest: Json, run_dir: Path, data_dir: Path) -> Iterator[Json]:
    """Yield the rewire-scope report of every manifest instance that has a minsup file."""
    for spec in manifest["instances"]:
        measured = build_site.read_json(data_dir / MINSUP_DIR / f"{spec['id']}.json")
        if measured is None:
            print(
                f"{spec['id']:<20} skipped: no {MINSUP_DIR}/{spec['id']}.json",
                file=sys.stderr,
            )
            continue
        ledger = build_site.read_json(run_dir / spec["ledger"])
        if ledger is None:
            raise FileNotFoundError(f"ledger {run_dir / spec['ledger']} not found")
        covers = set(ledger["replay"].get("covers", []))
        obligations = [
            entry for entry in ledger["obligations"] if entry["id"] not in covers
        ]
        nodes, _ = build_site.reachable_nodes(
            build_site.build_nodes(obligations, spec.get("groups", {}), {}),
            ledger["target"],
        )
        problem = problem_from_minsup(nodes, ledger["target"], measured["results"])
        document = report(spec["id"], "rewire", problem, minimize(problem))
        yield {
            **document,
            **count_checks(measured["results"]),
            "all_supports": {
                node: sorted(sorted(support) for support in problem.supports[node])
                for node in (problem.target, *problem.lemmas)
            },
            "incomplete": incomplete_nodes(nodes, measured["results"]),
        }


def timed_documents(
    manifest: Json, run_dir: Path, supports_dir: Path
) -> Iterator[Json]:
    """Yield the timed-scope report of every manifest instance with a file in ``supports_dir``.

    Besides the usual fields a report has ``budget`` (the settings of the sweep), ``times``
    (searched kept node id -> ``proof_times`` under its chosen support), ``incomplete``
    (the nodes whose search stopped at the check limit), ``unsettled`` (the nodes whose
    check does not end in time under their declared lemmas; they keep those lemmas),
    ``needs`` (``beyond_depth`` of the instance's ``checker_needs`` in the manifest:
    node id -> the lemmas its support holds only because the checker's engines do not
    prove it without them),
    ``limits`` (node id -> the time limit of its checks, for the nodes swept again with
    another limit than the budget's) and ``depths`` (node id -> ``depth_finding``, for the
    nodes that have one).
    """
    for spec in manifest["instances"]:
        swept = build_site.read_json(supports_dir / f"{spec['id']}.json")
        if swept is None:
            print(
                f"{spec['id']:<20} skipped: no file in {supports_dir}", file=sys.stderr
            )
            continue
        ledger = build_site.read_json(run_dir / spec["ledger"])
        if ledger is None:
            raise FileNotFoundError(f"ledger {run_dir / spec['ledger']} not found")
        measured = with_target(swept, ledger["target"])
        nodes, _ = build_site.reachable_nodes(
            build_site.build_nodes(
                ledger["obligations"], spec.get("groups", {}), {}, union_groups=True
            ),
            ledger["target"],
        )
        needs: dict[str, list[str]] = spec.get(NEEDS_KEY, {})
        unneeded = problem_from_timed(nodes, ledger["target"], measured["results"])
        problem = with_needs(unneeded, needs)
        minimized = minimize(problem)
        by_node = {result["node"]: result for result in measured["results"]}
        yield {
            **report(spec["id"], "timed", problem, minimized),
            **count_checks(measured["results"]),
            "budget": {key: measured[key] for key in BUDGET_KEYS if key in measured},
            "times": {
                node: proof_times(by_node[node], support)
                for node, support in (minimized.edges if minimized else {}).items()
                if is_settled(by_node[node]) and measured_under(by_node[node], support)
            },
            "all_supports": {
                node: sorted(sorted(support) for support in problem.supports[node])
                for node in (problem.target, *problem.lemmas)
            },
            "incomplete": [
                node["id"] for node in nodes if not by_node[node["id"]]["complete"]
            ],
            "unsettled": [
                node["id"] for node in nodes if not is_settled(by_node[node["id"]])
            ],
            "limits": own_limits(nodes, measured["results"]),
            "needs": beyond_depth(unneeded, minimized.edges, needs)
            if minimized
            else {},
            "depths": depth_findings(measured, nodes),
        }


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--scope", choices=SCOPES, required=True)
    parser.add_argument("--manifest", type=Path, default=HERE / "instances.json")
    parser.add_argument("--labels", type=Path, default=HERE / "labels.json")
    parser.add_argument(
        "--instances", help="comma separated instance ids (default all)"
    )
    parser.add_argument(
        "--data-dir", type=Path, help="default: <run_dir>/dag-explorer-data"
    )
    parser.add_argument(
        "--supports",
        default=TIMED_DIR,
        help=f"timed scope: directory under <data-dir> with the supports (default {TIMED_DIR})",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        help=f"default: <data-dir>/{OUTPUT_DIR}/<scope>, or .../<supports> for timed",
    )

    return parser.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    """Minimize the manifest's instances, write one JSON file each and print a summary."""
    args = parse_args(argv)
    manifest = build_site.read_json(args.manifest)
    if manifest is None:
        print(f"manifest {args.manifest} not found", file=sys.stderr)
        return 1
    if args.instances:
        wanted = set(args.instances.split(","))
        manifest = {
            **manifest,
            "instances": [
                spec for spec in manifest["instances"] if spec["id"] in wanted
            ],
        }
    run_dir = build_site.resolve_run_dir(manifest["run_dir"], args.manifest)
    data_dir = args.data_dir or run_dir / build_site.DATA_DIR_NAME
    name = args.supports if args.scope == "timed" else args.scope
    out_dir = args.out_dir or data_dir / OUTPUT_DIR / name
    try:
        if args.scope == "declared":
            labels = build_site.read_json(args.labels) or {}
            documents = list(declared_documents(manifest, run_dir, data_dir, labels))
        elif args.scope == "rewire":
            documents = list(rewire_documents(manifest, run_dir, data_dir))
        else:
            documents = list(
                timed_documents(manifest, run_dir, data_dir / args.supports)
            )
    except (ValueError, FileNotFoundError) as error:
        print(f"minimize failed: {error}", file=sys.stderr)
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    for document in documents:
        path = out_dir / f"{document['instance']}.json"
        path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
        print(summary_line(document))
    print(f"wrote {len(documents)} files to {out_dir}")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
