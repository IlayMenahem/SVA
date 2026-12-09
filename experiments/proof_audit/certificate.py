"""Build a proof-check certificate from what a replay script was observed to prove.

The input is the record written by dump.tcl: for every `prove` of a replay, the properties it
named, the assumes that were enabled and the abstractions in force. The output is the text of
a certificate.tcl (harness/proof-check/README.md) plus notes on what could not be carried over.

Nothing here is trusted. A certificate that misstates the replay can only make the checker
fail, because the checker proves every node again.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

TWIN_SUFFIX = "__twin"
CONVERTED_SUFFIX = ":assume"
BENCHMARK_ASSUME_PREFIXES = (
    "jgu_rigid_",
    "rvf_rigid_",
    "rvf_reset_copy_",
    "rvf_no_order_wrap_",
)
LEMMA_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*(_[A-Za-z0-9]+)*")
NOT_ALPHANUMERIC = re.compile(r"[^A-Za-z0-9]+")
SECONDS = re.compile(r"(\d+)\s*s?")
DEFAULT_ENGINES = ("Hp",)
PREMISE_ENGINES = ("Hp", "Ht", "N", "B", "AM", "I", "Tri")
DEFAULT_LIMIT_S = 900
LEMMA_PREFIX = "l_"


@dataclass(frozen=True)
class Prop:
    """One Jasper property as dump.tcl describes it.

    Attributes:
        name: The property name without the task prefix.
        type: `assert`, `assume` or `cover`.
        tcl: Whether a Tcl command created it (False for a property written in HDL).
        converted: Whether `assume -from_assert` created it.
        expression: The property text; for an HDL property Jasper gives only its label.
    """

    name: str
    type: str
    tcl: bool
    converted: bool
    expression: str


@dataclass(frozen=True)
class Prove:
    """One observed prove call.

    Attributes:
        props: The properties the call named.
        assumes: The assumes that were enabled.
        stopats: The cut signals.
        iva: The signals under initial-value abstraction.
        counters: The signals under counter abstraction.
        engines: The engine mode in force.
        limit: The time limit in force, as Jasper takes it (for example `900s`).
    """

    props: tuple[Prop, ...]
    assumes: tuple[Prop, ...]
    stopats: tuple[str, ...] = ()
    iva: tuple[str, ...] = ()
    counters: tuple[str, ...] = ()
    engines: tuple[str, ...] = ()
    limit: str = ""


@dataclass
class Node:
    """A certificate node under construction.

    Attributes:
        name: The Jasper property name in the replay.
        expression: The lemma text; empty for a benchmark target.
        parents: The replay names of the lemmas assumed.
        cuts: Pairs of abstraction kind and signal.
        engines: The engines to prove it with.
        limit_s: The time limit in seconds.
        target: The benchmark target this node certifies; empty for a lemma.
    """

    name: str
    expression: str = ""
    parents: list[str] = field(default_factory=list)
    cuts: list[tuple[str, str]] = field(default_factory=list)
    engines: tuple[str, ...] = DEFAULT_ENGINES
    limit_s: int = DEFAULT_LIMIT_S
    target: str = ""


@dataclass(frozen=True)
class Certificate:
    """A certificate and what was lost in building it.

    Attributes:
        text: The contents of certificate.tcl.
        notes: Remarks for the audit report: premises turned into lemmas, skipped covers and
            anything the certificate format cannot express.
    """

    text: str
    notes: tuple[str, ...]


def parse_prove(record: Mapping[str, object]) -> Prove:
    """Read one `prove` object of dump.jsonl.

    Args:
        record: The decoded value of the `prove` key.

    Returns:
        The prove call.

    Raises:
        KeyError: If a field is missing.
        TypeError: If a field has the wrong JSON type.

    Example:
        >>> prop = {"name": "p", "type": "assert", "tcl": "1", "converted": "0",
        ...         "expression": "a"}
        >>> parse_prove({"props": [prop], "assumes": [], "stopats": [], "iva": [],
        ...              "counters": [], "engines": ["Hp"], "limit": "60s"}).props[0].tcl
        True
    """

    def props(key: str) -> tuple[Prop, ...]:
        entries = record[key]
        if not isinstance(entries, list):
            raise TypeError(f"{key} is not a list")

        return tuple(
            Prop(
                name=entry["name"],
                type=entry["type"],
                tcl=entry["tcl"] == "1",
                converted=entry["converted"] == "1",
                expression=entry["expression"],
            )
            for entry in entries
        )

    def names(key: str) -> tuple[str, ...]:
        entries = record[key]
        if not isinstance(entries, list):
            raise TypeError(f"{key} is not a list")

        return tuple(str(entry) for entry in entries)

    return Prove(
        props=props("props"),
        assumes=props("assumes"),
        stopats=names("stopats"),
        iva=names("iva"),
        counters=names("counters"),
        engines=names("engines"),
        limit=str(record["limit"]),
    )


def is_benchmark_assume(assume: Prop) -> bool:
    """Whether an enabled assume belongs to the benchmark rather than to the proof.

    Args:
        assume: An assume of a prove call.

    Returns:
        True for an assume written in HDL and for the assumes the riscv-formal setup adds.

    Example:
        >>> is_benchmark_assume(Prop("jgu_rigid_k", "assume", True, False, "x"))
        True
        >>> is_benchmark_assume(Prop("le9__twin", "assume", True, False, "q <= 9"))
        False
    """
    return not assume.tcl or assume.name.startswith(BENCHMARK_ASSUME_PREFIXES)


def lemma_of(assume: Prop) -> str:
    """The replay name of the lemma an added assume stands for.

    Args:
        assume: An enabled assume that is not a benchmark assume.

    Returns:
        The assert's name for a twin (`x__twin`) or a converted assume (`x:assume`), else the
        assume's own name: a premise the replay did not prove.

    Example:
        >>> lemma_of(Prop("le9__twin", "assume", True, False, "q <= 9"))
        'le9'
        >>> lemma_of(Prop("nowrap", "assume", True, False, "a >= b"))
        'nowrap'
    """
    for suffix in (TWIN_SUFFIX, CONVERTED_SUFFIX):
        if assume.name.endswith(suffix):
            return assume.name[: -len(suffix)]

    return assume.name


def limit_seconds(limit: str) -> int:
    """A Jasper time limit as whole seconds.

    Args:
        limit: The limit as recorded, such as `900s` or `120`.

    Returns:
        The seconds, or the default limit when the text is not a number of seconds.

    Example:
        >>> limit_seconds("900s"), limit_seconds("1h")
        (900, 900)
    """
    match = SECONDS.fullmatch(limit.strip())

    return int(match.group(1)) if match else DEFAULT_LIMIT_S


def collect_nodes(
    proves: Sequence[Prove], targets: Mapping[str, str]
) -> tuple[dict[str, Node], list[str]]:
    """Turn the observed prove calls into nodes.

    Args:
        proves: The prove calls of one elaboration, in order.
        targets: Replay property name -> benchmark target name, for the properties that are
            the benchmark's targets.

    Returns:
        The nodes by replay name, in first-appearance order, and notes. Every assert a call
        named becomes a node (the last call wins); every added assume that no call proved
        becomes a parentless lemma, noted as a premise and proved with PREMISE_ENGINES.
    """
    nodes: dict[str, Node] = {}
    notes: list[str] = []
    assumed: dict[str, str] = {}
    for call in proves:
        added = [assume for assume in call.assumes if not is_benchmark_assume(assume)]
        assumed.update({lemma_of(assume): assume.expression for assume in added})
        cuts = [
            *(("stopat", signal) for signal in call.stopats),
            *(("iva", signal) for signal in call.iva),
            *(("counter", signal) for signal in call.counters),
        ]
        for prop in call.props:
            if prop.type != "assert":
                continue
            nodes.pop(prop.name, None)
            nodes[prop.name] = Node(
                name=prop.name,
                expression="" if prop.name in targets else prop.expression,
                parents=[lemma_of(assume) for assume in added],
                cuts=cuts,
                engines=call.engines or DEFAULT_ENGINES,
                limit_s=limit_seconds(call.limit),
                target=targets.get(prop.name, ""),
            )

    for name, expression in assumed.items():
        if name not in nodes:
            nodes[name] = Node(
                name=name, expression=expression, engines=PREMISE_ENGINES
            )
            notes.append(f"premise {name} was assumed without a proof: {expression}")
        elif nodes[name].target:
            notes.append(f"target {name} is assumed by another node: not expressible")
        elif nodes[name].expression != expression:
            notes.append(f"lemma {name} was assumed as a different text: {expression}")

    return nodes, notes


def ordered(nodes: Mapping[str, Node]) -> list[Node]:
    """Order nodes so that parents come first, keeping the given order where free.

    Args:
        nodes: The nodes by replay name.

    Returns:
        Every node once. Nodes on a dependency cycle come last, in the given order.

    Example:
        >>> nodes = {"t": Node("t", parents=["a"]), "a": Node("a", "x")}
        >>> [node.name for node in ordered(nodes)]
        ['a', 't']
    """
    placed: dict[str, Node] = {}
    waiting = dict(nodes)
    progressed = True
    while waiting and progressed:
        ready = [
            name
            for name, node in waiting.items()
            if all(parent in placed or parent not in nodes for parent in node.parents)
        ]
        progressed = bool(ready)
        for name in ready:
            placed[name] = waiting.pop(name)

    return [*placed.values(), *waiting.values()]


def lemma_names(nodes: Sequence[Node]) -> dict[str, str]:
    """Give every lemma a name the checker accepts.

    Args:
        nodes: The nodes in certificate order.

    Returns:
        Replay name -> certificate name, for the nodes that are not targets. A name that is
        already acceptable is kept.

    Example:
        >>> lemma_names([Node("l_wr", "x"), Node("a.b[3]", "y"), Node("a_b_3", "z")])
        {'l_wr': 'l_wr', 'a.b[3]': 'l_a_b_3', 'a_b_3': 'a_b_3'}
    """
    names: dict[str, str] = {}
    taken: set[str] = {node.name for node in nodes if LEMMA_NAME.fullmatch(node.name)}
    for node in nodes:
        if node.target:
            continue
        name = node.name
        if not LEMMA_NAME.fullmatch(name):
            base = LEMMA_PREFIX + NOT_ALPHANUMERIC.sub("_", name).strip("_")
            name = base
            suffix = 1
            while name in taken:
                suffix += 1
                name = f"{base}_{suffix}"
        taken.add(name)
        names[node.name] = name

    return names


def braced(words: Sequence[str]) -> str:
    """A Tcl list in braces.

    Example:
        >>> braced(["Hp", "N"]), braced([])
        ('{Hp N}', '{}')
    """
    return "{" + " ".join(words) + "}"


def build(
    proves: Sequence[Prove], targets: Mapping[str, str], observers: Sequence[str] = ()
) -> Certificate:
    """Write the certificate for the prove calls of one elaboration.

    Args:
        proves: The observed prove calls, in order.
        targets: Replay property name -> benchmark target name.
        observers: The observer file names for the certificate's `aux` line.

    Returns:
        The certificate text and the notes.

    Example:
        >>> le9 = Prop("le9", "assert", True, False, "q <= 9")
        >>> twin = Prop("le9__twin", "assume", True, False, "q <= 9")
        >>> goal = Prop("target", "assert", True, False, "q != 12")
        >>> calls = [Prove((le9,), (), engines=("Hp",), limit="60s"),
        ...          Prove((goal,), (twin,), stopats=("q",), engines=("N",), limit="60s")]
        >>> print(build(calls, {"target": "top.target"}).text, end="")
        lemma le9 {q <= 9} {} {} {{Hp} 60}
        target top.target {le9} {stopat q} {{N} 60}
    """
    nodes, notes = collect_nodes(proves, targets)
    sequence = ordered(nodes)
    names = lemma_names(sequence)
    skipped = sum(prop.type != "assert" for call in proves for prop in call.props)
    if skipped:
        notes.append(f"{skipped} cover proves of the replay are not targets: left out")

    lines = [f"aux {braced(observers)}"] if observers else []
    for node in sequence:
        parents = braced([names.get(parent, parent) for parent in node.parents])
        cuts = braced([word for cut in node.cuts for word in cut])
        how = f"{{{braced(node.engines)} {node.limit_s}}}"
        if node.target:
            lines.append(f"target {node.target} {parents} {cuts} {how}")
        else:
            expression = "{" + node.expression + "}"
            lines.append(
                f"lemma {names[node.name]} {expression} {parents} {cuts} {how}"
            )

    return Certificate("".join(line + "\n" for line in lines), tuple(notes))
