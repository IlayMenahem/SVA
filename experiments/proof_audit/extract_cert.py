"""Extract proof-check certificates from the replays that a manifest's ledgers cite.

Each replay is rerun in Jasper with dump.tcl appended to the task's copy of jglib.tcl, so it
elaborates and declares its lemmas but proves nothing. The record of what every prove would
have assumed becomes one certificate per benchmark instance:

    <out>/<suite>/<benchmark>/certificate.tcl
    <out>/<suite>/<benchmark>/meta.json    setup, settings, instance ids, notes

Run it with python3.12 (jgu needs it):

    /opt/homebrew/bin/python3.12 extract_cert.py --suite lrgmin-hard --out <dir>
    /opt/homebrew/bin/python3.12 extract_cert.py --suite rvf-nerv --recorded-roots --out <dir> \
        --manifest ../dag_explorer/instances-nerv.json

Nothing here is trusted: harness/proof-check proves every certificate again.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "dag_explorer"))

import kind_sweep
from certificate import Certificate, Prove, build, parse_prove

DUMP_OVERLAY = HERE / "dump.tcl"
DUMP_FILE = "dump.jsonl"
MODE_NAME = "dump"
REMOTE_ROOT = "proof_audit_dump"
HOST = "vlsi-77"
SESSIONS = 4
SESSION_TIMEOUT_S = 1800
SESSION_JOBS = 1
LRGMIN_BENCHES = "data/custom/lrgmin-hard"
LRGMIN_SETUP = "harness/proof-check/setup_lrgmin.tcl"
LRGMIN_SUITE = "lrgmin-hard"
RVF_SETUP = "rvf/harness/instances/{instance}/setup.tcl"
RVF_SETTINGS = ("RVF_HARNESS=../../rvf/harness", "RVF_SRC_ROOT=../../rvf/src")
EBMC_SUFFIX = "_ebmc"
LRGMIN_TARGETS = HERE / "lrgmin_targets.json"
OBSERVER_FILE = "aux_observer.sv"
HDL_SUFFIXES = (".sv", ".v")
RVF_BENCHMARK_DIRS = ("harness", "src")
BIND_INSTANCE = re.compile(
    r"\bbind\s+\w+\s+\w+\s*(?:#\s*\(.*?\)\s*)?(\w+)\s*\(", re.DOTALL
)


@dataclass(frozen=True)
class Epoch:
    """What one elaboration of a replay did.

    Attributes:
        analyzed: The arguments of the analyze calls that led to the elaboration.
        elaborate: The arguments of the elaborate call.
        proves: The prove calls made before the next elaboration.
        instance: The riscv-formal instance name the setup script set; empty otherwise.
    """

    analyzed: tuple[str, ...]
    elaborate: tuple[str, ...]
    proves: tuple[Prove, ...]
    instance: str


@dataclass(frozen=True)
class Benchmark:
    """How run_check.sh is told which benchmark a certificate is for.

    Attributes:
        key: The directory name of the certificate.
        setup: The benchmark setup script, a path in the benchmark tree.
        settings: NAME=VALUE settings of the setup script.
        targets: Replay property name -> benchmark target name.
    """

    key: str
    setup: str
    settings: tuple[str, ...]
    targets: Mapping[str, str]


def split_epochs(events: Sequence[Mapping[str, object]]) -> list[Epoch]:
    """Group the events of dump.jsonl by elaboration.

    Args:
        events: The decoded lines of dump.jsonl, in order.

    Returns:
        One epoch per elaboration that was followed by at least one prove.

    Example:
        >>> prove = {"props": [], "assumes": [], "stopats": [], "iva": [], "counters": [],
        ...          "engines": [], "limit": "", "instance": "reg_ch0"}
        >>> events = [{"analyze": ["a.sv"]}, {"elaborate": ["-top", "a"]}, {"prove": prove}]
        >>> [(e.analyzed, e.instance, len(e.proves)) for e in split_epochs(events)]
        [(('a.sv',), 'reg_ch0', 1)]
    """
    epochs: list[Epoch] = []
    analyzed: list[str] = []
    elaborate: tuple[str, ...] = ()
    proves: list[Prove] = []
    instance = ""

    def close() -> None:
        if proves:
            epochs.append(Epoch(tuple(analyzed), elaborate, tuple(proves), instance))

    for event in events:
        if "analyze" in event:
            if proves:
                close()
                analyzed, proves = [], []
            analyzed.extend(str(word) for word in event["analyze"])  # type: ignore[attr-defined]
        elif "elaborate" in event:
            elaborate = tuple(str(word) for word in event["elaborate"])  # type: ignore[attr-defined]
        elif "prove" in event:
            record = event["prove"]
            assert isinstance(record, dict)
            proves.append(parse_prove(record))
            instance = str(record.get("instance", ""))
    close()

    return epochs


def lrgmin_bench(analyzed: Sequence[str]) -> str:
    """The pristine bench file that a replay's analyzed files stand for.

    Args:
        analyzed: The arguments of the replay's analyze calls.

    Returns:
        The file name under data/custom/lrgmin-hard whose stem, without `_ebmc`, equals the
        stem of an analyzed file.

    Raises:
        ValueError: If no analyzed file matches exactly one bench.
    """
    benches = {
        path.stem.removesuffix(EBMC_SUFFIX): path.name
        for path in (REPO / LRGMIN_BENCHES).glob("*.sv")
    }
    stems = {Path(word).stem.removesuffix(EBMC_SUFFIX) for word in analyzed}
    matches = sorted(benches[stem] for stem in stems & benches.keys())
    if len(matches) != 1:
        raise ValueError(f"analyzed files {sorted(stems)} match benches {matches}")

    return matches[0]


def lrgmin_target(bench: str) -> str:
    """The name Jasper gives the target that setup_lrgmin.tcl adds to a bench.

    Args:
        bench: The bench file name under data/custom/lrgmin-hard.

    Returns:
        The target's property name, from lrgmin_targets.json. That file holds what the
        checker itself reports as the target of each bench when given an empty certificate.

    Raises:
        KeyError: If the bench is not listed.
    """
    targets: dict[str, str] = json.loads(LRGMIN_TARGETS.read_text())

    return targets[bench]


def recorded_ids(events: Sequence[Mapping[str, object]]) -> dict[str, str]:
    """Property name -> the ledger id the replay recorded for it."""
    ids: dict[str, str] = {}
    for event in events:
        record = event.get("record")
        if isinstance(record, dict) and record.get("id"):
            ids[str(record["prop"])] = str(record["id"])

    return ids


def benchmark_of(
    suite: str, epoch: Epoch, ids: Mapping[str, str], ledger_targets: frozenset[str]
) -> Benchmark:
    """Identify the benchmark an epoch proved and its targets among the replay's properties.

    Args:
        suite: `lrgmin-hard`, or a riscv-formal suite name.
        epoch: One elaboration of a replay.
        ids: Property name -> recorded ledger id.
        ledger_targets: The target ids of the ledgers that cite the replay.

    Returns:
        The benchmark.

    Raises:
        ValueError: If the bench of a Large Lemma Miners replay cannot be identified.
    """
    proved = [
        prop for call in epoch.proves for prop in call.props if prop.type == "assert"
    ]
    if suite != LRGMIN_SUITE:
        return Benchmark(
            key=epoch.instance,
            setup=RVF_SETUP.format(instance=epoch.instance),
            settings=RVF_SETTINGS,
            targets={prop.name: prop.name for prop in proved if not prop.tcl},
        )

    bench = lrgmin_bench(epoch.analyzed)
    target = lrgmin_target(bench)
    names = [
        prop.name
        for prop in proved
        if ids.get(prop.name, prop.name) in ledger_targets | {"target"}
        or prop.name.endswith(".target")
        or not prop.tcl
    ]

    return Benchmark(
        key=Path(bench).stem.removesuffix(EBMC_SUFFIX),
        setup=LRGMIN_SETUP,
        settings=(f"CHECK_BENCH={LRGMIN_BENCHES}/{bench}",),
        targets=dict.fromkeys(names, target),
    )


@dataclass(frozen=True)
class Dump:
    """A rerun replay: what it recorded and where its files are.

    Attributes:
        events: The decoded lines of dump.jsonl; empty when the replay wrote none.
        work: The local copy of the task directory the replay was uploaded from.
        fetched: The local directory with the outputs fetched from the remote run.
    """

    events: tuple[dict[str, object], ...]
    work: Path
    fetched: Path

    def local(self, analyzed: str) -> Path | None:
        """The local copy of a file the replay analyzed, or None when it has none.

        A file of the remote run directory is either an uploaded input (same relative path
        under the task copy) or one the replay generated (fetched with the run's out/).
        """
        marker = f"/runs/{self.fetched.name}/"
        relative = analyzed.partition(marker)[2] if marker in analyzed else analyzed
        if relative.startswith(("/", "-", "+")):
            return None
        found = [root / relative for root in (self.work, self.fetched)]

        return next((path for path in found if path.is_file()), None)


def read_dump(work: Path, fetched: Path) -> Dump:
    """Read the dump.jsonl of a fetched run directory."""
    path = fetched / "out" / DUMP_FILE
    lines = path.read_text().splitlines() if path.exists() else []
    events = tuple(json.loads(line) for line in lines if line.strip())

    return Dump(events, work, fetched)


def run_prefix(unit: kind_sweep.Unit) -> str:
    """The run-name prefix of a unit's dump runs."""
    return f"{MODE_NAME}-{unit.name.replace('+', '_')[:60]}-"


def latest_dump(unit: kind_sweep.Unit, scratch: Path) -> Dump:
    """The most recent fetched dump of a unit.

    Raises:
        FileNotFoundError: If the unit has no fetched dump under scratch.
    """
    work = scratch / unit.task
    fetched = sorted((work / "jgu-runs").glob(run_prefix(unit) + "*"))
    if not fetched:
        raise FileNotFoundError(f"no dump of {unit.name} under {work}")

    return read_dump(work, fetched[-1])


def dump_unit(
    unit: kind_sweep.Unit, scratch: Path, host: str, remote_root: str, stamp: str
) -> Dump:
    """Rerun one replay with dump.tcl and return what it recorded.

    Args:
        unit: The replay run and its env overrides.
        scratch: The directory holding the prepared copies of the task directories.
        host: The ssh host that runs Jasper.
        remote_root: The remote workspace; empty to rerun under the recorded root.
        stamp: A suffix that makes the run name new.

    Returns:
        The dump.
    """
    work = scratch / unit.task
    replay = unit.replay
    run = run_prefix(unit) + stamp
    out = work / "jgu-runs" / run
    root = f"{remote_root}/{unit.task}" if remote_root else replay.root
    command = kind_sweep.sweep_command(
        python=sys.executable,
        work=work,
        replay=replay,
        host=host,
        root=root,
        run=run,
        env=kind_sweep.merge_env(replay.env_for(root, run), unit.env),
        timeout_s=SESSION_TIMEOUT_S,
        jobs=SESSION_JOBS,
        out=out,
    )
    with (scratch / f"{run}.log").open("w") as log:
        subprocess.run(
            command, cwd=work, stdout=log, stderr=subprocess.STDOUT, check=False
        )

    return read_dump(work, out)


def observer_text(epoch: Epoch, dump: Dump, suite: str) -> str:
    """The files a replay analyzed besides the benchmark, as one observer file.

    Args:
        epoch: One elaboration of the replay.
        dump: The replay's files.
        suite: The benchmark suite, which decides what belongs to the benchmark.

    Returns:
        The files as the agent wrote them, concatenated in the order they were analyzed;
        empty when the replay analyzed nothing besides the benchmark.
    """
    bench = lrgmin_bench(epoch.analyzed) if suite == LRGMIN_SUITE else ""
    extras = []
    for word in epoch.analyzed:
        path = dump.local(word)
        if path is None or path.suffix not in HDL_SUFFIXES:
            continue
        root = dump.work if dump.work in path.parents else dump.fetched
        from_benchmark = (
            path.stem.removesuffix(EBMC_SUFFIX)
            == Path(bench).stem.removesuffix(EBMC_SUFFIX)
            if suite == LRGMIN_SUITE
            else any(
                part in RVF_BENCHMARK_DIRS for part in path.relative_to(root).parts
            )
        )
        if not from_benchmark:
            extras.append(path.read_text())

    return "\n".join(extras)


def write_certificate(
    directory: Path,
    benchmark: Benchmark,
    certificate: Certificate,
    observer: str,
    meta: Mapping[str, object],
) -> None:
    """Write certificate.tcl, the observer file if any, and meta.json into a directory."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "certificate.tcl").write_text(certificate.text)
    if observer:
        (directory / OBSERVER_FILE).write_text(observer)
    document = {
        **meta,
        "setup": benchmark.setup,
        "settings": list(benchmark.settings),
        "notes": list(certificate.notes),
    }
    (directory / "meta.json").write_text(json.dumps(document, indent=1) + "\n")


def extract_unit(
    unit: kind_sweep.Unit,
    ledgers: Mapping[str, Mapping[str, object]],
    suite: str,
    dump: Dump,
    out: Path,
) -> list[str]:
    """Write the certificates of one replay; returns the benchmark keys written.

    An observer is kept only when a lemma names one of the instances it binds.
    """
    ids = recorded_ids(dump.events)
    ledger_targets = frozenset(
        str(ledgers[instance.id]["target"]) for instance in unit.instances
    )
    written = []
    for epoch in split_epochs(dump.events):
        benchmark = benchmark_of(suite, epoch, ids, ledger_targets)
        meta = {
            "suite": suite,
            "instances": [instance.id for instance in unit.instances],
            "replay": str(unit.run_json.relative_to(REPO)),
            "analyzed": list(epoch.analyzed),
            "elaborate": list(epoch.elaborate),
        }
        observer = observer_text(epoch, dump, suite)
        plain = build(epoch.proves, benchmark.targets)
        used = any(
            re.search(rf"\b{instance}\b", plain.text)
            for instance in BIND_INSTANCE.findall(observer)
        )
        certificate = (
            build(epoch.proves, benchmark.targets, [OBSERVER_FILE]) if used else plain
        )
        write_certificate(
            out / suite / benchmark.key,
            benchmark,
            certificate,
            observer if used else "",
            meta,
        )
        written.append(benchmark.key)

    return written


def load_all_instances(path: Path) -> tuple[Path, list[kind_sweep.Instance]]:
    """Read a manifest, keeping the structure-only instances that kind_sweep skips."""
    data = json.loads(path.read_text())
    instances = [
        kind_sweep.Instance(
            id=entry["id"],
            task=entry["task"],
            ledger=entry["ledger"],
            env=tuple(sorted(entry.get("env", {}).items())),
        )
        for entry in data["instances"]
    ]

    return REPO / data["run_dir"], instances


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--manifest", type=Path, default=kind_sweep.INSTANCES)
    parser.add_argument("--suite", required=True, help="benchmark tree name")
    parser.add_argument("--out", type=Path, required=True, help="certificate root")
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--recorded-roots", action="store_true")
    parser.add_argument(
        "--reuse", action="store_true", help="rebuild from the dumps already fetched"
    )
    parser.add_argument("--instances", help="comma separated instance ids")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--sessions", type=int, default=SESSIONS)

    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_arguments(argv)
    run_dir, instances = load_all_instances(args.manifest)
    if args.instances:
        wanted = set(args.instances.split(","))
        instances = [instance for instance in instances if instance.id in wanted]
    units, ledgers = kind_sweep.build_units(run_dir, instances)
    remote_root = "" if args.recorded_roots else f"{REMOTE_ROOT}/{args.suite}"
    stamp = time.strftime("%m%d%H%M%S")
    args.scratch.mkdir(parents=True, exist_ok=True)
    for task_dir in () if args.reuse else sorted({unit.task_dir for unit in units}):
        synced = {
            name
            for unit in units
            if unit.task_dir == task_dir
            for name in unit.replay.top_level
        }
        kind_sweep.prepare_work_dir(
            task_dir, args.scratch / task_dir.name, (DUMP_OVERLAY,), sorted(synced)
        )
    for unit in units if remote_root and not args.reuse else ():
        kind_sweep.push_inputs(
            unit, args.scratch, args.host, sys.executable, remote_root
        )

    def execute(unit: kind_sweep.Unit) -> dict[str, object]:
        if args.reuse:
            dump = latest_dump(unit, args.scratch)
        else:
            dump = dump_unit(unit, args.scratch, args.host, remote_root, stamp)
        try:
            written: object = extract_unit(unit, ledgers, args.suite, dump, args.out)
        except (KeyError, ValueError) as error:
            written = f"error: {error}"
        summary = {
            "unit": unit.name,
            "events": len(dump.events),
            "certificates": written,
        }
        print(json.dumps(summary), flush=True)

        return summary

    with ThreadPoolExecutor(max_workers=args.sessions) as pool:
        summaries = list(pool.map(execute, units))

    return 0 if all(isinstance(s["certificates"], list) for s in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())
