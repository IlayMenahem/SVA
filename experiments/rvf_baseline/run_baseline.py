#!/usr/bin/env python3.12
"""Plain-Jasper baseline of the riscv-formal hard checks, one Jasper session per instance.

Each instance of each core's harness (``harness/riscv-formal/gen_harness.py``) is set up and all
its target properties are proven once in Jasper's automatic engine mode, with a prove time
limit (default 900 s; elaboration is not counted). Sessions run through jasper-utils (``jgu``)
on several ssh hosts, at most ``--slots`` per host, and wait while a host has less than
``--min-mem-gb`` of available memory.

Run directory layout (``--run-dir``):
    harness/<core>/        generated harness, uploaded to $JGU_ROOT/harness/<core>
    prove.tcl              copy of this directory's session script
    jgu-runs/<run>/        fetched session outputs (jg.log, time.txt, ...)
    <core>.jsonl           one record per finished session, appended as sessions finish
    <core>.json, <core>.csv  results per core, rewritten from <core>.jsonl at the end

The remote workspace ``--remote-root`` must hold ``src/riscv-formal``, ``src/ibex`` and
``src/picorv32`` (see harness/riscv-formal/README.md). A rerun skips instances already in
``<core>.jsonl`` (``--rerun-errors`` repeats sessions that produced no result).

Example:
    python3.12 experiments/rvf_baseline/run_baseline.py \\
        --run-dir results/2026-12-02-rvf-baseline --cores nerv,ibex,picorv32

Raises:
    SystemExit: a core without a generated harness, or a failed harness upload.
"""

import argparse
import csv
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
JGU = REPO / "harness" / "jasper-utils" / "bin" / "jgu"
PYTHON = "/opt/homebrew/bin/python3.12"

DEFAULT_TIME_LIMIT_S = 900
DEFAULT_SETUP_ALLOWANCE_S = 1800
DEFAULT_HOSTS = "vlsi,vlsi-72,vlsi-75,vlsi-77"
DEFAULT_SLOTS = 3
DEFAULT_MIN_MEM_GB = 8.0
DEFAULT_REMOTE_ROOT = "rvf_baseline_1202"
MEMORY_RETRY_S = 60
SSH_TIMEOUT_S = 20
JGU_GRACE_S = 600
RESERVED_DIR = ".reserved"
RUN_NAME_ATTEMPTS = 10
RUN_NAME_TAKEN = "run names are never reused"
SSH_LOST = "check `jgu status"
JGU_FAILED = 2
REATTACH_POLL_S = 60
FREE_AVAILABLE_COLUMN = 6
SESSION_TIMEOUT_EXIT = 124

PASSING = frozenset({"proven", "covered"})
FAILING = frozenset({"cex", "unreachable"})

PROPERTY_LINE = re.compile(
    r"^RVF_BASE prop=(\S+) kind=(\S+) status=(\S+) engine=(\S+) "
    r"time_s=(\S+) min_length=(\S+) max_length=(\S+)$",
    re.MULTILINE,
)
SETUP_LINE = re.compile(r"^RVF_BASE_SETUP_S (\S+)$", re.MULTILINE)
PROVE_LINE = re.compile(r"^RVF_BASE_PROVE_WALL (\S+)$", re.MULTILINE)
ERROR_LINE = re.compile(r"^(?:ERROR|\[ERROR).*$", re.MULTILINE)
SUMMARY_FIELD = re.compile(r"(\w+)=(\S+)")

CSV_COLUMNS: tuple[str, ...] = (
    "core",
    "group",
    "instance",
    "verdict",
    "property",
    "kind",
    "status",
    "engine",
    "property_time_s",
    "min_length",
    "max_length",
    "setup_s",
    "prove_wall_s",
    "session_wall_s",
    "cpu_s",
    "host",
    "run",
    "jg_exit",
    "error",
)


@dataclass(frozen=True)
class PropertyResult:
    """Jasper's result for one target property."""

    name: str
    kind: str
    status: str
    engine: str
    time_s: float | None
    min_length: str
    max_length: str


@dataclass(frozen=True)
class Job:
    """One instance to run."""

    core: str
    instance: str
    group: int


