"""Run a Jasper sweep over the dag_explorer instances.

Two modes: `kind` (kind.tcl) measures the k-induction depth of every node under every subset
of its dependencies; `minsup` (kind.tcl + minsup.tcl) finds the minimal supports of every
node among all lemmas, with k = 1 checks only.

For every replay run that the instances' ledgers cite, the task's jasper-utils/, bench/,
formal/ and the directories the replay synced are copied into a scratch work directory,
kind.tcl is appended to the copy's jglib.tcl, and the recorded `jgu run` command is rerun on
the sweep host with a new remote root and run name. The fetched results file is split per instance and written to
<run_dir>/dag-explorer-data/<mode>/<instance>.json.

Run it with python3.12 (jgu needs it):

    /opt/homebrew/bin/python3.12 kind_sweep.py --instances ex15,ex3
    /opt/homebrew/bin/python3.12 kind_sweep.py --instances ex15 --node target \
        --assumed l_xn --k-list "3 4"
    /opt/homebrew/bin/python3.12 kind_sweep.py --mode minsup --instances ex15
    /opt/homebrew/bin/python3.12 kind_sweep.py --mode minsup --manifest instances-nerv.json \
        --recorded-roots
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
INSTANCES = HERE / "instances.json"
OVERLAY = HERE / "kind.tcl"
MINSUP_OVERLAY = HERE / "minsup.tcl"
SCRATCH = Path(
    "/private/tmp/claude-501/-Users-ilaymenahem-Documents-university-nosync-"
    "Reasearch-SVA/91ab8734-2d89-44a7-9f2c-1cf6e7397685/scratchpad/kind-work"
)
HOST = "vlsi-77"
REMOTE_ROOT = "dag_explorer_sweep"
# jgu exits with 66 when the assume guard wrote no verdict; kind.tcl switches the guard off.
TASK_DIR_DEPTH = 2
OK_EXITS = frozenset({0, 66})
SESSION_JOBS = 2
SESSION_TIMEOUT_S = 6 * 3600
MAX_SESSIONS = 4
DEFAULT_KMAX = 10
DEFAULT_LIMIT_S = 60
COPIED_DIRS = ("bench", "formal", "jasper-utils")
HEAVY_LAST = ("buffer-128", "fifo_ref-64")
STATUSES = frozenset({"pass", "cex", "unknown"})
PUSHED_DIR = re.compile(r"JGU_ROOT\)/([A-Za-z0-9_.-]+)")


class Document(TypedDict):
    """The per-instance output file of the kind mode."""

    instance: str
    task: str
    kmax: int
    results: list[dict[str, object]]


class SupportDocument(TypedDict):
    """The per-instance output file of the minsup mode."""

    instance: str
    task: str
    limit_s: int
    results: list[dict[str, object]]


@dataclass(frozen=True)
class Mode:
    """What a sweep measures.

    Attributes:
        name: `kind` or `minsup`; also the output directory under dag-explorer-data and the
            prefix of the remote run name.
        overlays: Tcl files appended to jglib.tcl, in order.
        result_file: the file the overlays write in the remote run directory.
    """

    name: str
    overlays: tuple[Path, ...]
    result_file: str


KIND_MODE = Mode("kind", (OVERLAY,), "kind-results.json")
MINSUP_MODE = Mode("minsup", (OVERLAY, MINSUP_OVERLAY), "minsup-results.json")
MODES = {mode.name: mode for mode in (KIND_MODE, MINSUP_MODE)}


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
    root: str = ""
    run: str = ""

    @property
    def top_level(self) -> tuple[str, ...]:
        """First path components of the script and of every synced path."""
        return tuple(sorted({Path(path).parts[0] for path in (self.tcl, *self.sync)}))

    def env_for(self, root: str, run: str) -> tuple[tuple[str, str], ...]:
        """The recorded env with paths into the recorded remote run moved to (root, run)."""
        recorded = f"{self.root}/runs/{self.run}"
        moved = f"{root}/runs/{run}"

        return tuple((name, value.replace(recorded, moved)) for name, value in self.env)


@dataclass(frozen=True)
class Unit:
    """One Jasper session: a recorded replay run under one set of env overrides.

    ``task`` is the name of the task directory that holds the replay run.
    """

    task: str
    run_json: Path
    env: tuple[tuple[str, str], ...]
    instances: tuple[Instance, ...]

    @property
    def name(self) -> str:
        """Short label such as `fifo_ref-64` or `ex15`."""
        return "+".join(instance.id for instance in self.instances)

    @property
    def task_dir(self) -> Path:
        """The task directory: the replay run is <task dir>/proof-runs/<run>/run.json."""
        return self.run_json.parents[TASK_DIR_DEPTH]

    @property
    def replay(self) -> Replay:
        """The recorded `jgu run` command of this unit."""
        return parse_replay(json.loads(self.run_json.read_text())["command"])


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
    """Read a manifest; returns (run directory, instances without the structure-only ones)."""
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
        if not entry.get("structure_only")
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
        root=parsed.root or "",
        run=parsed.run or "",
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
        task = run_json.parents[TASK_DIR_DEPTH].name
        grouped.setdefault((task, run_json, instance.env), []).append(instance)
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


def split_supports(
    instance: Instance,
    ledger: Mapping[str, object],
    results: Sequence[Mapping[str, object]],
    limit_s: int,
    *,
    complete: bool,
) -> SupportDocument:
    """The per-instance minsup document, in ledger order.

    Raises:
        ValueError: with complete=True, when a ledger node has no result or several.
    """
    dependencies = ledger_dependencies(ledger)
    mine = [dict(result) for result in results if result["node"] in dependencies]
    counts = {node: 0 for node in dependencies}
    for result in mine:
        counts[str(result["node"])] += 1
    problems = [
        f"{node}: {count} results" for node, count in counts.items() if count != 1
    ]
    if complete and problems:
        raise ValueError(f"{instance.id}: " + "; ".join(problems[:10]))
    order = {node: index for index, node in enumerate(dependencies)}

    return {
        "instance": instance.id,
        "task": instance.task,
        "limit_s": limit_s,
        "results": sorted(mine, key=lambda result: order[str(result["node"])]),
    }


def count_support_gaps(entries: Sequence[Mapping[str, object]]) -> dict[str, int]:
    """Counts of results, nodes without any support, checks and timed-out checks."""
    checks: list[Mapping[str, object]] = []
    for entry in entries:
        entry_checks = entry["checks"]
        assert isinstance(entry_checks, list)
        checks.extend(entry_checks)

    return {
        "results": len(entries),
        "unsupported": sum(1 for entry in entries if not entry["supports"]),
        "checks": len(checks),
        "unknown": sum(1 for check in checks if check["status"] == "unknown"),
    }


def instance_document(
    mode: Mode,
    instance: Instance,
    ledger: Mapping[str, object],
    results: Sequence[Mapping[str, object]],
    settings: SweepSettings,
    *,
    complete: bool,
) -> Document | SupportDocument:
    """The per-instance document of a mode (see split_results and split_supports)."""
    if mode is MINSUP_MODE:
        return split_supports(
            instance, ledger, results, settings.limit_s, complete=complete
        )

    return split_results(instance, ledger, results, settings.kmax, complete=complete)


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


def remove_read_only(
    function: Callable[..., object], path: str, error: BaseException
) -> None:
    """`shutil.rmtree` error handler: make the entry and its directory writable, then retry."""
    for target in (Path(path).parent, Path(path)):
        target.chmod(target.stat().st_mode | stat.S_IWUSR | stat.S_IXUSR)
    function(path)


def prepare_work_dir(
    task_dir: Path,
    work: Path,
    overlays: Sequence[Path] = KIND_MODE.overlays,
    extra_dirs: Sequence[str] = (),
) -> None:
    """Copy bench/, formal/, jasper-utils/ and extra_dirs; append the overlays to the copy's jglib.tcl."""
    if work.exists():
        shutil.rmtree(work, onexc=remove_read_only)
    work.mkdir(parents=True)
    for name in sorted({*COPIED_DIRS, *extra_dirs}):
        if (task_dir / name).is_dir():
            shutil.copytree(
                task_dir / name,
                work / name,
                ignore=shutil.ignore_patterns("__pycache__", "jgu-runs"),
            )
    jglib = work / "jasper-utils" / "tcl" / "jglib.tcl"
    jglib.write_text(
        "\n".join([jglib.read_text(), *(overlay.read_text() for overlay in overlays)])
    )


