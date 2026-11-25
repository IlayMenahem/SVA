"""Run the k-induction sweep (kind.tcl) over the dag_explorer instances.

For every replay run that the instances' ledgers cite, the task's bench/, formal/ and
jasper-utils/ are copied into a scratch work directory, kind.tcl is appended to the copy's
jglib.tcl, and the recorded `jgu run` command is rerun on the sweep host with a new remote
root and run name. The fetched kind-results.json is split per instance and written to
<run_dir>/dag-explorer-data/kind/<instance>.json.

Run it with python3.12 (jgu needs it):

    /opt/homebrew/bin/python3.12 kind_sweep.py --instances ex15,ex3
    /opt/homebrew/bin/python3.12 kind_sweep.py --instances ex15 --node target \
        --assumed l_xn --k-list "3 4"
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
INSTANCES = HERE / "instances.json"
OVERLAY = HERE / "kind.tcl"
SCRATCH = Path(
    "/private/tmp/claude-501/-Users-ilaymenahem-Documents-university-nosync-"
    "Reasearch-SVA/91ab8734-2d89-44a7-9f2c-1cf6e7397685/scratchpad/kind-work"
)
HOST = "vlsi-77"
REMOTE_ROOT = "llm_hard_1025_kind"
SESSION_JOBS = 2
SESSION_TIMEOUT_S = 6 * 3600
MAX_SESSIONS = 4
DEFAULT_KMAX = 10
DEFAULT_LIMIT_S = 60
COPIED_DIRS = ("bench", "formal", "jasper-utils")
HEAVY_LAST = ("buffer-128", "fifo_ref-64")
RESULT_FILE = "kind-results.json"
STATUSES = frozenset({"pass", "cex", "unknown"})
PUSHED_DIR = re.compile(r"JGU_ROOT\)/([A-Za-z0-9_.-]+)")


class Document(TypedDict):
    """The per-instance output file."""

    instance: str
    task: str
    kmax: int
    results: list[dict[str, object]]


@dataclass(frozen=True)
class Instance:
    """One website instance: a ledger plus the overrides of its replay run."""

    id: str
    task: str
    ledger: str
    env: tuple[tuple[str, str], ...] = ()
    groups: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Replay:
    """A recorded `jgu run` command, reduced to the parts the sweep rewrites."""

    tcl: str
    sync: tuple[str, ...]
    jg: str
    env: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Unit:
    """One Jasper session: a recorded replay run under one set of env overrides."""

    task: str
    run_json: Path
    env: tuple[tuple[str, str], ...]
    instances: tuple[Instance, ...]

    @property
    def name(self) -> str:
        """Short label such as `fifo_ref-64` or `ex15`."""
        return "+".join(instance.id for instance in self.instances)


@dataclass(frozen=True)
class Restriction:
    """Optional narrowing of a sweep to a few nodes, one subset or an explicit k list."""

    nodes: tuple[str, ...] = ()
    assumed: tuple[str, ...] | None = None
    k_list: tuple[int, ...] = ()

    @property
    def active(self) -> bool:
        return bool(self.nodes or self.assumed is not None or self.k_list)


@dataclass(frozen=True)
class SweepSettings:
    """Values forwarded to kind.tcl through KIND_* environment variables."""

    kmax: int = DEFAULT_KMAX
    limit_s: int = DEFAULT_LIMIT_S
    restriction: Restriction = field(default_factory=Restriction)


def load_instances(path: Path) -> tuple[Path, list[Instance]]:
    """Read instances.json; returns (run directory, instances)."""
    data = json.loads(path.read_text())
    instances = [
        Instance(
            id=entry["id"],
            task=entry["task"],
            ledger=entry["ledger"],
            env=tuple(sorted(entry.get("env", {}).items())),
            groups=tuple(sorted(entry.get("groups", {}).items())),
        )
        for entry in data["instances"]
    ]
    return REPO / data["run_dir"], instances


def ledger_dependencies(ledger: Mapping[str, object]) -> dict[str, list[str]]:
    """Assert obligation id -> dependency ids, in ledger order (covers are left out)."""
    obligations = ledger["obligations"]
    replay = ledger["replay"]
    assert isinstance(obligations, list) and isinstance(replay, dict)
    covers = set(replay.get("covers", []))

    return {
        entry["id"]: list(entry.get("dependencies", []))
        for entry in obligations
        if entry["id"] not in covers
    }


def toggles_of(dependencies: Sequence[str], groups: Mapping[str, str]) -> list[str]:
    """Sorted toggle names: a dependency matching a group regex joins that group."""
    toggles = {
        next(
            (group for group, pattern in groups.items() if re.search(pattern, dep)),
            dep,
        )
        for dep in dependencies
    }
    return sorted(toggles)


def all_subsets(toggles: Sequence[str]) -> list[tuple[str, ...]]:
    """Every subset of the sorted toggles, smallest first."""
    ordered = sorted(toggles)
    return [
        subset
        for size in range(len(ordered) + 1)
        for subset in itertools.combinations(ordered, size)
    ]


def parse_replay(command: Sequence[str]) -> Replay:
    """Extract the tcl script, sync paths, jg binary and env of a recorded `jgu run`."""
    parser = argparse.ArgumentParser(add_help=False)
    for flag in ("--host", "--root", "--run", "--out", "--timeout", "--jobs"):
        parser.add_argument(flag)
    parser.add_argument("--tcl", required=True)
    parser.add_argument("--jg", default="jg")
    parser.add_argument("--sync", action="append", default=[])
    parser.add_argument("--env", action="append", default=[])
    parser.add_argument("--no-sample-cpu", action="store_true")
    parsed = parser.parse_args(list(command[list(command).index("run") + 1 :]))
    env = tuple(tuple(pair.split("=", 1)) for pair in parsed.env)

    return Replay(
        tcl=parsed.tcl,
        sync=tuple(parsed.sync),
        jg=parsed.jg,
        env=env,  # type: ignore[arg-type]
    )


def merge_env(
    *layers: Sequence[tuple[str, str]],
) -> tuple[tuple[str, str], ...]:
    """Later layers override earlier ones; first-seen order is kept."""
    merged: dict[str, str] = {}
    for layer in layers:
        merged.update(layer)

    return tuple(merged.items())


def kind_env(
    settings: SweepSettings, groups: Mapping[str, str]
) -> tuple[tuple[str, str], ...]:
    """The KIND_* variables for kind.tcl; unset ones are left out."""
    restriction = settings.restriction
    values = {
        "KIND_KMAX": str(settings.kmax),
        "KIND_LIMIT_S": str(settings.limit_s),
        "KIND_GROUPS": " ".join(f"{gid}={regex}" for gid, regex in groups.items()),
        "KIND_K_LIST": " ".join(str(k) for k in restriction.k_list),
        "KIND_NODES": " ".join(restriction.nodes),
        "KIND_ASSUMED": (
            ""
            if restriction.assumed is None
            else " ".join(restriction.assumed) or "none"
        ),
    }

    return tuple((name, value) for name, value in values.items() if value)


def sweep_command(
    *,
    python: str,
    work: Path,
    replay: Replay,
    host: str,
    root: str,
    run: str,
    env: Sequence[tuple[str, str]],
    timeout_s: int,
    jobs: int,
    out: Path,
) -> list[str]:
    """The rewritten `jgu run` argv (to be run with cwd = work)."""
    return [
        python,
        str(work / "jasper-utils" / "bin" / "jgu"),
        "run",
        "--host",
        host,
        "--root",
        root,
        "--run",
        run,
        "--tcl",
        replay.tcl,
        *[flag for path in replay.sync for flag in ("--sync", path)],
        "--timeout",
        str(timeout_s),
        "--jobs",
        str(jobs),
        "--jg",
        replay.jg,
        *[flag for name, value in env for flag in ("--env", f"{name}={value}")],
        "--out",
        str(out),
    ]


def build_units(
    run_dir: Path, instances: Sequence[Instance]
) -> tuple[list[Unit], dict[str, dict[str, object]]]:
    """Group instances that share a replay run and env; returns (units, ledgers by id)."""
    ledgers: dict[str, dict[str, object]] = {}
    grouped: dict[tuple[str, Path, tuple[tuple[str, str], ...]], list[Instance]] = {}
    for instance in instances:
        ledger_path = run_dir / instance.ledger
        ledger = json.loads(ledger_path.read_text())
        ledgers[instance.id] = ledger
        run_json = (ledger_path.parent / ledger["replay"]["run"]).resolve()
        grouped.setdefault((instance.task, run_json, instance.env), []).append(instance)
    units = [
        Unit(task, run_json, env, tuple(members))
        for (task, run_json, env), members in grouped.items()
    ]
    units.sort(key=lambda unit: any(i.id in HEAVY_LAST for i in unit.instances))

    return units, ledgers


def unit_groups(unit: Unit) -> dict[str, str]:
    """The merged toggle groups of a unit's instances; conflicting definitions are errors."""
    groups: dict[str, str] = {}
    for instance in unit.instances:
        for gid, regex in instance.groups:
            if groups.setdefault(gid, regex) != regex:
                raise ValueError(f"{unit.name}: group {gid} defined twice")

    return groups


