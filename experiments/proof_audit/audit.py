"""Run every extracted certificate through harness/proof-check and write the audit report.

    /opt/homebrew/bin/python3.12 audit.py --certs <dir> --hosts vlsi-72,vlsi-71 --jobs 4
    /opt/homebrew/bin/python3.12 audit.py --certs <dir> --hosts vlsi-72 --complete-targets
    /opt/homebrew/bin/python3.12 audit.py --certs <dir> --report REPORT.md

Each <certs>/<suite>/<benchmark>/ with a certificate.tcl and meta.json (extract_cert.py) is
checked by run_check.sh against the tree refs/proof-check/<suite>. A host runs one batch at a
time, and the --jobs checks of a batch run there at once. The checker's output is saved beside
the certificate as check.txt. A certificate that already has a check.txt is skipped, so an
interrupted audit can be restarted. Output without a verdict (the connection to the host
failed) or with a void verdict (the user had another process on the host) goes to
check.error.txt, and the certificate is tried again on the next start.

A replay may prove only some targets of its benchmark, the ones plain Jasper left open.
--complete-targets (with --hosts) first asks the checker for each unchecked benchmark's targets
and adds every target the certificate lacks as a node without parents, so that the whole
benchmark is checked.

Nothing here is trusted: the report rows are read from the check.txt files, whose TREE and
CHECK lines are written by run_check.sh and name the tree and the setup that were checked.
"""

from __future__ import annotations

import argparse
import json
import queue
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

sys.path.insert(0, str(REPO / "harness" / "proof-check"))
from batch import Job, run_batch

REF_PREFIX = "refs/proof-check/"
CERTIFICATE = "certificate.tcl"
META = "meta.json"
CHECK = "check.txt"
CHECK_ERROR = "check.error.txt"
VOID_REASONS = ("this user has other processes", "a shipped file changed")
DEFAULT_JOBS = 4
MISSING_TARGETS = "VERDICT FAIL targets without a node: "
PLAIN_ENGINES = "{{Hp N} 900}"
VERDICT_PREFIX = "VERDICT "
NODE_PREFIX = "NODE "
TREE_PREFIX = "TREE "
OBSERVER_PREFIX = "OBSERVER "
PASS = "PASS"
NOT_RUN = "not run"


@dataclass(frozen=True)
class Row:
    """One line of the report.

    Attributes:
        suite: The benchmark tree name.
        benchmark: The certificate's directory name.
        verdict: `PASS`, `FAIL <reason>` or `not run`.
        tree: The id of the benchmark tree the check used, empty when it has not run.
        nodes: The number of nodes the checker proved or tried.
        seconds: The sum of the proof times Jasper reported.
        observers: The observer files, each with its line count.
        notes: The extraction notes of meta.json.
    """

    suite: str
    benchmark: str
    verdict: str
    tree: str
    nodes: int
    seconds: float
    observers: tuple[str, ...]
    notes: tuple[str, ...]


def certificate_dirs(root: Path) -> list[Path]:
    """The certificate directories under root, sorted."""
    return sorted(path.parent for path in root.glob(f"*/*/{CERTIFICATE}"))


def tree_of(suite: str) -> str:
    """The id of the benchmark tree kept as refs/proof-check/<suite>.

    Raises:
        subprocess.CalledProcessError: If the ref does not exist.
    """
    done = subprocess.run(
        ["git", "rev-parse", f"{REF_PREFIX}{suite}^{{tree}}"],
        cwd=REPO,
        check=True,
        stdout=subprocess.PIPE,
    )

    return done.stdout.decode().strip()


def jobs_of(directories: Sequence[Path], certificates: Sequence[Path]) -> list[Job]:
    """The checker jobs of some certificate directories, with the setups of their meta.json.

    Args:
        directories: The directories whose meta.json name the setup and its settings.
        certificates: For each of them, the directory with the certificate.tcl to check.
    """
    metas = [json.loads((directory / META).read_text()) for directory in directories]

    return [
        Job(meta["setup"], certificate, tuple(meta["settings"]))
        for meta, certificate in zip(metas, certificates, strict=True)
    ]