@dataclass(frozen=True)
class SessionResult:
    """Outcome of one Jasper session.

    verdict: proven (every target proven or covered), falsified (a cex or unreachable
    cover), undetermined (otherwise), timeout (session killed before any result) or error
    (no result, e.g. an elaboration error; see ``error``).
    """

    core: str
    group: int
    instance: str
    verdict: str
    setup_s: float | None
    prove_wall_s: float | None
    session_wall_s: float | None
    cpu_s: float | None
    jg_exit: int | None
    host: str
    run: str
    error: str
    properties: tuple[PropertyResult, ...]


@dataclass(frozen=True)
class Settings:
    """Command-line settings shared by all sessions."""

    run_dir: Path
    remote_root: str
    time_limit_s: int
    session_timeout_s: int
    min_mem_gb: float


def optional_float(text: str | None) -> float | None:
    """A float, or None for a missing value or jgu's "-"."""
    if text is None or text == "-":
        return None
    return float(text)


def parse_properties(log: str) -> tuple[PropertyResult, ...]:
    """The RVF_BASE property lines of a jg.log."""
    return tuple(
        PropertyResult(
            name, kind, status, engine, optional_float(time_s), min_len, max_len
        )
        for name, kind, status, engine, time_s, min_len, max_len in PROPERTY_LINE.findall(
            log
        )
    )


def last_float(pattern: re.Pattern[str], text: str) -> float | None:
    """The last match of a one-group pattern as a float, or None."""
    matches = pattern.findall(text)
    return optional_float(matches[-1]) if matches else None


def parse_summary(stdout: str) -> dict[str, str]:
    """Fields of the last JGU_SUMMARY line printed by ``jgu run`` (empty if none)."""
    lines = [line for line in stdout.splitlines() if line.startswith("JGU_SUMMARY")]
    return dict(SUMMARY_FIELD.findall(lines[-1])) if lines else {}


def verdict_of(properties: tuple[PropertyResult, ...], jg_exit: int | None) -> str:
    """Instance verdict from its property statuses and the jg exit code."""
    if not properties:
        return "timeout" if jg_exit == SESSION_TIMEOUT_EXIT else "error"
    statuses = {p.status for p in properties}
    if statuses & FAILING:
        return "falsified"
    if statuses <= PASSING:
        return "proven"
    return "undetermined"


def first_error(log: str) -> str:
    """The first Jasper error line of a log, or ""."""
    match = ERROR_LINE.search(log)
    return match.group(0)[:300] if match else ""


def session_result(
    job: Job, host: str, run: str, log: str, stdout: str, stderr: str
) -> SessionResult:
    """Combine a session's jg.log and ``jgu run`` output into its result."""
    summary = parse_summary(stdout)
    jg_exit = int(summary["exit"]) if summary.get("exit", "-") != "-" else None
    properties = parse_properties(log)
    verdict = verdict_of(properties, jg_exit)
    error = "" if properties else (first_error(log) or (stdout + stderr).strip()[-300:])

    return SessionResult(
        core=job.core,
        group=job.group,
        instance=job.instance,
        verdict=verdict,
        setup_s=last_float(SETUP_LINE, log),
        prove_wall_s=last_float(PROVE_LINE, log),
        session_wall_s=optional_float(summary.get("wall_s")),
        cpu_s=optional_float(summary.get("effective_cpu_s")),
        jg_exit=jg_exit,
        host=host,
        run=run,
        error=error,
        properties=properties,
    )


def result_from_dict(data: dict[str, object]) -> SessionResult:
    """Inverse of ``dataclasses.asdict`` for a SessionResult read from JSON."""
    raw_properties = data["properties"]
    assert isinstance(raw_properties, list)
    fields = {k: v for k, v in data.items() if k != "properties"}
    properties = tuple(PropertyResult(**p) for p in raw_properties)
    return SessionResult(**fields, properties=properties)  # type: ignore[arg-type]


def read_results(path: Path) -> dict[str, SessionResult]:
    """Latest result per instance from a <core>.jsonl file (empty if missing)."""
    if not path.exists():
        return {}
    results = (
        result_from_dict(json.loads(line))
        for line in path.read_text().splitlines()
        if line
    )

    return {r.instance: r for r in results}