def split_results(
    instance: Instance,
    ledger: Mapping[str, object],
    results: Sequence[Mapping[str, object]],
    kmax: int,
    *,
    complete: bool,
) -> Document:
    """The per-instance document; with complete=True every node and subset must be present."""
    dependencies = ledger_dependencies(ledger)
    groups = dict(instance.groups)
    mine = [r for r in results if r["node"] in dependencies]
    problems = []
    if complete:
        problems = completeness_problems(dependencies, groups, mine)
    if problems:
        raise ValueError(f"{instance.id}: " + "; ".join(problems[:10]))
    order = {node: index for index, node in enumerate(dependencies)}
    ordered = sorted(mine, key=lambda r: order[str(r["node"])])

    return {
        "instance": instance.id,
        "task": instance.task,
        "kmax": kmax,
        "results": [normalized(result) for result in ordered],
    }


def normalized(result: Mapping[str, object]) -> dict[str, object]:
    """One result with sorted toggle lists, in the documented key order."""
    assert isinstance(result["toggles"], list)
    assert isinstance(result["assumed"], list)

    return {
        "node": result["node"],
        "toggles": sorted(result["toggles"]),
        "assumed": sorted(result["assumed"]),
        "k": result["k"],
        "source": result["source"],
        "checks": result["checks"],
    }