def suite_of(directory: Path) -> str:
    """The benchmark tree name of a certificate directory, <certs>/<suite>/<benchmark>."""
    return directory.parent.name


def batches(directories: Sequence[Path], size: int) -> list[list[Path]]:
    """Group certificate directories into batches of one suite and at most `size` jobs.

    Certificates of similar length share a batch, because a batch lasts as long as its
    longest check.

    Example:
        Five directories of one suite with size 4 give a batch of four and a batch of one.
    """

    def length(directory: Path) -> int:
        return len((directory / CERTIFICATE).read_text())

    ordered = sorted(directories, key=lambda path: (suite_of(path), length(path)))
    groups: list[list[Path]] = []
    for directory in ordered:
        last = groups[-1] if groups else []
        if last and len(last) < size and suite_of(last[0]) == suite_of(directory):
            last.append(directory)
        else:
            groups.append([directory])

    return groups


def in_parallel(
    work: Callable[[list[Path], str], None],
    groups: Sequence[list[Path]],
    hosts: Sequence[str],
) -> None:
    """Call work(batch, host) for every batch, one batch at a time per host."""
    free: queue.Queue[str] = queue.Queue()
    for host in hosts:
        free.put(host)

    def execute(group: list[Path]) -> None:
        host = free.get()
        try:
            work(group, host)
        finally:
            free.put(host)

    with ThreadPoolExecutor(max_workers=len(hosts)) as pool:
        list(pool.map(execute, groups))


def check(directories: list[Path], host: str) -> None:
    """Check one batch and save the checker's output beside each certificate.

    Output with a verdict goes to check.txt. Output without one, or with a verdict that says
    the check was void, goes to check.error.txt, so the certificate is checked again.

    Args:
        directories: Certificate directories of one suite.
        host: The ssh host that runs Jasper.
    """
    tree = tree_of(suite_of(directories[0]))
    texts = run_batch(host, tree, jobs_of(directories, directories), REPO)
    for directory, text in zip(directories, texts, strict=True):
        verdict = next(
            (line for line in text.splitlines() if line.startswith(VERDICT_PREFIX)), ""
        )
        settled = bool(verdict) and not any(
            reason in verdict for reason in VOID_REASONS
        )
        (directory / (CHECK if settled else CHECK_ERROR)).write_text(text)
        outcome = verdict or (text.strip().splitlines() or ["no output"])[-1]
        print(f"{suite_of(directory)}/{directory.name} {host} {outcome}", flush=True)


def complete_targets(directories: list[Path], host: str) -> None:
    """Add the benchmark targets that the certificates of one batch have no node for.

    The checker is asked for each benchmark's targets with an empty certificate, which costs
    one elaboration. Each target a certificate lacks becomes a `target` line without parents
    or abstractions, proved with the engines of PLAIN_ENGINES. A benchmark whose targets the
    checker did not list is reported and left as it is.

    Args:
        directories: Certificate directories of one suite.
        host: The ssh host that runs Jasper.
    """
    with tempfile.TemporaryDirectory() as scratch:
        empty = Path(scratch)
        (empty / CERTIFICATE).write_text("")
        tree = tree_of(suite_of(directories[0]))
        jobs = jobs_of(directories, [empty] * len(directories))
        texts = run_batch(host, tree, jobs, REPO)

    for directory, text in zip(directories, texts, strict=True):
        listed = [
            line for line in text.splitlines() if line.startswith(MISSING_TARGETS)
        ]
        added = add_targets(directory, listed[0]) if listed else None
        outcome = (
            f"{added} targets added"
            if added is not None
            else f"targets not completed: {text.strip()[-200:]}"
        )
        print(f"{suite_of(directory)}/{directory.name}: {outcome}", flush=True)


def add_targets(directory: Path, listed: str) -> int:
    """Append a plain `target` node for each listed target a certificate does not claim.

    Args:
        directory: A certificate directory.
        listed: The checker's verdict line that names every target of the benchmark.

    Returns:
        The number of targets added.
    """
    certificate = directory / CERTIFICATE
    claimed = {
        line.split()[1]
        for line in certificate.read_text().splitlines()
        if line.split()[:1] in (["target"], ["witness"])
    }
    missing = [
        name
        for name in listed.removeprefix(MISSING_TARGETS).split()
        if name not in claimed
    ]
    if missing:
        with certificate.open("a") as out:
            out.writelines(
                f"target {name} {{}} {{}} {PLAIN_ENGINES}\n" for name in missing
            )
        meta = json.loads((directory / META).read_text())
        meta["notes"].append(
            f"{len(missing)} targets the replay did not prove: added without parents"
        )
        (directory / META).write_text(json.dumps(meta, indent=1) + "\n")

    return len(missing)