def load_unit_results(
    out: Path, result_file: str = KIND_MODE.result_file
) -> list[dict[str, object]]:
    """The results of a fetched run directory (empty when nothing was written)."""
    for candidate in (out / "out" / result_file, out / result_file):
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
    mode: Mode = KIND_MODE,
    remote_root: str = REMOTE_ROOT,
) -> dict[str, object]:
    """Run one unit end to end (an empty remote_root reruns under the recorded root); returns a summary with wall time and per-instance counts."""
    work = scratch / unit.task
    replay = unit.replay
    run = f"{mode.name}-{unit.name.replace('+', '_')}-{stamp}"
    out = work / "jgu-runs" / run
    root = f"{remote_root}/{unit.task}" if remote_root else replay.root
    env = merge_env(
        replay.env_for(root, run), unit.env, kind_env(settings, unit_groups(unit))
    )
    command = sweep_command(
        python=sys.executable,
        work=work,
        replay=replay,
        host=host,
        root=root,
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
    results = load_unit_results(out, mode.result_file)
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
            document = instance_document(
                mode,
                instance,
                ledgers[instance.id],
                results,
                settings,
                complete=not restricted and code in OK_EXITS,
            )
            suffix = ".json"
        except ValueError as error:
            document = instance_document(
                mode, instance, ledgers[instance.id], results, settings, complete=False
            )
            suffix = ".partial.json"
            summary["error"] = str(error)
        target = out_dir / f"{instance.id}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(document, indent=1) + "\n")
        instances_summary = summary["instances"]
        assert isinstance(instances_summary, dict)
        gaps = count_support_gaps if mode is MINSUP_MODE else count_gaps
        instances_summary[instance.id] = {
            "file": str(target),
            **gaps(document["results"]),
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


def push_inputs(
    unit: Unit, scratch: Path, host: str, python: str, remote_root: str = REMOTE_ROOT
) -> None:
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
                f"{remote_root}/{unit.task}",
                *names,
            ],
            cwd=work,
            check=True,
        )


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--mode", choices=sorted(MODES), default=KIND_MODE.name)
    parser.add_argument(
        "--manifest", type=Path, default=INSTANCES, help="the run's manifest"
    )
    parser.add_argument(
        "--recorded-roots",
        action="store_true",
        help="rerun each replay under its recorded remote root (its pushed inputs are "
        "reused and only a new run directory is added) instead of a new root",
    )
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
        "--out-dir", type=Path, help="default <run>/dag-explorer-data/<mode>"
    )
    args = parser.parse_args(argv)
    if args.mode == MINSUP_MODE.name and (args.k_list or args.assumed is not None):
        parser.error("--k-list and --assumed do not apply to --mode minsup")

    return args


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
    run_dir, instances = load_instances(args.manifest)
    remote_root = "" if args.recorded_roots else f"{REMOTE_ROOT}/{args.manifest.stem}"
    if args.instances:
        wanted = set(args.instances.split(","))
        unknown = wanted - {i.id for i in instances}
        if unknown:
            raise SystemExit(f"unknown instances: {sorted(unknown)}")
        instances = [i for i in instances if i.id in wanted]
    settings = SweepSettings(args.kmax, args.limit_s, restriction_from(args))
    mode = MODES[args.mode]
    default_dir = f"{mode.name}-check" if settings.restriction.active else mode.name
    out_dir = args.out_dir or run_dir / "dag-explorer-data" / default_dir
    units, ledgers = build_units(run_dir, instances)
    stamp = time.strftime("%m%d%H%M%S")
    args.scratch.mkdir(parents=True, exist_ok=True)
    for task_dir in sorted({unit.task_dir for unit in units}):
        synced = {
            name
            for unit in units
            if unit.task_dir == task_dir
            for name in unit.replay.top_level
        }
        prepare_work_dir(
            task_dir, args.scratch / task_dir.name, mode.overlays, sorted(synced)
        )
    for unit in units if remote_root else ():
        push_inputs(unit, args.scratch, args.host, sys.executable, remote_root)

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
            mode=mode,
            remote_root=remote_root,
        )
        print(json.dumps(summary), flush=True)
        return summary

    with ThreadPoolExecutor(max_workers=args.sessions) as pool:
        summaries = list(pool.map(execute, units))

    return (
        0 if all(s["exit"] in OK_EXITS and "error" not in s for s in summaries) else 1
    )


if __name__ == "__main__":
    sys.exit(main())