def completeness_problems(
    dependencies: Mapping[str, list[str]],
    groups: Mapping[str, str],
    results: Sequence[Mapping[str, object]],
) -> list[str]:
    """Missing, duplicated or unexpected (node, subset) results against the ledger."""
    seen: dict[str, list[tuple[str, ...]]] = {}
    toggles_seen: dict[str, set[tuple[str, ...]]] = {}
    for result in results:
        node = str(result["node"])
        assumed = result["assumed"]
        toggles = result["toggles"]
        assert isinstance(assumed, list) and isinstance(toggles, list)
        seen.setdefault(node, []).append(tuple(sorted(assumed)))
        toggles_seen.setdefault(node, set()).add(tuple(sorted(toggles)))
    problems = []
    for node, deps in dependencies.items():
        expected_toggles = tuple(toggles_of(deps, groups))
        expected = all_subsets(expected_toggles)
        got = seen.get(node, [])
        if toggles_seen.get(node, {expected_toggles}) != {expected_toggles}:
            problems.append(f"{node}: toggles differ from ledger {expected_toggles}")
        if sorted(got) != sorted(expected):
            problems.append(f"{node}: {len(got)} results, expected {len(expected)}")
    return problems


def monotonicity_violations(results: Sequence[Mapping[str, object]]) -> list[str]:
    """(node, subset) pairs whose k exceeds the k of a strict subset (None counts as infinity)."""
    by_node: dict[str, dict[frozenset[str], float]] = {}
    for result in results:
        k = result["k"]
        assumed = result["assumed"]
        assert isinstance(assumed, list)
        by_node.setdefault(str(result["node"]), {})[frozenset(assumed)] = (
            float("inf") if k is None else float(k)  # type: ignore[arg-type]
        )
    violations = []
    for node, subsets in by_node.items():
        for small, k_small in subsets.items():
            for big, k_big in subsets.items():
                if small < big and k_big > k_small:
                    violations.append(
                        f"{node}: {sorted(small)} k={k_small} < {sorted(big)} k={k_big}"
                    )
    return violations


