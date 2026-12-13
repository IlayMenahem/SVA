"""Turn a proof-check certificate into the ledgers and the replay that the explorer's tools read.

kind_sweep.py, minimize.py and build_site.py work on a task directory with one ledger per
target and a recorded `jgu run` of a replay script. A run of the certificate harness leaves
only `certs/<benchmark>/certificate.tcl`, so this writes the same layout from it:

    <out>/jasper-utils/                        copy of harness/jasper-utils
    <out>/formal/replay.tcl                    the certificate's proof nodes as jglib calls
    <out>/proof-runs/replay-001/run.json       the `jgu run` command of that replay
    <out>/proof-ledger-<id>.json               one per target, <id> from --target

    /opt/homebrew/bin/python3.12 certificate_replay.py \
        --certificate ../../results/<run>/tasks/reg/certs/reg_ch0/certificate.tcl \
        --benchmark <run>/benchmark --setup rvf/harness/instances/reg_ch0/setup.tcl \
        --target rvfi_testbench.checker_inst._assert_1=target_rs1 \
        --out ../../results/<run>/dag-explorer-data/replay/reg

The name of <out> is the task name under which kind_sweep.py runs the replay. The benchmark
tree must be unpacked on the host at $HOME/<benchmark>, as the orchestrator leaves it.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
JASPER_UTILS = REPO / "harness" / "jasper-utils"
REPLAY_TCL = "formal/replay.tcl"
REPLAY_RUN = "replay-001"
RUN_JSON = f"proof-runs/{REPLAY_RUN}/run.json"
REPLAY_TIMEOUT_S = "3000"
REPLAY_JOBS = "1"
LEDGER_SCHEMA = 1
PROOF_ENTRIES = ("lemma", "target")
SKIPPED_ENTRIES = ("aux", "witness")
OPEN, CLOSE = "{", "}"


@dataclass(frozen=True)
class Node:
    """One proof node of a certificate.

    Attributes:
        name: The lemma name, or the benchmark's name of the target.
        expression: The lemma's expression; empty for a target.
        parents: The lemmas the node assumes.
        engine: The first engine of the node.
        limit_s: The node's time limit in seconds.
    """

    name: str
    expression: str
    parents: tuple[str, ...]
    engine: str
    limit_s: str

    @property
    def is_target(self) -> bool:
        """Whether the node is a benchmark target."""
        return not self.expression


def tcl_words(text: str) -> list[str]:
    """Split a Tcl list of bare and braced words, without backslashes or quotes.

    Raises:
        ValueError: If a brace is not closed.

    Example:
        >>> tcl_words("lemma a {x |-> {y}} {} {Hp 60}")
        ['lemma', 'a', 'x |-> {y}', '', 'Hp 60']
    """
    words: list[str] = []
    current: list[str] = []
    depth = 0
    for char in text:
        if char == OPEN:
            depth += 1
            if depth == 1:
                continue
        elif char == CLOSE:
            depth -= 1
            if depth == 0:
                words.append("".join(current))
                current = []
                continue
        elif char.isspace() and depth == 0:
            if current:
                words.append("".join(current))
                current = []
            continue
        current.append(char)
    if depth:
        raise ValueError(f"unbalanced braces in: {text}")
    if current:
        words.append("".join(current))

    return words


def read_nodes(certificate: str, allow_cuts: bool = False) -> list[Node]:
    """The proof nodes of a certificate, in its order.

    ``allow_cuts`` accepts nodes with an abstraction, for ledgers without a replay.

    Raises:
        ValueError: If a proof node has an abstraction (the replay has no call for one) and
            ``allow_cuts`` is false, or an entry is of an unknown kind.
    """
    nodes = []
    for line in certificate.splitlines():
        words = tcl_words(line)
        if not words or words[0] in SKIPPED_ENTRIES:
            continue
        if words[0] not in PROOF_ENTRIES:
            raise ValueError(f"unknown certificate entry: {line}")
        kind, name, *rest = words
        expression = rest.pop(0) if kind == "lemma" else ""
        parents, cuts, how = rest
        if cuts and not allow_cuts:
            raise ValueError(
                f"{name} uses an abstraction, which a replay cannot express"
            )
        engines, limit_s = tcl_words(how)
        nodes.append(
            Node(name, expression, tuple(parents.split()), engines.split()[0], limit_s)
        )

    return nodes


def replay_script(
    nodes: Sequence[Node],
    benchmark: str,
    setup: str,
    settings: Sequence[str],
    ids: Mapping[str, str],
) -> str:
    """The jglib replay of the proof nodes.

    Args:
        nodes: The proof nodes, parents before children.
        benchmark: The benchmark tree on the host, relative to the home directory.
        setup: The benchmark setup script, a path in the tree.
        settings: NAME=VALUE environment settings of the setup script.
        ids: Target name -> ledger id.
    """
    lines = [
        "# Replay of a proof-check certificate; written by certificate_replay.py.",
        "source $::env(JGU_LIB)",
        f"set benchmark $::env(HOME)/{benchmark}",
        "set ::env(CHECK_ROOT) $benchmark",
        "set ::env(RVF_HARNESS) $benchmark/rvf/harness",
        "set ::env(RVF_SRC_ROOT) $benchmark/rvf/src",
        *(
            f"set ::env({name}) {{{value}}}"
            for name, value in (setting.split("=", 1) for setting in settings)
        ),
        f"source $benchmark/{setup}",
        "jgu::dag_init",
        f"jgu::caps {REPLAY_JOBS}",
        *(
            f"jgu::lemma {node.name} {{{node.expression}}}"
            for node in nodes
            if not node.is_target
        ),
        *(
            f"jgu::prove_node {node.name} {{{' '.join(node.parents)}}} {node.engine} "
            f"{node.limit_s} {ids.get(node.name, node.name)}"
            for node in nodes
        ),
        "jgu::finish",
    ]

    return "\n".join(lines) + "\n"


def ledger(
    nodes: Sequence[Node], target: str, ids: Mapping[str, str], scope: str
) -> dict[str, object]:
    """The ledger of one target: every lemma and that target, as the explorer reads them."""
    kept = [node for node in nodes if not node.is_target or node.name == target]
    obligations = [
        {
            "id": ids.get(node.name, node.name),
            "statement": node.expression or node.name,
            "scope": scope,
            "dependencies": list(node.parents),
        }
        for node in kept
    ]

    return {
        "schema_version": LEDGER_SCHEMA,
        "target": ids[target],
        "premises": [],
        "transformations": [],
        "obligations": obligations,
        "replay": {"run": RUN_JSON, "covers": []},
    }


def write_task(
    out: Path,
    certificate: str,
    benchmark: str,
    setup: str,
    settings: Sequence[str],
    ids: Mapping[str, str],
    host: str,
    ledger_only: bool = False,
) -> list[Path]:
    """Write the task directory; returns the ledger paths.

    ``ledger_only`` writes only the ledgers, for a DAG the explorer draws without Jasper
    (``structure_only``); the certificate may then use abstractions.

    Raises:
        FileExistsError: If out exists.
        ValueError: If a --target names no target of the certificate.
    """
    nodes = read_nodes(certificate, allow_cuts=ledger_only)
    targets = {node.name for node in nodes if node.is_target}
    if not set(ids) <= targets:
        raise ValueError(
            f"not targets of the certificate: {sorted(set(ids) - targets)}"
        )

    out.mkdir(parents=True)
    if ledger_only:
        return write_ledgers(out, nodes, ids, f"{setup} of {benchmark}")
    shutil.copytree(
        JASPER_UTILS,
        out / "jasper-utils",
        ignore=shutil.ignore_patterns("__pycache__", "tests"),
    )
    script = out / REPLAY_TCL
    script.parent.mkdir()
    script.write_text(replay_script(nodes, benchmark, setup, settings, ids))
    command = [
        sys.executable,
        str(out / "jasper-utils" / "bin" / "jgu"),
        "run",
        *("--host", host, "--root", f"{benchmark}-replay/{out.name}"),
        *("--run", REPLAY_RUN, "--tcl", REPLAY_TCL),
        *("--timeout", REPLAY_TIMEOUT_S, "--jobs", REPLAY_JOBS),
    ]
    run_json = out / RUN_JSON
    run_json.parent.mkdir(parents=True)
    run_json.write_text(json.dumps({"command": command}, indent=1) + "\n")

    return write_ledgers(out, nodes, ids, f"{setup} of {benchmark}")


def write_ledgers(
    out: Path, nodes: Sequence[Node], ids: Mapping[str, str], scope: str
) -> list[Path]:
    """Write one ledger per target into ``out``; returns their paths."""
    paths = []
    for target, identifier in ids.items():
        path = out / f"proof-ledger-{identifier}.json"
        path.write_text(json.dumps(ledger(nodes, target, ids, scope), indent=1) + "\n")
        paths.append(path)

    return paths


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument(
        "--benchmark", required=True, help="tree on the host, under $HOME"
    )
    parser.add_argument(
        "--setup", required=True, help="setup script, a path in the tree"
    )
    parser.add_argument("--setting", action="append", default=[], help="NAME=VALUE")
    parser.add_argument(
        "--target", action="append", required=True, help="<target name>=<ledger id>"
    )
    parser.add_argument("--host", default="vlsi-77")
    parser.add_argument(
        "--out", type=Path, required=True, help="task directory to create"
    )
    parser.add_argument(
        "--ledger-only",
        action="store_true",
        help="write only the ledgers (abstractions allowed), for a structure_only DAG",
    )
    args = parser.parse_args(argv)

    ids = dict(pair.split("=", 1) for pair in args.target)
    for path in write_task(
        args.out.resolve(),
        args.certificate.read_text(),
        args.benchmark,
        args.setup,
        args.setting,
        ids,
        args.host,
        args.ledger_only,
    ):
        print(path)

    return 0


if __name__ == "__main__":
    sys.exit(main())
