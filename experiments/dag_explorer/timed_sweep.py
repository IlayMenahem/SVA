"""Find the minimal supports of a certificate's nodes (``timed.tcl`` defines the check).

A set of lemmas supports a node when the node is k-inductive under it, k being the node's
induction depth under its declared parents (at most ``--kmax``). A node without such a depth
is checked by its own proof. Every check may take ``--limit-s`` seconds.

The benchmark tree, the certificate and the Tcl files are shipped to ``/tmp`` on every host.
The nodes are those the proof of the instance's target rests on. Each node with declared
parents gets a detached Jasper session of its own, the other nodes share one, and the sessions
are spread over the hosts. The result files are merged into
``<run>/dag-explorer-data/<out-name>/<instance>.json``, which ``minimize.py --scope timed``
reads.

    /opt/homebrew/bin/python3.12 timed_sweep.py --manifest instances-ibex.json \
        --instance ibex_insn_mul --tree refs/proof-check/rvf-ibex \
        --certificate ../../results/2026-12-08-proof-audit/certs/rvf-ibex/insn_mul_ch0 \
        --hosts vlsi-71,vlsi-72,vlsi-77

The sessions outlive the command: run it again with the same arguments to wait for them and
fetch the results. ``--restart`` discards an earlier run of the same name. With ``--slots N``
at most N sessions run at once on a host, over all the sweeps started with it, and the others
wait for their turn. ``--detach`` starts the sessions and returns without waiting for them.

A node whose check does not end in time even under its declared parents is not searched. To
search it with a longer limit, sweep it alone under another name and let its result replace
the first one, which then carries its own limit:

    ... --nodes qb_7_0 --limit-s 300 --out-name induction-l300 --retry-of induction
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import build_site
from certificate_replay import tcl_words

Json = dict[str, Any]

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TCL_FILES = (HERE / "timed.tcl", HERE / "minsup.tcl")
JG = "/tools/cadence2425/JASPER/jasper_2024.06p002/bin/jg"
REMOTE_TMP = "/tmp/dag_explorer_timed"
SSH = ("ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30")
META = "meta.json"
CERTIFICATE = "certificate.tcl"
RESULTS = "timed.json"
EXIT_CODE = "exit_code"
TARGET_NODE = "target"
SHARED_SESSION = "base"
DEFAULT_OUT_NAME = "induction"
DEFAULT_SCOPE = "ancestors"
SCOPES = ("ancestors", "declared", "rewire")
DEFAULT_MAX_CHECKS = 150
DEFAULT_KMAX = 4
DEFAULT_LIMIT_S = 60
POLL_S = 30
SLOTS_DIR = f"{REMOTE_TMP}/slots"
SLOT_POLL_S = 10
UNBOUNDED = 0
PROOF_ENTRIES = ("lemma", "target")


@dataclass(frozen=True)
class Budget:
    """The settings of a sweep.

    Attributes:
        scope: Which lemmas a node may assume (``timed.tcl``).
        max_checks: Checks after which the search of a node stops.
        kmax: Largest induction depth tried.
        limit_s: Seconds one proof of a check may take.
        slots: Sessions that may run at once on a host; ``UNBOUNDED`` for no bound.
    """

    scope: str
    max_checks: int
    kmax: int = DEFAULT_KMAX
    limit_s: int = DEFAULT_LIMIT_S
    slots: int = UNBOUNDED


@dataclass(frozen=True)
class Session:
    """One Jasper session.

    Attributes:
        name: Directory name of the session on its host.
        host: The ssh host that runs it.
        nodes: The nodes it searches.
    """

    name: str
    host: str
    nodes: tuple[str, ...]


def node_of(name: str, groups: Mapping[str, str], target: str) -> str:
    """The node a certificate entry belongs to: ``target``, its family or its own name."""
    if name == target:
        return TARGET_NODE

    return next(
        (group for group, pattern in groups.items() if re.search(pattern, name)),
        name,
    )


def declared_parents(
    certificate: str, groups: Mapping[str, str], target: str
) -> dict[str, set[str]]:
    """Map every node of a certificate to the nodes it declares as parents.

    Args:
        certificate: Text of ``certificate.tcl``.
        groups: Family id -> regular expression of its members' names.
        target: Name of the assert target that is the node ``target``.

    Targets without parents are not nodes. A family's parents inside itself are left out.

    Example: ``lemma a {x} {} {} {Hp 9}`` and ``target t {a} {} {Hp 9}`` with target ``t``
    give ``{"a": set(), "target": {"a"}}``.
    """
    parents: dict[str, set[str]] = {}
    for line in certificate.splitlines():
        words = tcl_words(line)
        if not words or words[0] not in PROOF_ENTRIES:
            continue
        name = words[1]
        declared = words[3].split() if words[0] == "lemma" else words[2].split()
        if words[0] == "target" and not declared:
            continue
        node = node_of(name, groups, target)
        outside = {node_of(parent, groups, target) for parent in declared} - {node}
        parents.setdefault(node, set()).update(outside)

    return parents


def certificate_target(targets: Sequence[str], wanted: str) -> str:
    """The certificate target that an instance's ledger names as its target.

    Args:
        targets: Names of the certificate's targets that have parents.
        wanted: The ledger's target id: a target's name, the last part of one (after the
            last dot, with or without its leading underscores) or any other id when the
            certificate has one such target.

    Raises:
        ValueError: No target, or more than one, fits.

    Example: ``["top.chk._assert_1", "top.chk._assert_16"]`` and ``assert_1`` give
    ``top.chk._assert_1``; ``["top.chk._assert_3"]`` and ``target`` give that target.
    """

    def last_part(name: str) -> str:
        return name.rsplit(".", 1)[-1].lstrip("_")

    fitting = [name for name in targets if name == wanted] or [
        name for name in targets if last_part(name) == last_part(wanted)
    ]
    if len(fitting) == 1:
        return fitting[0]
    if not fitting and len(targets) == 1:
        return targets[0]

    raise ValueError(f"target {wanted!r} fits {len(fitting)} of the targets {targets}")


def proof_of_target(parents: Mapping[str, set[str]]) -> dict[str, set[str]]:
    """The nodes the proof of the node ``target`` rests on, with their parents.

    Example: ``{"target": {"a"}, "a": set(), "b": set(), "other": {"b"}}`` gives
    ``{"target": {"a"}, "a": set()}``.
    """
    reached: dict[str, set[str]] = {}
    pending = [TARGET_NODE]
    while pending:
        node = pending.pop()
        if node not in reached:
            reached[node] = parents[node]
            pending.extend(sorted(parents[node]))

    return {node: reached[node] for node in parents if node in reached}


def plan_sessions(
    parents: Mapping[str, set[str]], hosts: Sequence[str]
) -> list[Session]:
    """One session per node with declared parents and one for all the others, hosts in turn.

    Example: nodes ``a`` (no parents) and ``t`` (parent ``a``) on hosts ``h1, h2`` give the
    sessions ``base`` on ``h1`` with ``a`` and ``t`` on ``h2`` with ``t``.
    """
    alone = tuple(node for node, declared in parents.items() if not declared)
    searched = [node for node, declared in parents.items() if declared]
    batches = [(SHARED_SESSION, alone)] if alone else []
    batches += [(node, (node,)) for node in searched]

    return [
        Session(name, hosts[index % len(hosts)], nodes)
        for index, (name, nodes) in enumerate(batches)
    ]


def wait_for_slot(slots: int) -> str:
    """Shell commands that block until one of a host's ``slots`` slots is free and take it.

    A slot is a lock file under ``SLOTS_DIR``, held through file descriptor 9 until the
    shell that ran the commands exits. Empty when ``slots`` is ``UNBOUNDED``.
    """
    if slots == UNBOUNDED:
        return ""

    return (
        f"mkdir -p {SLOTS_DIR}; while :; do for slot in $(seq {slots}); do "
        f"exec 9> {SLOTS_DIR}/$slot; flock -n 9 && break 2; done; "
        f"sleep {SLOT_POLL_S}; done; "
    )


def session_script(
    base: str,
    session: Session,
    setup: str,
    settings: Sequence[str],
    groups: Mapping[str, str],
    target: str,
    budget: Budget,
) -> str:
    """The shell commands that run one session in ``<base>/run/<name>`` and record its exit.

    The layout under ``base`` is the one of ``harness/proof-check/remote_check.sh``: the
    tree at the top, the certificate in ``cert/1``, the session two levels down, so the
    setup's relative settings keep their meaning. The session first waits for a slot of its
    host (``wait_for_slot``), which Jasper does not inherit.
    """
    directory = f"{base}/run/{session.name}"
    environment = {
        "CHECK_ROOT": base,
        "CHECK_SETUP": f"{base}/{setup}",
        "CHECK_CERT": f"{base}/cert/1/{CERTIFICATE}",
        "TIMED_TCL": f"{base}/timed/timed.tcl",
        "TIMED_OUT": f"{directory}/{RESULTS}",
        "TIMED_GROUPS": " ".join(
            f"{group}={pattern}" for group, pattern in groups.items()
        ),
        "TIMED_NODES": " ".join(session.nodes),
        "TIMED_TARGET": target,
        "TIMED_SCOPE": budget.scope,
        "TIMED_MAX_CHECKS": str(budget.max_checks),
        "TIMED_KMAX": str(budget.kmax),
        "TIMED_LIMIT_S": str(budget.limit_s),
    }
    assignments = " ".join(
        [f"{name}={shlex.quote(value)}" for name, value in environment.items()]
        + [shlex.quote(setting) for setting in settings]
    )

    return (
        f"mkdir -p {directory} && cd {directory} && ({wait_for_slot(budget.slots)}"
        f'env -i HOME="$PWD" PATH=/usr/bin:/bin CDS_LIC_FILE="$CDS_LIC_FILE" {assignments} '
        f"{JG} -batch -proj jgproj -tcl {base}/timed/timed.tcl "
        f"< /dev/null > jg.log 2>&1 9>&-; echo $? > {EXIT_CODE})"
    )


def remote_sh(host: str, script: str) -> str:
    """Run a shell script on a host and return what it printed.

    Raises:
        subprocess.CalledProcessError: The script failed.
    """
    done = subprocess.run(
        [*SSH, host, "sh", "-s"],
        input=script,
        capture_output=True,
        text=True,
        check=True,
    )

    return done.stdout


def ship(host: str, base: str, tree: str, certificate_dir: Path) -> None:
    """Unpack the benchmark tree, the certificate and the Tcl files under ``base`` on a host."""
    remote_sh(host, f"rm -rf {base} && mkdir -p {base}/cert/1 {base}/timed")
    archive = subprocess.run(
        ["git", "archive", tree], cwd=REPO, capture_output=True, check=True
    ).stdout
    subprocess.run([*SSH, host, "tar", "-x", "-C", base], input=archive, check=True)
    for directory, files in (
        (f"{base}/cert/1", sorted(certificate_dir.iterdir())),
        (f"{base}/timed", TCL_FILES),
    ):
        packed = subprocess.run(
            [
                "tar",
                "--no-xattrs",
                "-c",
                "-C",
                str(files[0].parent),
                *[f.name for f in files],
            ],
            capture_output=True,
            check=True,
        ).stdout
        subprocess.run(
            [*SSH, host, "tar", "-x", "-C", directory], input=packed, check=True
        )


def started(host: str, base: str) -> bool:
    """True when a run exists under ``base`` on the host."""
    return remote_sh(host, f"test -d {base}/run && echo yes || true").strip() == "yes"


def start(host: str, scripts: Sequence[str]) -> None:
    """Start the sessions of one host, detached from the ssh connection."""
    lines = [
        f"nohup sh -c {shlex.quote(script)} > /dev/null 2>&1 &" for script in scripts
    ]
    remote_sh(host, "\n".join(lines) + "\n")


def unfinished(base: str, sessions: Sequence[Session]) -> list[Session]:
    """The sessions that have not written their exit code yet."""
    waiting = []
    for host in sorted({session.host for session in sessions}):
        done = remote_sh(
            host, f"cd {base}/run && ls */{EXIT_CODE} 2> /dev/null || true"
        )
        finished = {line.split("/")[0] for line in done.split()}
        waiting += [s for s in sessions if s.host == host and s.name not in finished]

    return waiting


def fetch(base: str, session: Session) -> Json:
    """The results document of a finished session.

    Raises:
        RuntimeError: The session failed or searched fewer nodes than it was given.
    """
    directory = f"{base}/run/{session.name}"
    code = remote_sh(session.host, f"cat {directory}/{EXIT_CODE}").strip()
    text = remote_sh(session.host, f"cat {directory}/{RESULTS} 2> /dev/null || true")
    document: Json = json.loads(text) if text.strip() else {"results": [], "proofs": []}
    found = {result["node"] for result in document["results"]}
    if code != "0" or found != set(session.nodes):
        raise RuntimeError(
            f"session {session.name} on {session.host} ended with exit code {code} and "
            f"{len(found)} of {len(session.nodes)} nodes; see {directory}/jg.log"
        )

    return document


def merge(documents: Sequence[Json], budget: Budget) -> Json:
    """One results document from those of the sessions."""
    return {
        "kmax": budget.kmax,
        "limit_s": budget.limit_s,
        "scope": budget.scope,
        "results": [result for document in documents for result in document["results"]],
        "proofs": [proof for document in documents for proof in document["proofs"]],
    }


def with_retried(swept: Json, retried: Json) -> Json:
    """A results document with the nodes of ``retried`` taken from there.

    Args:
        swept: A results document.
        retried: A results document of some of its nodes, swept with another time limit.

    Returns:
        ``swept`` with the result of every node of ``retried`` replaced by the one there,
        which gets the time limit of ``retried`` as ``limit_s``. The proofs of the members
        of a replaced node are replaced by those of ``retried``.

    Example: with ``swept`` holding the nodes ``a`` and ``b`` and ``retried`` holding ``b``
    at ``limit_s`` 300, the result has ``a`` as in ``swept`` and ``b`` as in ``retried``
    with ``"limit_s": 300``.
    """
    taken = {result["node"] for result in retried["results"]}
    members = {
        member["id"]
        for document in (swept, retried)
        for result in document["results"]
        if result["node"] in taken
        for member in result["members"]
    }
    kept_results = [r for r in swept["results"] if r["node"] not in taken]
    kept_proofs = [proof for proof in swept["proofs"] if proof["id"] not in members]
    retaken = [{**r, "limit_s": retried["limit_s"]} for r in retried["results"]]

    return {
        **swept,
        "results": [*kept_results, *retaken],
        "proofs": [*kept_proofs, *retried["proofs"]],
    }


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--instance", required=True, help="instance id in the manifest")
    parser.add_argument(
        "--certificate",
        type=Path,
        required=True,
        help=f"directory with {CERTIFICATE}, its observers and {META} (setup, settings)",
    )
    parser.add_argument("--tree", required=True, help="git tree of the benchmark")
    parser.add_argument("--hosts", required=True, help="comma separated ssh hosts")
    parser.add_argument("--kmax", type=int, default=DEFAULT_KMAX)
    parser.add_argument("--limit-s", type=int, default=DEFAULT_LIMIT_S)
    parser.add_argument("--scope", choices=SCOPES, default=DEFAULT_SCOPE)
    parser.add_argument("--max-checks", type=int, default=DEFAULT_MAX_CHECKS)
    parser.add_argument(
        "--slots",
        type=int,
        default=UNBOUNDED,
        help="sessions that may run at once on a host (default: no bound)",
    )
    parser.add_argument(
        "--out-name",
        default=DEFAULT_OUT_NAME,
        help="directory under dag-explorer-data, and part of the run's name on the hosts",
    )
    parser.add_argument("--nodes", help="comma separated nodes (default all)")
    parser.add_argument(
        "--retry-of",
        help="directory under dag-explorer-data whose document takes these nodes from "
        "this run (with_retried); use it with --nodes, another --limit-s and --out-name",
    )
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--detach", action="store_true")

    return parser.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    """Run or resume a sweep, wait for its sessions and write the merged results."""
    args = parse_args(argv)
    manifest = build_site.read_json(args.manifest)
    meta = build_site.read_json(args.certificate / META)
    if manifest is None or meta is None:
        print(
            f"{args.manifest} or {args.certificate / META} not found", file=sys.stderr
        )
        return 1
    spec = next(s for s in manifest["instances"] if s["id"] == args.instance)
    certificate = (args.certificate / CERTIFICATE).read_text()
    groups: dict[str, str] = spec.get("groups", {})
    targets = [
        words[1]
        for words in map(tcl_words, certificate.splitlines())
        if words and words[0] == "target" and words[2]
    ]
    run_dir = build_site.resolve_run_dir(manifest["run_dir"], args.manifest)
    ledger = build_site.read_json(run_dir / spec["ledger"])
    if ledger is None:
        print(f"ledger {run_dir / spec['ledger']} not found", file=sys.stderr)
        return 1
    try:
        target = certificate_target(targets, ledger["target"])
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    parents = proof_of_target(declared_parents(certificate, groups, target))
    if args.nodes:
        parents = {node: parents[node] for node in args.nodes.split(",")}
    hosts = args.hosts.split(",")
    budget = Budget(args.scope, args.max_checks, args.kmax, args.limit_s, args.slots)
    base = f"{REMOTE_TMP}/{args.instance}-{args.out_name}"
    sessions = plan_sessions(parents, hosts)
    for host in hosts:
        if args.restart or not started(host, base):
            ship(host, base, args.tree, args.certificate)
            start(
                host,
                [
                    session_script(
                        base,
                        s,
                        meta["setup"],
                        meta["settings"],
                        groups,
                        target,
                        budget,
                    )
                    for s in sessions
                    if s.host == host
                ],
            )
            print(f"started {sum(s.host == host for s in sessions)} sessions on {host}")
    if args.detach:
        return 0
    while waiting := unfinished(base, sessions):
        print(f"waiting for {len(waiting)} of {len(sessions)} sessions", flush=True)
        time.sleep(POLL_S)
    document = merge([fetch(base, session) for session in sessions], budget)
    out = run_dir / build_site.DATA_DIR_NAME / args.out_name / f"{args.instance}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {len(document['results'])} nodes to {out}")
    if args.retry_of:
        first = out.parent.parent / args.retry_of / out.name
        swept = build_site.read_json(first)
        if swept is None:
            print(f"{first} not found", file=sys.stderr)
            return 1
        first.write_text(
            json.dumps(with_retried(swept, document), indent=1) + "\n", encoding="utf-8"
        )
        print(f"replaced {len(document['results'])} nodes in {first}")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