def pushed_dirs(formal: Path) -> list[str]:
    """Top-level directories that formal/*.tcl read from $JGU_ROOT (to be `jgu push`ed)."""
    found = {
        match
        for script in formal.glob("*.tcl")
        for match in PUSHED_DIR.findall(script.read_text())
    }
    return sorted(found)


def prepare_work_dir(task_dir: Path, work: Path) -> None:
    """Copy bench/, formal/ and jasper-utils/ and append the overlay to the copy's jglib.tcl."""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for name in COPIED_DIRS:
        if (task_dir / name).is_dir():
            shutil.copytree(
                task_dir / name,
                work / name,
                ignore=shutil.ignore_patterns("__pycache__", "jgu-runs"),
            )
    jglib = work / "jasper-utils" / "tcl" / "jglib.tcl"
    jglib.write_text(jglib.read_text() + "\n" + OVERLAY.read_text())


def load_unit_results(out: Path) -> list[dict[str, object]]:
    """The results of a fetched run directory (empty when nothing was written)."""
    for candidate in (out / "out" / RESULT_FILE, out / RESULT_FILE):
        if candidate.exists():
            return list(json.loads(candidate.read_text())["results"])
    return []


def run_unit(
    unit: Unit,
    ledgers: Mapping[str, Mapping[str, object]],
    settings: SweepSettings,
    *,
    scratch: Path,
    host: str,
    out_dir: Path,
    stamp: str,
    timeout_s: int,
) -> dict[str, object]:
    """Run one unit end to end; returns a summary with wall time and per-instance counts."""
    work = scratch / unit.task
    replay = parse_replay(json.loads(unit.run_json.read_text())["command"])
    run = f"kind-{unit.name.replace('+', '_')}-{stamp}"
    out = work / "jgu-runs" / run
    env = merge_env(replay.env, unit.env, kind_env(settings, unit_groups(unit)))
    command = sweep_command(
        python=sys.executable,
        work=work,
        replay=replay,
        host=host,
        root=f"{REMOTE_ROOT}/{unit.task}",
        run=run,
        env=env,
        timeout_s=timeout_s,
        jobs=SESSION_JOBS,
        out=out,
    )
    started = time.monotonic()
    log = scratch / f"{run}.log"
    with log.open("w") as stream:
        code = subprocess.run(
            command, cwd=work, stdout=stream, stderr=subprocess.STDOUT, check=False
        ).returncode
    results = load_unit_results(out)
    summary: dict[str, object] = {
        "unit": unit.name,
        "run": run,
        "exit": code,
        "wall_s": round(time.monotonic() - started, 1),
        "log": str(log),
        "instances": {},
    }
    restricted = settings.restriction.active
    for instance in unit.instances:
        try:
            document = split_results(
                instance,
                ledgers[instance.id],
                results,
                settings.kmax,
                complete=not restricted and code == 0,
            )
            suffix = ".json"
        except ValueError as error:
            document = split_results(
                instance, ledgers[instance.id], results, settings.kmax, complete=False
            )
            suffix = ".partial.json"
            summary["error"] = str(error)
        target = out_dir / f"{instance.id}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(document, indent=1) + "\n")
        instances_summary = summary["instances"]
        assert isinstance(instances_summary, dict)
        instances_summary[instance.id] = {
            "file": str(target),
            **count_gaps(document["results"]),
        }
    return summary


