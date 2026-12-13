"""Find the design lines in the cone of influence of every dag_explorer target.

Each manifest instance is matched to its proof-audit certificate directory, whose ``meta.json``
names the benchmark tree (``refs/proof-check/<suite>``), the setup script and its settings.
For every benchmark, ``cone.tcl`` runs once in Jasper on the host and lists, for the wanted
targets and for the benchmark's assumes, the source lines that drive a signal of their
transitive fan-in. Per instance, the cone of its target joined with the cone of the assumes is
written to ``<run_dir>/dag-explorer-data/design/<instance>.json``, and every file it names is
copied from the tree into ``design/files/<path in the tree>``; ``build_site.py`` embeds both.

Usage::

    /opt/homebrew/bin/python3.12 design_cone.py [--manifest instances-ibex.json ...] [--host vlsi-72]
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from build_site import DATA_DIR_NAME, default_manifests, resolve_run_dir

Json = dict[str, Any]
Range = tuple[int, int]

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CERTS = REPO / "results" / "2026-12-08-proof-audit" / "certs"
TREE_REF = "refs/proof-check/{suite}"
DESIGN_DIR = "design"
FILES_DIR = "files"
HOST = "vlsi-72"
JOBS = 4
ALL_TARGETS = "*"
ASSUMES_TAG = "@assumes"
SINGLE_TARGET_SUITES = ("lrgmin-hard", "mul-module")
LRGMIN_COPY = "bench_with_target.sv"
CONE_SCRIPT = HERE / "cone.tcl"
SSH = ("ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30")
JASPER = "/tools/cadence2425/JASPER/jasper_2024.06p002/bin/jg"
TIMEOUT_S = 3600
ASSERT_IN_ID = re.compile(r"(?:^|_)assert_(\d+)$")
ASSERT_IN_TEXT = re.compile(r"\._assert_(\d+)\b")
CERT_TARGET = re.compile(r"^target (\S+) \{([^}]*)\}", re.MULTILINE)
END_PROPERTY = re.compile(r"\bendproperty\b")
PROPERTY_START = re.compile(r"^\s*property\b")

# Runs every job of <work>/jobs ("<n>\t<setup>\t<wanted>\t<settings>"), JOBS at a time, each in
# <work>/run/<n>, and prints "JOB <n> <exit status>" lines.
REMOTE_RUNNER = """set -euf
work=$1
jobs=$2
mkdir -p "$work/run"
run_job() {
    mkdir -p "$work/run/$1" && cd "$work/run/$1"
    status=0
    env HOME="$PWD" CHECK_ROOT="$work" CHECK_SETUP="$work/$2" CONE_PROPS="$3" $4 \\
        "@@JASPER@@" -batch -proj jgproj -tcl "$work/cone.tcl" < /dev/null > jg.log 2>&1 || status=$?
    echo "JOB $1 $status"
}
running=0
while IFS='\t' read -r n setup wanted settings; do
    run_job "$n" "$setup" "$wanted" "$settings" &
    running=$((running + 1))
    if [ "$running" -ge "$jobs" ]; then wait; running=0; fi
