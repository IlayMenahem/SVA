"""Parse a proof ledger into its obligation DAG; checks references, not proofs."""

from __future__ import annotations

from typing import NamedTuple

from proof_io import Json, indexed, require, require_texts, text, unique_strings


class Dag(NamedTuple):
    """A ledger's obligation graph.

    Attributes:
        target: The ID of the obligation the proof establishes.
        edges: Each obligation ID mapped to the obligation IDs it may assume.
        premises: Each obligation ID mapped to the supplied premise IDs it may
            assume.
        closure: The target and every obligation it transitively depends on.
    """

    target: str
    edges: dict[str, set[str]]
    premises: dict[str, set[str]]
    closure: set[str]


def parse_dag(ledger: Json) -> Dag:
    """Check a ledger's structure and build its obligation graph.

    Unused candidate obligations are kept but must still be well formed and
    acyclic. The ledger format is described in references/recording.md.

    Args:
        ledger: The decoded ledger object.

    Returns:
        The ledger's DAG.

    Raises:
        TypeError: If an entry or list has the wrong JSON type.
        ValueError: If the schema version is not 1, a required field is
            missing, an ID repeats or is unknown, a premise is not supplied,
            a transformation use does not depend on the transformation's
            obligations, or the dependencies form a cycle.

    Example:
        >>> def node(name, dependencies):
        ...     return {
        ...         "id": name,
        ...         "statement": f"{name} holds",
        ...         "scope": "top",
        ...         "dependencies": dependencies,
        ...         "premises": [],
        ...     }
        >>> ledger = {
        ...     "schema_version": 1,
        ...     "target": "target",
        ...     "premises": [],
        ...     "transformations": [],
        ...     "obligations": [
        ...         node("target", ["helper"]),
        ...         node("helper", []),
        ...         node("unused", []),
        ...     ],
        ... }
        >>> sorted(parse_dag(ledger).closure)
        ['helper', 'target']
    """
    require(ledger.get("schema_version") == 1, "invalid ledger schema")

    nodes = indexed(ledger.get("obligations"), "obligation")
    premises = indexed(ledger.get("premises"), "premise")
    require(
        not nodes.keys() & premises.keys(),
        "obligation and premise IDs must be disjoint",
    )

    target = text(ledger, "target")
    require(target in nodes, "target is not an obligation")

    _check_premises(premises)
    _check_obligations(nodes)
    edges = _references(nodes, "dependencies", set(nodes))
    used_premises = _references(nodes, "premises", set(premises))

    transformations = indexed(ledger.get("transformations"), "transformation")
    for name, transformation in transformations.items():
        _check_transformation(name, transformation, edges)

    _require_acyclic(edges)
    return Dag(target, edges, used_premises, _dependency_closure(edges, target))


def _check_premises(premises: dict[str, Json]) -> None:
    """Check that every premise is a documented, supplied assumption.

    Args:
        premises: The premise entries keyed by ID.

    Raises:
        ValueError: If a premise lacks statement, source, or scope text, or
            its kind is not "supplied"; generated assumptions belong in the
            DAG as obligations.

    Example:
        >>> supplied = {"statement": "s", "source": "harness", "scope": "top"}
        >>> _check_premises({"env": supplied | {"kind": "supplied"}})
        >>> _check_premises({"env": supplied | {"kind": "generated"}})
        Traceback (most recent call last):
        ...
        ValueError: generated assumptions must be obligations
    """
    for premise in premises.values():
        require_texts(premise, "statement", "source", "scope")
        require(
            premise.get("kind") == "supplied",
            "generated assumptions must be obligations",
        )


def _check_obligations(nodes: dict[str, Json]) -> None:
    """Check that every obligation states what it proves and where.

    Args:
        nodes: The obligation entries keyed by ID.

    Raises:
        ValueError: If an obligation lacks statement or scope text.

    Example:
        >>> _check_obligations({"target": {"statement": "s", "scope": "top"}})
        >>> _check_obligations({"target": {"statement": "s"}})
        Traceback (most recent call last):
        ...
        ValueError: missing text: scope
    """
    for node in nodes.values():
        require_texts(node, "statement", "scope")