def count_gaps(entries: Sequence[Mapping[str, object]]) -> dict[str, int]:
    """Counts of results with k=null, with an unknown check, and monotonicity violations."""
    unknown = 0
    for entry in entries:
        checks = entry["checks"]
        assert isinstance(checks, list)
        unknown += any(check["status"] == "unknown" for check in checks)

    return {
        "results": len(entries),
        "k_null": sum(1 for entry in entries if entry["k"] is None),
        "unknown": unknown,
        "monotonicity_violations": len(monotonicity_violations(entries)),
    }


def push_inputs(unit: Unit, scratch: Path, host: str, python: str) -> None:
    """`jgu push` the inputs that the task's scripts read from $JGU_ROOT."""
    work = scratch / unit.task
    names = pushed_dirs(work / "formal")
    if names:
        subprocess.run(
            [
                python,
                str(work / "jasper-utils" / "bin" / "jgu"),
                "push",
                "--host",
                host,
                "--root",
                f"{REMOTE_ROOT}/{unit.task}",
                *names,
            ],
            cwd=work,
            check=True,
        )


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument(
        "--instances", help="comma separated instance ids (default all)"
    )
    parser.add_argument("--kmax", type=int, default=DEFAULT_KMAX)
    parser.add_argument("--limit-s", type=int, default=DEFAULT_LIMIT_S)
    parser.add_argument(
        "--k-list", default="", help='e.g. "7 8": check exactly these k'
    )
    parser.add_argument("--node", default="", help="comma separated ledger ids")
    parser.add_argument(
        "--assumed", default=None, help='comma separated toggles; "none" = empty subset'
    )
    parser.add_argument("--scratch", type=Path, default=SCRATCH)
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--sessions", type=int, default=MAX_SESSIONS)
    parser.add_argument("--timeout", type=int, default=SESSION_TIMEOUT_S)
    parser.add_argument(
        "--out-dir", type=Path, help="default <run>/dag-explorer-data/kind"
    )

    return parser.parse_args(argv)


def restriction_from(args: argparse.Namespace) -> Restriction:
    assumed = (
        None
        if args.assumed is None
        else tuple(
            name for name in args.assumed.replace(",", " ").split() if name != "none"
        )
    )

    return Restriction(
        nodes=tuple(args.node.replace(",", " ").split()),
        assumed=assumed,
        k_list=tuple(int(k) for k in args.k_list.replace(",", " ").split()),
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_arguments(argv)
    run_dir, instances = load_instances(INSTANCES)
    if args.instances:
        wanted = set(args.instances.split(","))
        unknown = wanted - {i.id for i in instances}
        if unknown:
            raise SystemExit(f"unknown instances: {sorted(unknown)}")
        instances = [i for i in instances if i.id in wanted]
    settings = SweepSettings(args.kmax, args.limit_s, restriction_from(args))
    default_dir = "kind-check" if settings.restriction.active else "kind"
    out_dir = args.out_dir or run_dir / "dag-explorer-data" / default_dir
    units, ledgers = build_units(run_dir, instances)
    stamp = time.strftime("%m%d%H%M%S")
    args.scratch.mkdir(parents=True, exist_ok=True)
    for task in {unit.task for unit in units}:
        prepare_work_dir(run_dir / "tasks" / task, args.scratch / task)
    for unit in units:
        push_inputs(unit, args.scratch, args.host, sys.executable)

    def execute(unit: Unit) -> dict[str, object]:
        summary = run_unit(
            unit,
            ledgers,
            settings,
            scratch=args.scratch,
            host=args.host,
            out_dir=out_dir,
            stamp=stamp,
            timeout_s=args.timeout,
        )
        print(json.dumps(summary), flush=True)
        return summary

    with ThreadPoolExecutor(max_workers=args.sessions) as pool:
        summaries = list(pool.map(execute, units))

    return 0 if all(s["exit"] == 0 and "error" not in s for s in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())