def read_row(directory: Path) -> Row:
    """Summarize one certificate directory from its check.txt and meta.json.

    Example:
        A check.txt holding `VERDICT PASS` and `NODE a proven time_s=1.5 with=` gives a row
        with verdict `PASS`, nodes 1 and seconds 1.5.
    """
    meta = json.loads((directory / META).read_text())
    path = directory / CHECK
    lines = path.read_text().splitlines() if path.exists() else []
    verdicts = [
        line.removeprefix(VERDICT_PREFIX)
        for line in lines
        if line.startswith(VERDICT_PREFIX)
    ]
    nodes = [line for line in lines if line.startswith(NODE_PREFIX)]
    times = [
        float(word.removeprefix("time_s="))
        for line in nodes
        for word in line.split()
        if word.startswith("time_s=")
    ]

    return Row(
        suite=meta["suite"],
        benchmark=directory.name,
        verdict=verdicts[0] if verdicts else NOT_RUN,
        tree=next(
            (
                line.removeprefix(TREE_PREFIX)
                for line in lines
                if line.startswith(TREE_PREFIX)
            ),
            "",
        ),
        nodes=len(nodes),
        seconds=sum(times),
        observers=tuple(
            line.removeprefix(OBSERVER_PREFIX)
            for line in lines
            if line.startswith(OBSERVER_PREFIX)
        ),
        notes=tuple(meta["notes"]),
    )


def report(rows: Sequence[Row]) -> str:
    """The audit report in Markdown: totals per suite, then one row per certificate."""
    lines = ["# Proof audit", ""]
    suites = sorted({row.suite for row in rows})
    lines += [
        "| Suite | Certificates | PASS | FAIL | Not run | Benchmark tree |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for suite in suites:
        mine = [row for row in rows if row.suite == suite]
        passed = sum(row.verdict == PASS for row in mine)
        missing = sum(row.verdict == NOT_RUN for row in mine)
        trees = ", ".join(sorted({row.tree for row in mine if row.tree}))
        lines.append(
            f"| {suite} | {len(mine)} | {passed} | {len(mine) - passed - missing} "
            f"| {missing} | {trees} |"
        )
    for suite in suites:
        lines += ["", f"## {suite}", ""]
        lines += [
            "| Benchmark | Verdict | Nodes | Proof s | Observers | Notes |",
            "|---|---|---:|---:|---|---|",
        ]
        for row in (row for row in rows if row.suite == suite):
            cells = [
                row.benchmark,
                row.verdict,
                str(row.nodes),
                f"{row.seconds:.1f}",
                "; ".join(row.observers),
                "; ".join(row.notes),
            ]
            lines.append(
                "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"
            )

    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--certs", type=Path, required=True, help="certificate root")
    parser.add_argument("--hosts", default="", help="comma separated check hosts")
    parser.add_argument(
        "--complete-targets",
        action="store_true",
        help="before checking, add the benchmark targets a certificate lacks",
    )
    parser.add_argument(
        "--jobs", type=int, default=DEFAULT_JOBS, help="checks a host runs at once"
    )
    parser.add_argument("--report", type=Path, help="write the Markdown report here")
    args = parser.parse_args(argv)

    directories = certificate_dirs(args.certs)
    hosts = args.hosts.split(",") if args.hosts else []
    pending = [path for path in directories if not (path / CHECK).exists()]
    if args.complete_targets and hosts:
        in_parallel(complete_targets, batches(pending, args.jobs), hosts)
    if hosts:
        in_parallel(check, batches(pending, args.jobs), hosts)
    if args.report:
        args.report.write_text(report([read_row(path) for path in directories]))

    return 0


if __name__ == "__main__":
    sys.exit(main())