def _references(
    nodes: dict[str, Json], key: str, known: set[str]
) -> dict[str, set[str]]:
    """Read each obligation's references and check that they exist.

    Args:
        nodes: The obligation entries keyed by ID.
        key: The list field to read, "dependencies" or "premises".
        known: The IDs the references may name.

    Returns:
        Each obligation ID mapped to the IDs it references.

    Raises:
        TypeError: If an obligation's field is not a list.
        ValueError: If a reference is not a nonempty string, repeats, or is
            not in known.

    Example:
        >>> nodes = {"target": {"dependencies": ["helper"]}}
        >>> _references(nodes, "dependencies", {"target", "helper"})
        {'target': {'helper'}}
        >>> _references(nodes, "dependencies", {"target"})
        Traceback (most recent call last):
        ...
        ValueError: unknown dependencies: ['helper']
    """
    found = {
        name: set(unique_strings(node.get(key), f"{name} {key}"))
        for name, node in nodes.items()
    }

    unknown = sorted({ref for refs in found.values() for ref in refs} - known)
    require(not unknown, f"unknown {key}: {unknown}")
    return found


def _check_transformation(
    name: str, transformation: Json, edges: dict[str, set[str]]
) -> None:
    """Check that every use of a transformation depends on its obligations.

    Args:
        name: The transformation's ID.
        transformation: The transformation entry.
        edges: Each obligation ID mapped to the obligation IDs it may assume.

    Raises:
        TypeError: If applies_to or obligations is not a list.
        ValueError: If kind or description text is missing, applies_to or
            obligations is empty or names an unknown obligation, or a use
            does not depend on every obligation of the transformation.

    Example:
        >>> cut = {
        ...     "kind": "cutpoint",
        ...     "description": "cut the counter",
        ...     "applies_to": ["target"],
        ...     "obligations": ["helper"],
        ... }
        >>> _check_transformation("cut", cut, {"target": {"helper"}, "helper": set()})
        >>> _check_transformation("cut", cut, {"target": set(), "helper": set()})
        Traceback (most recent call last):
        ...
        ValueError: missing transformation dependencies: ['target']
    """
    require_texts(transformation, "kind", "description")

    uses = set(unique_strings(transformation.get("applies_to"), f"{name} applies_to"))
    required = set(
        unique_strings(transformation.get("obligations"), f"{name} obligations")
    )
    require(
        bool(uses) and bool(required),
        f"transformation lacks uses or obligations: {name}",
    )
    require(
        uses | required <= edges.keys(),
        f"unknown transformation obligation or use: {name}",
    )

    missing = sorted(use for use in uses if not required <= edges[use])
    require(not missing, f"missing transformation dependencies: {missing}")


def _require_acyclic(edges: dict[str, set[str]]) -> None:
    """Check that the dependencies form no cycle, by repeatedly removing leaves.

    Args:
        edges: Each obligation ID mapped to the obligation IDs it may assume.

    Raises:
        ValueError: If a cycle exists; the message lists every obligation that
            reaches one.

    Example:
        >>> _require_acyclic({"target": {"helper"}, "helper": set()})
        >>> _require_acyclic({"a": {"b"}, "b": {"a"}, "c": {"a"}, "d": set()})
        Traceback (most recent call last):
        ...
        ValueError: dependency cycle reachable from: ['a', 'b', 'c']
    """
    pending = edges
    while pending:
        leaves = {name for name, deps in pending.items() if not deps}
        require(bool(leaves), f"dependency cycle reachable from: {sorted(pending)}")
        pending = {
            name: deps - leaves for name, deps in pending.items() if name not in leaves
        }


def _dependency_closure(edges: dict[str, set[str]], target: str) -> set[str]:
    """Collect the obligations a target depends on, breadth first.

    Args:
        edges: Each obligation ID mapped to the obligation IDs it may assume.
        target: The obligation to start from.

    Returns:
        The target and every obligation it transitively depends on.

    Example:
        >>> edges = {"t": {"h"}, "h": {"g"}, "g": set(), "unused": set()}
        >>> sorted(_dependency_closure(edges, "t"))
        ['g', 'h', 't']
    """
    closure: set[str] = set()
    frontier = {target}
    while frontier:
        closure = closure | frontier
        frontier = {dep for name in frontier for dep in edges[name]} - closure

    return closure
