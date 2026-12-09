"""Find the smallest proof DAG in which every node is still 1-inductive.

A node is 1-inductive under a set of lemmas when its k = 1 induction step passes with those
lemmas assumed on every cycle. The input gives, per node, its minimal supports: the minimal
lemma sets under which it is 1-inductive. The output keeps the fewest lemmas such that the
target and every kept lemma has a support among the kept lemmas and the supports form an
acyclic graph; ties are broken by the fewest edges, then by the fewest edges that the
original DAG did not declare.

Two sources of minimal supports:

    --scope declared   the k tables of the explorer (kind/ and reasoned/); a support is a
                       subset of the node's declared dependencies. Needs no Jasper run.
    --scope rewire     minsup/<instance>.json written by `kind_sweep.py --mode minsup`; a
                       support may use any other lemma.

Usage::

    /opt/homebrew/bin/python3.12 minimize.py --scope declared [--instances ex15,fifo_ref-16]

Each instance is written to <run>/dag-explorer-data/minimized/<scope>/<instance>.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations, product
from math import prod
from pathlib import Path
from typing import Any

import build_site

Json = dict[str, Any]
Support = frozenset[str]

HERE = Path(__file__).resolve().parent
MAX_LEMMAS = 20
MAX_EDGE_CHOICES = 100_000
ONE_INDUCTIVE = build_site.ONE_INDUCTIVE
SCOPES = ("declared", "rewire")
MINSUP_DIR = "minsup"
OUTPUT_DIR = build_site.MINIMIZED_DIR
PASS = "pass"
UNKNOWN = "unknown"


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

    Raises:
        ValueError: more than ``MAX_LEMMAS`` lemmas are derivable; group lemma families
            into single nodes first.
    """
    usable = derive(frozenset(problem.lemmas), problem.supports)
    if not contains_valid_dag(usable, problem):
        return []
    if len(usable) > MAX_LEMMAS:
        raise ValueError(
            f"{len(usable)} usable lemmas exceed the limit of {MAX_LEMMAS}; group them"
        )
    ordered = [lemma for lemma in problem.lemmas if lemma in usable]
    for size in range(len(ordered) + 1):
        found = [
            frozenset(subset)
            for subset in combinations(ordered, size)
            if contains_valid_dag(frozenset(subset), problem)
        ]
        if found:
            return found

    return []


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
        "--out-dir", type=Path, help=f"default: <data-dir>/{OUTPUT_DIR}/<scope>"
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
    out_dir = args.out_dir or data_dir / OUTPUT_DIR / args.scope
    try:
        documents = list(
            declared_documents(
                manifest, run_dir, data_dir, build_site.read_json(args.labels) or {}
            )
            if args.scope == "declared"
            else rewire_documents(manifest, run_dir, data_dir)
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