def jgu_env(host: str, remote_root: str) -> dict[str, str]:
    """Environment for one jgu call (no ssh connection sharing: many sessions per host)."""
    return dict(os.environ, JGU_HOST=host, JGU_ROOT=remote_root, JGU_SSH_MUX="0")


def available_memory_gb(host: str) -> float:
    """Available memory of a host in GB, or -1 when ssh or parsing fails."""
    completed = subprocess.run(
        [
            "ssh",
            "-o",
            f"ConnectTimeout={SSH_TIMEOUT_S}",
            host,
            "sh -c 'free -g | sed -n 2p'",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    columns = completed.stdout.split()
    if completed.returncode != 0 or len(columns) <= FREE_AVAILABLE_COLUMN:
        return -1.0

    return float(columns[FREE_AVAILABLE_COLUMN])


def reserve_run_name(run_dir: Path, job: Job) -> str:
    """Reserve a run name not used before in this run directory (jgu never reuses names).

    A name is recorded under ``jgu-runs/.reserved`` before its session starts, so a
    session killed before jgu fetches its outputs still uses up its name.
    """
    stem = f"{job.core}-{job.instance}"
    runs = run_dir / "jgu-runs"
    reserved = runs / RESERVED_DIR
    reserved.mkdir(parents=True, exist_ok=True)
    used = [*runs.glob(f"{stem}-r*"), *reserved.glob(f"{stem}-r*")]
    attempt = 1 + max((int(p.name.rsplit("-r", 1)[1]) for p in used), default=0)
    run = f"{stem}-r{attempt}"
    (reserved / run).touch()

    return run


def run_session(job: Job, host: str, settings: Settings) -> SessionResult:
    """Run one instance's Jasper session on a host and parse its outputs.

    A run name already taken on the host (by a session whose outputs were never
    fetched) is skipped for the next one, up to RUN_NAME_ATTEMPTS names.
    """
    result = run_named_session(
        job, host, settings, reserve_run_name(settings.run_dir, job)
    )
    for _ in range(RUN_NAME_ATTEMPTS - 1):
        if RUN_NAME_TAKEN not in result.error:
            break
        result = run_named_session(
            job, host, settings, reserve_run_name(settings.run_dir, job)
        )

    return result


def run_named_session(
    job: Job, host: str, settings: Settings, run: str
) -> SessionResult:
    """Run one instance's Jasper session as jgu run ``run`` and parse its outputs."""
    out = settings.run_dir / "jgu-runs" / run
    command = [
        PYTHON,
        str(JGU),
        "run",
        "--run",
        run,
        "--timeout",
        str(settings.session_timeout_s),
        "--env",
        f"RVF_CORE={job.core}",
        "--env",
        f"RVF_INST={job.instance}",
        "--env",
        f"RVF_TIME_LIMIT={settings.time_limit_s}",
        "--tcl",
        "prove.tcl",
        "--out",
        str(out.relative_to(settings.run_dir)),
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=settings.run_dir,
            env=jgu_env(host, settings.remote_root),
            capture_output=True,
            text=True,
            check=False,
            timeout=settings.session_timeout_s + JGU_GRACE_S,
        )
        stdout, stderr = completed.stdout, completed.stderr
        lost = completed.returncode == JGU_FAILED and SSH_LOST in stderr
    except subprocess.TimeoutExpired:
        stdout, stderr = (
            "",
            f"jgu run did not return within the session limit + {JGU_GRACE_S} s",
        )
        lost = True
    if lost:
        stdout, reattach_stderr = reattach(run, host, settings, out)
        stderr += reattach_stderr
    log_path = out / "jg.log"
    log = log_path.read_text(errors="replace") if log_path.exists() else ""

    return session_result(job, host, run, log, stdout, stderr)


def reattach(run: str, host: str, settings: Settings, out: Path) -> tuple[str, str]:
    """Wait for a started run whose ``jgu run`` lost its ssh connection, then fetch it.

    The remote session keeps running (and stops at its own wall limit), so ``jgu wait
    --fetch`` is retried while the host is unreachable, until the session limit +
    JGU_GRACE_S has passed. Returns the stdout and stderr of the last ``jgu wait``.
    """
    deadline = time.monotonic() + settings.session_timeout_s + JGU_GRACE_S
    stdout, stderr = "", ""
    while (remaining := int(deadline - time.monotonic())) > 0:
        shutil.rmtree(out, ignore_errors=True)
        command = [
            PYTHON,
            str(JGU),
            "wait",
            run,
            "--fetch",
            "--out",
            str(out.relative_to(settings.run_dir)),
            "--poll",
            str(REATTACH_POLL_S),
            "--max",
            str(remaining),
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=settings.run_dir,
                env=jgu_env(host, settings.remote_root),
                capture_output=True,
                text=True,
                check=False,
                timeout=remaining + JGU_GRACE_S,
            )
        except subprocess.TimeoutExpired:
            return stdout, f"\njgu wait {run} did not return"
        stdout, stderr = completed.stdout, completed.stderr
        if completed.returncode != JGU_FAILED:
            break
        time.sleep(REATTACH_POLL_S)

    return stdout, f"\nreattached: {stderr.strip()[-300:]}"


def acquire_host(
    hosts: "queue.Queue[str]", min_mem_gb: float, lock: threading.Lock
) -> str:
    """Take a host slot whose host has enough available memory, waiting if needed."""
    while True:
        host = hosts.get()
        memory = available_memory_gb(host)
        if memory >= min_mem_gb:
            return host
        with lock:
            print(
                f"{time.strftime('%H:%M:%S')} {host}: {memory} GB available, waiting",
                flush=True,
            )
        hosts.put(host)
        time.sleep(MEMORY_RETRY_S)


def worker(
    jobs: "queue.Queue[Job]",
    hosts: "queue.Queue[str]",
    settings: Settings,
    lock: threading.Lock,
) -> None:
    """Run jobs until the queue is empty, appending each result to <core>.jsonl."""
    while True:
        try:
            job = jobs.get_nowait()
        except queue.Empty:
            return
        host = acquire_host(hosts, settings.min_mem_gb, lock)
        try:
            result = run_session(job, host, settings)
        finally:
            hosts.put(host)
        with lock:
            with (settings.run_dir / f"{job.core}.jsonl").open("a") as log:
                log.write(json.dumps(asdict(result)) + "\n")
            print(
                f"{time.strftime('%H:%M:%S')} {job.core} {job.instance} {host} "
                f"{result.verdict} prove={result.prove_wall_s} setup={result.setup_s}",
                flush=True,
            )


def load_jobs(run_dir: Path, cores: list[str], rerun_errors: bool) -> list[Job]:
    """Instances of the cores' harnesses that have no usable result yet."""
    retry = {"error", "timeout"} if rerun_errors else set()
    jobs: list[Job] = []
    for core in cores:
        index_path = run_dir / "harness" / core / "instances.json"
        if not index_path.exists():
            raise SystemExit(
                f"no harness for {core}: {index_path} (run gen_harness.py)"
            )
        index = json.loads(index_path.read_text())
        done = {
            name
            for name, r in read_results(run_dir / f"{core}.jsonl").items()
            if r.verdict not in retry
        }
        jobs += [
            Job(core, name, int(meta["group"]))
            for name, meta in sorted(index.items())
            if name not in done
        ]

    return jobs


def push_harness(run_dir: Path, remote_root: str, host: str) -> None:
    """Upload <run-dir>/harness to $JGU_ROOT/harness on the remote workspace."""
    completed = subprocess.run(
        [PYTHON, str(JGU), "push", "harness"],
        cwd=run_dir,
        env=jgu_env(host, remote_root),
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit("jgu push harness failed")


def csv_rows(result: SessionResult) -> list[dict[str, object]]:
    """CSV rows of one session: one per property, or one row without property fields."""
    session = {
        "core": result.core,
        "group": result.group,
        "instance": result.instance,
        "verdict": result.verdict,
        "setup_s": result.setup_s,
        "prove_wall_s": result.prove_wall_s,
        "session_wall_s": result.session_wall_s,
        "cpu_s": result.cpu_s,
        "host": result.host,
        "run": result.run,
        "jg_exit": result.jg_exit,
        "error": result.error,
    }
    properties = [
        {
            "property": p.name,
            "kind": p.kind,
            "status": p.status,
            "engine": p.engine,
            "property_time_s": p.time_s,
            "min_length": p.min_length,
            "max_length": p.max_length,
        }
        for p in result.properties
    ] or [{}]

    return [session | p for p in properties]


def group_summary(results: list[SessionResult]) -> dict[str, dict[str, int]]:
    """Verdict counts per property group."""
    groups = sorted({r.group for r in results})
    return {
        str(g): dict(Counter(r.verdict for r in results if r.group == g))
        for g in groups
    }


def write_core_outputs(run_dir: Path, core: str, time_limit_s: int) -> None:
    """Rewrite <core>.json and <core>.csv from <core>.jsonl."""
    results = sorted(
        read_results(run_dir / f"{core}.jsonl").values(),
        key=lambda r: (r.group, r.instance),
    )
    document = {
        "core": core,
        "time_limit_s": time_limit_s,
        "engine_mode": "automatic",
        "groups": group_summary(results),
        "instances": [asdict(r) for r in results],
    }
    (run_dir / f"{core}.json").write_text(json.dumps(document, indent=1) + "\n")
    with (run_dir / f"{core}.csv").open("w", newline="") as table:
        writer = csv.DictWriter(table, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(row for r in results for row in csv_rows(r))


def parse_args() -> argparse.Namespace:
    """Command-line arguments."""
    parser = argparse.ArgumentParser(description="riscv-formal plain-Jasper baseline")
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument(
        "--cores", required=True, help="comma-separated, e.g. nerv,ibex,picorv32"
    )
    parser.add_argument(
        "--time-limit", type=int, default=DEFAULT_TIME_LIMIT_S, help="prove limit (s)"
    )
    parser.add_argument(
        "--setup-allowance",
        type=int,
        default=DEFAULT_SETUP_ALLOWANCE_S,
        help="session wall limit = time limit + this (s)",
    )
    parser.add_argument("--hosts", default=DEFAULT_HOSTS)
    parser.add_argument(
        "--slots", type=int, default=DEFAULT_SLOTS, help="sessions per host"
    )
    parser.add_argument("--min-mem-gb", type=float, default=DEFAULT_MIN_MEM_GB)
    parser.add_argument(
        "--remote-root", default=DEFAULT_REMOTE_ROOT, help="remote $JGU_ROOT"
    )
    parser.add_argument("--only", default="", help="comma-separated instance names")
    parser.add_argument("--rerun-errors", action="store_true")
    parser.add_argument(
        "--no-push", action="store_true", help="skip the harness upload"
    )

    return parser.parse_args()


def main() -> None:
    """Run every pending session, then write the per-core JSON and CSV files."""
    args = parse_args()
    run_dir = args.run_dir.resolve()
    cores = [c for c in args.cores.split(",") if c]
    hosts = [h for h in args.hosts.split(",") if h]
    settings = Settings(
        run_dir=run_dir,
        remote_root=args.remote_root,
        time_limit_s=args.time_limit,
        session_timeout_s=args.time_limit + args.setup_allowance,
        min_mem_gb=args.min_mem_gb,
    )

    shutil.copy(HERE / "prove.tcl", run_dir / "prove.tcl")
    if not args.no_push:
        push_harness(run_dir, args.remote_root, hosts[0])

    only = {n for n in args.only.split(",") if n}
    pending = [
        j
        for j in load_jobs(run_dir, cores, args.rerun_errors)
        if not only or j.instance in only
    ]
    print(
        f"{len(pending)} sessions on {len(hosts)} hosts x {args.slots} slots",
        flush=True,
    )

    jobs: queue.Queue[Job] = queue.Queue()
    for job in pending:
        jobs.put(job)
    slots: queue.Queue[str] = queue.Queue()
    for _ in range(args.slots):
        for host in hosts:
            slots.put(host)
    lock = threading.Lock()
    threads = [
        threading.Thread(target=worker, args=(jobs, slots, settings, lock))
        for _ in range(min(len(pending), args.slots * len(hosts)))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    for core in cores:
        write_core_outputs(run_dir, core, args.time_limit)
    print("BASELINE_DONE", flush=True)


if __name__ == "__main__":
    main()
