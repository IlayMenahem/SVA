#!/usr/bin/env python3.12
"""Copy baseline results of unchanged instances from an earlier run directory into a new one.

An instance's result is reused when the earlier run has a result for it (not ``error`` or
``timeout``) and its generated inputs are equivalent in both harnesses:

- every file of ``instances/<name>/`` is equal, with ``defines.sv`` compared as a set of lines
  (genchecks writes the CSR macro lines in no fixed order) and ``setup.tcl`` without the lines
  that set ``rvf_reset_copies`` or ``rvf_no_order_wrap`` to an empty list (the default);
- its ``instances.json`` entry is equal, ignoring keys that hold their default (``NEUTRAL_META``);
- the core-level files (``common.tcl``, the wrapper, ...) are equal, except those named with
  ``--reviewed``: changes checked by hand to leave every instance that the instance-level
  comparison accepts unchanged (e.g. a block behind a define that only changed instances set).

Reused records are appended to ``<new>/<core>.jsonl`` with their ``jgu-runs/<run>`` directories,
and listed in ``<new>/reused.json``. Run it before ``run_baseline.py``, which then skips them.

Example:
    python3.12 experiments/rvf_baseline/reuse_results.py \\
        --old results/2026-12-02-rvf-baseline --new results/2026-12-03-rvf-baseline \\
        --cores picorv32,ibex,nerv,toooba --reviewed common.tcl,wrapper.sv

Raises:
    SystemExit: a missing harness, or core-level files that differ and are not reviewed.
"""

import argparse
import json
import shutil
from dataclasses import asdict
from pathlib import Path

from run_baseline import read_results

UNUSABLE = frozenset({"error", "timeout"})
NEUTRAL_META: dict[str, object] = {
    "bounded": False,
    "reset_copies": [],
    "no_order_wrap": [],
}
DEFAULT_SETUP_LINES = frozenset({"set rvf_reset_copies {}", "set rvf_no_order_wrap {}"})


def canonical(path: Path) -> object:
    """A file's content in the form compared between harnesses."""
    text = path.read_text()
    if path.name == "defines.sv":
        return sorted(text.splitlines())
    if path.name == "setup.tcl":
        return [line for line in text.splitlines() if line not in DEFAULT_SETUP_LINES]

    return text


def instance_inputs(harness: Path, name: str, meta: dict[str, object]) -> object:
    """Everything of one instance that the comparison looks at."""
    directory = harness / "instances" / name
    files = {
        p.relative_to(directory).as_posix(): canonical(p)
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }
    kept_meta = {k: v for k, v in meta.items() if NEUTRAL_META.get(k, object()) != v}

    return files, kept_meta


def core_files(harness: Path) -> dict[str, bytes]:
    """Core-level files of a harness (all but instances/ and instances.json)."""
    return {
        p.relative_to(harness).as_posix(): p.read_bytes()
        for p in sorted(harness.rglob("*"))
        if p.is_file()
        and p.relative_to(harness).parts[0] not in ("instances", "instances.json")
    }


def changed_core_files(old: Path, new: Path) -> set[str]:
    """Names of core-level files that differ or exist in one harness only."""
    old_files, new_files = core_files(old), core_files(new)

    return {
        name
        for name in old_files.keys() | new_files.keys()
        if old_files.get(name) != new_files.get(name)
    }


def reuse_core(
    old_run: Path, new_run: Path, core: str, reviewed: set[str]
) -> list[str]:
    """Copy the reusable results of one core; returns the reused instance names."""
    old_harness, new_harness = old_run / "harness" / core, new_run / "harness" / core
    for harness in (old_harness, new_harness):
        if not (harness / "instances.json").exists():
            raise SystemExit(f"no harness: {harness}")
    unreviewed = changed_core_files(old_harness, new_harness) - reviewed
    if unreviewed:
        raise SystemExit(f"{core}: core-level files changed: {sorted(unreviewed)}")

    old_index = json.loads((old_harness / "instances.json").read_text())
    new_index = json.loads((new_harness / "instances.json").read_text())
    old_results = read_results(old_run / f"{core}.jsonl")
    done = read_results(new_run / f"{core}.jsonl")
    reused: list[str] = []
    with (new_run / f"{core}.jsonl").open("a") as log:
        for name, meta in sorted(new_index.items()):
            result = old_results.get(name)
            if (
                name in done
                or result is None
                or result.verdict in UNUSABLE
                or name not in old_index
                or instance_inputs(old_harness, name, old_index[name])
                != instance_inputs(new_harness, name, meta)
            ):
                continue
            source = old_run / "jgu-runs" / result.run
            if source.exists():
                shutil.copytree(source, new_run / "jgu-runs" / result.run)
            log.write(json.dumps(asdict(result)) + "\n")
            reused.append(name)

    return reused


def main() -> None:
    """Reuse the results of every requested core and write reused.json."""
    parser = argparse.ArgumentParser(description="reuse unchanged baseline results")
    parser.add_argument("--old", required=True, type=Path, help="earlier run directory")
    parser.add_argument("--new", required=True, type=Path, help="new run directory")
    parser.add_argument("--cores", required=True, help="comma-separated")
    parser.add_argument(
        "--reviewed",
        default="",
        help="comma-separated core-level files whose changes were reviewed",
    )
    args = parser.parse_args()
    reviewed = {n for n in args.reviewed.split(",") if n}

    summary: dict[str, object] = {"from": str(args.old), "reviewed": sorted(reviewed)}
    for core in (c for c in args.cores.split(",") if c):
        names = reuse_core(args.old, args.new, core, reviewed)
        total = len(
            json.loads((args.new / "harness" / core / "instances.json").read_text())
        )
        print(f"{core}: reused {len(names)} of {total} instances", flush=True)
        summary[core] = names
    (args.new / "reused.json").write_text(json.dumps(summary, indent=1) + "\n")


if __name__ == "__main__":
    main()