done < "$work/jobs"
wait
""".replace("@@JASPER@@", JASPER)


@dataclass(frozen=True)
class Benchmark:
    """One benchmark setup of a proof-check tree."""

    suite: str
    setup: str
    settings: tuple[str, ...]


@dataclass(frozen=True)
class Target:
    """One explorer instance and the target of the benchmark its proof DAG proves."""

    instance: str
    data_dir: Path
    benchmark: Benchmark
    wanted: str


def audit_metas(certs: Path) -> dict[str, tuple[Path, Json]]:
    """Return explorer instance id -> (certificate directory, meta.json) of the proof audit."""
    found: dict[str, tuple[Path, Json]] = {}
    for meta_path in sorted(certs.glob("*/*/meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        for instance in meta["instances"]:
            found.setdefault(instance, (meta_path.parent, meta))

    return found


def wanted_target(suite: str, ledger: Json, certificate: str) -> str:
    """Return the suffix that names the target of a proof DAG among its benchmark's targets.

    A bench of a single-target suite (Large Lemma Miners, multiplier modules) has one
    target (``*``). A riscv-formal target is the stock
    ``_assert_<n>`` that the ledger's target id or statement names, or else the one target of
    the certificate that has parent lemmas.

    Raises:
        ValueError: no single target can be found.
    """
    if suite in SINGLE_TARGET_SUITES:
        return ALL_TARGETS
    target = ledger["target"]
    statement = next(o["statement"] for o in ledger["obligations"] if o["id"] == target)
    for pattern, text in ((ASSERT_IN_ID, target), (ASSERT_IN_TEXT, statement)):
        match = pattern.search(text)
        if match:
            return f"._assert_{match.group(1)}"
    with_parents = [
        name for name, parents in CERT_TARGET.findall(certificate) if parents.strip()
    ]
    if len(with_parents) != 1:
        raise ValueError(
            f"target {target!r}: {len(with_parents)} certificate targets have lemmas"
        )

    return "." + with_parents[0].rsplit(".", 1)[-1]


def manifest_targets(
    manifest_path: Path, metas: Mapping[str, tuple[Path, Json]]
) -> list[Target]:
    """Return the targets of every instance of one manifest.

    Raises:
        KeyError: an instance has no audit certificate.
        ValueError: see ``wanted_target``.
    """
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    run_dir = resolve_run_dir(manifest["run_dir"], manifest_path)
    targets = []
    for spec in manifest["instances"]:
        cert_dir, meta = metas[spec["id"]]
        ledger = json.loads((run_dir / spec["ledger"]).read_text(encoding="utf-8"))
        certificate = (cert_dir / "certificate.tcl").read_text(encoding="utf-8")
        benchmark = Benchmark(meta["suite"], meta["setup"], tuple(meta["settings"]))
        wanted = wanted_target(meta["suite"], ledger, certificate)
        targets.append(Target(spec["id"], run_dir / DATA_DIR_NAME, benchmark, wanted))

    return targets


def merge_ranges(ranges: Iterable[Range]) -> list[Range]:
    """Return ``ranges`` sorted, with overlapping or adjacent ranges joined.

    >>> merge_ranges([(5, 6), (1, 2), (3, 3), (9, 9)])
    [(1, 3), (5, 6), (9, 9)]
    """
    merged: list[Range] = []
    for first, last in sorted(ranges):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))

    return merged


def parse_cone(
    text: str,
) -> tuple[dict[str, list[tuple[str, Range]]], dict[str, list[tuple[str, Range]]]]:
    """Parse ``cone.txt``: wanted -> [(file, property lines)] and tag -> [(file, cone lines)].

    Raises:
        ValueError: the file does not end in DONE.
    """
    if not text.rstrip().endswith("DONE"):
        raise ValueError("cone.txt is incomplete")
    props: dict[str, list[tuple[str, Range]]] = {}
    lines: dict[str, list[tuple[str, Range]]] = {}
    for row in text.splitlines():
        fields = row.split()
        if fields[:1] == ["PROP"]:
            props.setdefault(fields[1], []).append(
                (fields[3], (int(fields[4]), int(fields[5])))
            )
        elif fields[:1] == ["LINE"]:
            lines.setdefault(fields[1], []).append(
                (fields[2], (int(fields[3]), int(fields[4])))
            )

    return props, lines


def tree_path(jasper_file: str, job_dir: str, work: str) -> str:
    """Return a file as Jasper names it as a path in the shipped tree.

    >>> tree_path("../../rvf/src/a.sv", "run/3", "/tmp/w")
    'rvf/src/a.sv'
    """
    if jasper_file.startswith(work + "/"):
        return jasper_file[len(work) + 1 :]

    return posixpath.normpath(posixpath.join(job_dir, jasper_file))


def lrgmin_line_map(bench: str) -> tuple[int, int]:
    """Return (E, S) for the bench that setup_lrgmin.tcl copies with a target line after
    ``endproperty``: E is the line of ``endproperty`` and S the line of ``property`` before it.

    In the copy, line E + 1 is the target and later lines are one below the bench's.
    """
    lines = bench.splitlines()
    end = next(i for i, line in enumerate(lines, 1) if END_PROPERTY.search(line))
    start = max(
        (i for i in range(1, end + 1) if PROPERTY_START.search(lines[i - 1])),
        default=end,
    )

    return end, start


def to_bench_line(line: int, end: int) -> int:
    """Return the bench line of line ``line`` of the copy with the target line after line ``end``."""
    return line if line <= end else max(end, line - 1)


@dataclass(frozen=True)
class Located:
    """Cone and property lines of one file in the tree."""

    cone: list[Range]
    prop: list[Range]


def instance_design(
    target: Target,
    props: Mapping[str, list[tuple[str, Range]]],
    lines: Mapping[str, list[tuple[str, Range]]],
    to_tree: Mapping[str, str],
    bench: str | None,
) -> dict[str, Located]:
    """Return tree path -> lines of the cone of ``target`` (with the assumes') and of its property.

    ``to_tree`` maps Jasper's file names to tree paths. ``bench`` is the text of a Large Lemma
    Miners bench, whose copy Jasper analyzed instead of it; the whole ``property`` block is then
    the property.

    Raises:
        ValueError: the target is not in the cone file.
    """
    if target.wanted not in props:
        raise ValueError(f"{target.instance}: no target ends in {target.wanted}")
    end, start = lrgmin_line_map(bench) if bench is not None else (0, 0)

    def place(entries: Iterable[tuple[str, Range]]) -> dict[str, list[Range]]:
        placed: dict[str, list[Range]] = {}
        for file, (first, last) in entries:
            if bench is not None:
                first, last = to_bench_line(first, end), to_bench_line(last, end)
            placed.setdefault(to_tree[file], []).append((first, last))
        return placed

    cone = place([*lines.get(target.wanted, []), *lines.get(ASSUMES_TAG, [])])
    prop = place(props[target.wanted])
    if bench is not None:
        prop = {path: [(start, end)] for path in prop}

    return {
        path: Located(
            merge_ranges(cone.get(path, [])), merge_ranges(prop.get(path, []))
        )
        for path in sorted(set(cone) | set(prop))
    }


def ssh(host: str, command: str, stdin: bytes | None = None) -> str:
    """Run ``command`` on ``host`` (its login shell is csh) and return its output.

    Raises ``subprocess.CalledProcessError`` when the command fails.
    """
    result = subprocess.run(
        [*SSH, host, command],
        input=stdin,
        capture_output=True,
        check=True,
        timeout=TIMEOUT_S,
    )

    return result.stdout.decode()


def git_show(tree: str, path: str) -> str:
    """Return the text of ``path`` in the git tree ``tree``."""
    return subprocess.run(
        ["git", "-C", str(REPO), "show", f"{tree}:{path}"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout


def run_suite(
    suite: str, benchmarks: Mapping[Benchmark, list[str]], host: str
) -> tuple[str, dict[Benchmark, str]]:
    """Run ``cone.tcl`` for every benchmark of one suite on ``host``.

    Returns the remote work directory (kept) and each benchmark's ``cone.txt``.

    Raises:
        RuntimeError: a Jasper run failed or wrote no complete cone file.
    """
    work = ssh(host, "mktemp -d /tmp/design-cone.XXXXXXXX").strip()
    archive = subprocess.run(
        ["git", "-C", str(REPO), "archive", TREE_REF.format(suite=suite)],
        capture_output=True,
        check=True,
    ).stdout
    ssh(host, f"tar -x -C {work}", archive)
    ssh(host, f"cat > {work}/cone.tcl", CONE_SCRIPT.read_bytes())
    order = list(benchmarks)
    jobs = "".join(
        f"{n}\t{b.setup}\t{' '.join(sorted(set(benchmarks[b])))}\t{' '.join(b.settings)}\n"
        for n, b in enumerate(order, 1)
    )
    ssh(host, f"cat > {work}/jobs", jobs.encode())
    ssh(host, f"cat > {work}/runner.sh", REMOTE_RUNNER.encode())
    report = ssh(host, f"sh {work}/runner.sh {work} {JOBS}")
    print(f"{suite}: {host}:{work}\n{report}", end="")
    cones = {}
    for n, benchmark in enumerate(order, 1):
        text = ssh(host, f"cat {work}/run/{n}/cone.txt || true")
        if not text.rstrip().endswith("DONE"):
            raise RuntimeError(
                f"{suite} job {n} ({benchmark.setup}): no cone; see {host}:{work}/run/{n}/jg.log"
            )
        cones[benchmark] = text
    return work, cones


def write_design(
    target: Target, files: Mapping[str, Located], tree: str, text_of: Mapping[str, str]
) -> None:
    """Write the design document of one instance and copy the files it names."""
    design = target.data_dir / DESIGN_DIR
    for path in files:
        copy = design / FILES_DIR / path
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_text(text_of[path], encoding="utf-8")
    document = {
        "instance": target.instance,
        "tree": tree,
        "files": [
            {
                "path": path,
                "cone": [list(r) for r in located.cone],
                "property": [list(r) for r in located.prop],
            }
            for path, located in files.items()
        ],
    }
    (design / f"{target.instance}.json").write_text(
        json.dumps(document, indent=1) + "\n", encoding="utf-8"
    )


def suite_designs(suite: str, targets: Sequence[Target], host: str) -> None:
    """Find and write the cones of every target of one suite."""
    benchmarks: dict[Benchmark, list[str]] = {}
    for target in targets:
        benchmarks.setdefault(target.benchmark, []).append(target.wanted)
    work, cones = run_suite(suite, benchmarks, host)
    tree = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", TREE_REF.format(suite=suite)],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    order = list(benchmarks)
    for target in targets:
        job_dir = f"run/{order.index(target.benchmark) + 1}"
        props, lines = parse_cone(cones[target.benchmark])
        named = {
            file
            for entries in (*props.values(), *lines.values())
            for file, _ in entries
        }
        settings = dict(setting.split("=", 1) for setting in target.benchmark.settings)
        bench_path = settings.get("CHECK_BENCH")
        to_tree = {
            file: bench_path
            if bench_path and file == LRGMIN_COPY
            else tree_path(file, job_dir, work)
            for file in named
        }
        bench = git_show(tree, bench_path) if bench_path else None
        files = instance_design(target, props, lines, to_tree, bench)
        write_design(
            target, files, tree, {path: git_show(tree, path) for path in files}
        )
        print(
            f"{target.instance}: {len(files)} files, {sum(b - a + 1 for f in files.values() for a, b in f.cone)} cone lines"
        )


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(
        description="Write the cone of influence of every explorer target."
    )
    parser.add_argument(
        "--manifest", type=Path, nargs="+", default=None, help="default: every manifest"
    )
    parser.add_argument(
        "--certs", type=Path, default=CERTS, help="proof-audit certificate directories"
    )
    parser.add_argument("--host", default=HOST)

    return parser.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    """Run every suite in turn. Returns the exit status."""
    args = parse_arguments(argv)
    metas = audit_metas(args.certs)
    targets = [
        target
        for path in args.manifest or default_manifests()
        for target in manifest_targets(path, metas)
    ]
    by_suite: dict[str, list[Target]] = {}
    for target in targets:
        by_suite.setdefault(target.benchmark.suite, []).append(target)
    for suite, members in by_suite.items():
        suite_designs(suite, members, args.host)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
