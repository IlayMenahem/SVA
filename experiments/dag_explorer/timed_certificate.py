"""Write the certificate of a minimal DAG found by ``minimize.py --scope timed``.

The new certificate keeps the nodes of the minimal DAG. Each node assumes the parents that
its support gives it (the rule of ``timed.tcl``) and keeps its time limit. Targets without
parents and observers are copied unchanged. The other targets with parents keep the parents
they declare, and so does every lemma that only their proofs use. A node keeps its engine,
which was chosen for its original parents: ``--engine NAME=ENGINES`` names another one for a
node that its engine no longer proves in time.

    /opt/homebrew/bin/python3.12 timed_certificate.py --manifest instances-ibex.json \
        --instance ibex_insn_mul \
        --certificate ../../results/2026-12-08-proof-audit/certs/rvf-ibex/insn_mul_ch0 \
        [--engine rvfi_testbench.checker_inst._assert_15=Hp]

writes ``<run>/dag-explorer-data/minimized/<supports>/certs/<instance>/``: the certificate,
its observers and ``meta.json``, ready for ``harness/proof-check/run_check.sh``.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import build_site
from certificate_replay import tcl_words
from timed_sweep import (
    CERTIFICATE,
    DEFAULT_OUT_NAME,
    META,
    TARGET_NODE,
    certificate_target,
    node_of,
)

HERE = Path(__file__).resolve().parent
LEMMA = "lemma"
TARGET = "target"
CERTS_DIR = "certs"


@dataclass(frozen=True)
class Proof:
    """One lemma or target line of a certificate.

    Attributes:
        kind: ``lemma`` or ``target``.
        name: The lemma name or the target's property name.
        expression: The lemma's expression; empty for a target.
        parents: The lemmas the node assumes.
        cuts: The node's abstractions, as written.
        engines: The node's engines, as written.
        limit_s: The node's time limit, as written.
    """

    kind: str
    name: str
    expression: str
    parents: tuple[str, ...]
    cuts: str
    engines: str
    limit_s: str

    def line(self, parents: Sequence[str], engines: str) -> str:
        """The certificate line of this node with other parents and engines."""
        subject = (
            f"{self.name} {{{self.expression}}}" if self.kind == LEMMA else self.name
        )

        return (
            f"{self.kind} {subject} {{{' '.join(parents)}}} {{{self.cuts}}} "
            f"{{{{{engines}}} {self.limit_s}}}"
        )


def parse_proof(line: str) -> Proof | None:
    """The lemma or target on a certificate line; None for any other line."""
    words = tcl_words(line)
    if not words or words[0] not in (LEMMA, TARGET):
        return None
    kind, name, *rest = words
    expression = rest.pop(0) if kind == LEMMA else ""
    parents, cuts, how = rest
    engines, limit_s = tcl_words(how)

    return Proof(kind, name, expression, tuple(parents.split()), cuts, engines, limit_s)


def member_parents(
    proof: Proof,
    support: Sequence[str],
    node_by_name: Mapping[str, str],
    declared: Mapping[str, set[str]],
    members: Mapping[str, Sequence[str]],
) -> list[str]:
    """The lemmas a member assumes when its node assumes ``support`` (rule of ``timed.tcl``).

    Args:
        proof: The member.
        support: The nodes that the member's node assumes.
        node_by_name: Lemma or target name -> its node.
        declared: Node -> the nodes the certificate declares as its parents.
        members: Node -> the names of its members.

    A member keeps the parents it declares inside its own node and in the assumed nodes; an
    assumed node that its node does not declare is assumed whole.

    Example: member ``c2`` with parents ``c1 s1 d1`` in node ``c_k`` (declared ``s_k``,
    ``d_k``) under support ``s_k, x`` gives ``c1 s1`` and every member of ``x``.
    """
    own = node_by_name[proof.name]
    kept = [
        parent
        for parent in proof.parents
        if node_by_name[parent] == own or node_by_name[parent] in support
    ]
    whole = [
        name for node in support if node not in declared[own] for name in members[node]
    ]

    return sorted(set(kept) | set(whole))


def ordered(
    lines: Mapping[str, str], parents: Mapping[str, Sequence[str]]
) -> list[str]:
    """The lines of the kept nodes with every parent before its children.

    Args:
        lines: Node name -> its line, in the certificate's order.
        parents: Node name -> the kept nodes it assumes.

    The certificate's order is kept wherever it already satisfies this.
    """
    placed: dict[str, str] = {}

    def place(name: str) -> None:
        if name in placed:
            return
        for parent in parents[name]:
            place(parent)
        placed[name] = lines[name]

    for name in lines:
        place(name)

    return list(placed.values())


def reachable(roots: Sequence[str], parents: Mapping[str, Sequence[str]]) -> set[str]:
    """The roots and every node they reach through ``parents``.

    Example: roots ``["t"]`` with ``{"t": ["a"], "a": [], "b": ["a"]}`` give ``{"t", "a"}``.
    """
    reached: set[str] = set()
    pending = list(roots)
    while pending:
        node = pending.pop()
        if node not in reached:
            reached.add(node)
            pending.extend(parents[node])

    return reached


def minimal_certificate(
    certificate: str,
    groups: Mapping[str, str],
    supports: Mapping[str, Sequence[str]],
    engines: Mapping[str, str] | None = None,
    target: str | None = None,
) -> str:
    """The certificate of a minimal DAG.

    Args:
        certificate: Text of the original ``certificate.tcl``.
        groups: Family id -> regular expression of its members' names.
        supports: Kept node -> the nodes it assumes in the minimal DAG; the DAG's target is
            the node ``target``.
        engines: Lemma or target name -> the engines that replace its own.
        target: Name of the target the DAG proves; may be left out when the certificate
            has one target with parents.

    Returns:
        The lines that are neither lemmas nor targets with parents, unchanged and in place of
        the first of them, then the kept lemmas, then the targets. A node outside the
        minimal DAG that another target with parents needs keeps its declared parents.

    Raises:
        ValueError: ``target`` is not a target with parents, or it is left out and the
            certificate does not have exactly one.
    """
    proofs = [proof for proof in map(parse_proof, certificate.splitlines()) if proof]
    proved = [p.name for p in proofs if p.kind == TARGET and p.parents]
    if target is None and len(proved) != 1:
        raise ValueError(f"expected one target with parents, found {proved}")
    chosen = proved[0] if target is None else target
    if chosen not in proved:
        raise ValueError(f"{chosen} is not a target with parents: {proved}")
    node_by_name = {
        proof.name: node_of(proof.name, groups, chosen)
        for proof in proofs
        if proof.kind == LEMMA or proof.parents
    }
    members: dict[str, list[str]] = {}
    declared: dict[str, set[str]] = {}
    for proof in proofs:
        if proof.name not in node_by_name:
            continue
        node = node_by_name[proof.name]
        members.setdefault(node, []).append(proof.name)
        declared.setdefault(node, set()).update(
            node_by_name[parent] for parent in proof.parents
        )
    assumed: dict[str, Sequence[str]] = {
        node: supports.get(node, sorted(declared[node] - {node})) for node in declared
    }
    needed = reachable([node_by_name[name] for name in proved], assumed)
    kept = {
        proof.name: member_parents(
            proof, assumed[node_by_name[proof.name]], node_by_name, declared, members
        )
        for proof in proofs
        if node_by_name.get(proof.name) in needed
    }
    by_name = {proof.name: proof for proof in proofs}
    new_lines = {
        name: by_name[name].line(
            parents, (engines or {}).get(name, by_name[name].engines)
        )
        for name, parents in kept.items()
    }
    lemmas = {n: line for n, line in new_lines.items() if by_name[n].kind == LEMMA}
    rewritten = set(node_by_name)
    head = []
    plain_targets = []
    for line in certificate.splitlines():
        parsed = parse_proof(line)
        if parsed is None and line.strip():
            head.append(line)
        elif parsed is not None and parsed.name not in rewritten:
            plain_targets.append(line)

    targets = [new_lines[name] for name in proved]

    return "\n".join([*head, *ordered(lemmas, kept), *targets, *plain_targets, ""])


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--instance", required=True, help="instance id in the manifest")
    parser.add_argument(
        "--certificate",
        type=Path,
        required=True,
        help=f"directory of the original {CERTIFICATE}, its observers and {META}",
    )
    parser.add_argument(
        "--supports",
        default=DEFAULT_OUT_NAME,
        help=f"directory under dag-explorer-data with the supports (default {DEFAULT_OUT_NAME})",
    )
    parser.add_argument(
        "--engine",
        action="append",
        default=[],
        metavar="NAME=ENGINES",
        help="engines of one lemma or target in the new certificate; may be repeated",
    )

    return parser.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    """Write the certificate directory of one instance's minimal DAG."""
    args = parse_args(argv)
    manifest = build_site.read_json(args.manifest)
    if manifest is None:
        print(f"manifest {args.manifest} not found", file=sys.stderr)
        return 1
    spec = next(s for s in manifest["instances"] if s["id"] == args.instance)
    data_dir = (
        build_site.resolve_run_dir(manifest["run_dir"], args.manifest)
        / build_site.DATA_DIR_NAME
    )
    minimized_dir = data_dir / build_site.MINIMIZED_DIR / args.supports
    minimized = build_site.read_json(minimized_dir / f"{args.instance}.json")
    if minimized is None:
        print(f"no minimal DAG of {args.instance}", file=sys.stderr)
        return 1
    certificate = (args.certificate / CERTIFICATE).read_text()
    proved = [
        proof.name
        for proof in map(parse_proof, certificate.splitlines())
        if proof and proof.kind == TARGET and proof.parents
    ]
    text = minimal_certificate(
        certificate,
        spec.get("groups", {}),
        {
            TARGET_NODE if node["id"] == minimized["target"] else node["id"]: node[
                "support"
            ]
            for node in minimized["nodes"]
        },
        dict(override.split("=", 1) for override in args.engine),
        certificate_target(proved, minimized["target"]),
    )
    out = minimized_dir / CERTS_DIR / args.instance
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(args.certificate, out, ignore=shutil.ignore_patterns("check.txt"))
    (out / CERTIFICATE).write_text(text)
    lemmas = sum(
        proof is not None and proof.kind == LEMMA
        for proof in map(parse_proof, text.splitlines())
    )
    print(f"wrote {out}: {lemmas} lemmas")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
