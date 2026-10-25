#!/usr/bin/env python3
"""Accept a proof only if the ledger's DAG is valid and one clean replay proves its closure."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import NamedTuple

from ledger import parse_dag
from proof_io import (
    Json,
    contained_file,
    digest,
    finite_number,
    indexed,
    json_object,
    load_json,
    require,
    require_texts,
    resolve,
    text,
    unique_strings,
)


class _Replay(NamedTuple):
    """The ledger's replay entry.

    Attributes:
        run: The absolute path of the replay's run.json.
        run_sha256: The SHA-256 the ledger records for run.json.
        evidence_file: The results file's path relative to the run directory.
        evidence_sha256: The SHA-256 the ledger records for the results file.
        covers: The IDs of covers the replay must reach.
    """

    run: Path
    run_sha256: str
    evidence_file: str
    evidence_sha256: str
    covers: list[str]


def validate(path: str | Path) -> Json:
    """Validate a ledger against its recorded replay.

    The ledger, replay entry, and results formats are described in
    references/recording.md.

    Args:
        path: The ledger file; relative run paths in it resolve from its
            directory.

    Returns:
        {"accepted": bool, "formal_validity": "not_certified",
        "errors": list[str]}. A proof is accepted when errors is empty.
        Problems in the ledger, run record, inputs, or results file are
        reported in errors rather than raised.
    """
    try:
        ledger = json_object(load_json(path), "ledger")
        errors = _replay_errors(ledger, Path(path).resolve().parent)
    except (OSError, TypeError, ValueError) as exc:
        errors = [str(exc)]

    return {
        "accepted": not errors,
        "formal_validity": "not_certified",
        "errors": errors,
    }


def main() -> int:
    """Validate the ledger named on the command line and print the result as JSON.

    Returns:
        The exit status: 0 if the proof is accepted, otherwise 1.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger")
    result = validate(parser.parse_args().ledger)

    print(json.dumps(result, indent=2))
    return 0 if result["accepted"] else 1


def _replay_errors(ledger: Json, base: Path) -> list[str]:
    """Check the ledger's DAG, replay record, and replayed properties.

    Args:
        ledger: The decoded ledger object.
        base: The ledger's directory; relative run paths resolve from it.

    Returns:
        One error per closure obligation or cover that the replay does not
        establish; empty if the proof is accepted.

    Raises:
        OSError: If the run record, an input, or evidence cannot be read.
        TypeError: If the DAG, replay entry, run record, or results have the
            wrong JSON type.
        ValueError: If the DAG, replay entry, run record, inputs, or archived
            evidence are invalid.
    """
    dag = parse_dag(ledger)
    replay = _parse_replay(ledger, base)

    run = _load_run(replay)
    _check_execution(run)
    _check_inputs(run)
    results = _replay_results(replay, _archived_evidence(run, replay.run.parent))

    checks = [
        *(
            partial(
                _check_obligation, results, name, dag.edges[name] | dag.premises[name]
            )
            for name in sorted(dag.closure)
        ),
        *(partial(_check_cover, results, name) for name in replay.covers),
    ]
    errors = [_failure(check) for check in checks]
    return [error for error in errors if error is not None]


def _parse_replay(ledger: Json, base: Path) -> _Replay:
    """Read and check the ledger's replay entry.

    Args:
        ledger: The decoded ledger object.
        base: The ledger's directory; the run path resolves from it.

    Returns:
        The replay entry.

    Raises:
        TypeError: If the replay entry or its evidence is not an object, or
            covers is not a list.
        ValueError: If proof_kind is not "unbounded", a required text field is
            missing, or covers is empty or invalid.

    Example:
        >>> ledger = {
        ...     "replay": {
        ...         "run": "proof-runs/replay-001/run.json",
        ...         "run_sha256": "0a1b",
        ...         "proof_kind": "unbounded",
        ...         "evidence": {
        ...             "file": "reports/000-results.json",
        ...             "sha256": "2c3d",
        ...             "locator": "replay results file",
        ...         },
        ...         "context_review": "clean prover state",
        ...         "covers": ["cov_target_pre"],
        ...     }
        ... }
        >>> replay = _parse_replay(ledger, Path("/nonexistent/proof"))
        >>> replay.run.as_posix(), replay.covers
        ('/nonexistent/proof/proof-runs/replay-001/run.json', ['cov_target_pre'])
    """
    replay = json_object(ledger.get("replay"), "replay entry")
    require(
        replay.get("proof_kind") == "unbounded", "replay proof_kind must be unbounded"
    )
    require_texts(replay, "context_review")

    evidence = json_object(replay.get("evidence"), "replay evidence")
    require_texts(evidence, "locator")

    covers = unique_strings(replay.get("covers"), "replay covers")
    require(bool(covers), "replay needs at least one nonvacuity cover")

    return _Replay(
        run=resolve(base, text(replay, "run")),
        run_sha256=text(replay, "run_sha256"),
        evidence_file=text(evidence, "file"),
        evidence_sha256=text(evidence, "sha256"),
        covers=covers,
    )


def _load_run(replay: _Replay) -> Json:
    """Load the replay's run record after checking its hash.

    Args:
        replay: The replay entry naming run.json and its expected hash.

    Returns:
        The decoded run record.

    Raises:
        OSError: If run.json cannot be read.
        TypeError: If run.json does not hold an object.
        ValueError: If its hash differs from the ledger's, it is not valid
            JSON, or its schema version is not 1.
    """
    require(digest(replay.run) == replay.run_sha256, "run record hash mismatch")

    run = json_object(load_json(replay.run), "run record")
    require(run.get("schema_version") == 1, "invalid run schema")
    return run


def _check_execution(run: Json) -> None:
    """Check that the run record describes one clean, completed execution.

    Args:
        run: The decoded run record.

    Raises:
        ValueError: If the run did not complete with exit code 0, recorded
            errors, lacks a command or tool version, or has invalid
            timestamps.

    Example:
        >>> run = {
        ...     "status": "completed",
        ...     "exit_code": 0,
        ...     "errors": [],
        ...     "command": ["/bin/sh", "replay.sh"],
        ...     "tool_version": "prover 1.0",
        ...     "started_at": 10.0,
        ...     "finished_at": 12.5,
        ... }
        >>> _check_execution(run)
        >>> _check_execution(run | {"status": "timeout"})
        Traceback (most recent call last):
        ...
        ValueError: replay lacks successful completed execution
    """
    exit_code = run.get("exit_code")
    require(
        run.get("status") == "completed" and type(exit_code) is int and exit_code == 0,
        "replay lacks successful completed execution",
    )
    require(run.get("errors") == [], "run contains recording errors")

    command = run.get("command")
    require(
        isinstance(command, list)
        and bool(command)
        and all(isinstance(arg, str) for arg in command)
        and bool(command[0]),
        "missing replay command",
    )
    require_texts(run, "tool_version")

    started = finite_number(run.get("started_at"), "started_at")
    finished = finite_number(run.get("finished_at"), "finished_at")
    require(finished >= started, "run finished before it started")


def _check_inputs(run: Json) -> None:
    """Check that the run's manifest inputs were stable and are still current.

    Args:
        run: The decoded run record.

    Raises:
        OSError: If an input can no longer be read.
        TypeError: If the fingerprints or manifest are not objects, or the
            manifest files are not a list.
        ValueError: If inputs changed during the run, the cwd is relative,
            the manifest and fingerprints name different files, or an input's
            current hash differs from the recorded one.
    """
    before = json_object(run.get("inputs_before"), "input fingerprints")
    require(bool(before), "missing input fingerprints")
    require(
        before == run.get("inputs_after") and run.get("inputs_unchanged") is True,
        "inputs changed during run",
    )

    cwd = Path(text(run, "cwd"))
    require(cwd.is_absolute(), "run cwd must be absolute")
    manifest = json_object(run.get("manifest"), "manifest")
    files = unique_strings(manifest.get("files"), "manifest files")
    require(
        {str(resolve(cwd, name)) for name in files} == before.keys(),
        "manifest/fingerprint mismatch",
    )

    stale = sorted(path for path, sha in before.items() if digest(path) != sha)
    require(not stale, f"stale input: {stale}")


def _archived_evidence(run: Json, run_dir: Path) -> dict[str, str]:
    """Check the hashes of the evidence archived with the run.

    Args:
        run: The decoded run record.
        run_dir: The directory holding run.json and its evidence.

    Returns:
        The current SHA-256 of each archived file, keyed by its path relative
        to run_dir.

    Raises:
        OSError: If an evidence file cannot be read.
        TypeError: If the evidence entry is not an object.
        ValueError: If no evidence is recorded, a path escapes run_dir or is
            missing, or a file's hash differs from the recorded one.
    """
    recorded = json_object(run.get("evidence"), "archived evidence")
    require(bool(recorded), "missing archived evidence")

    hashes = {name: digest(contained_file(run_dir, name)) for name in recorded}
    mismatched = sorted(name for name, sha in hashes.items() if sha != recorded[name])
    require(not mismatched, f"archived evidence hash mismatch: {mismatched}")
    return hashes


def _replay_results(replay: _Replay, evidence: dict[str, str]) -> dict[str, Json]:
    """Load the replayed properties from the results file the ledger cites.

    Args:
        replay: The replay entry naming the results file and its hash.
        evidence: The current hashes of the run's archived files.

    Returns:
        The replayed properties keyed by ID.

    Raises:
        OSError: If the results file cannot be read.
        TypeError: If the results or their properties have the wrong JSON
            type.
        ValueError: If the cited file is not archived with the ledger's hash,
            is not valid JSON, or repeats a property ID.
    """
    require(
        evidence.get(replay.evidence_file) == replay.evidence_sha256,
        "cited evidence hash mismatch",
    )

    results = load_json(contained_file(replay.run.parent, replay.evidence_file))
    properties = json_object(results, "replay results").get("properties")
    return indexed(properties, "replay property")


def _replayed(results: dict[str, Json], name: str, kind: str) -> Json:
    """Find a replayed property of the expected kind.

    Args:
        results: The replayed properties keyed by ID.
        name: The property's ID.
        kind: The expected kind, "assert" or "cover".

    Returns:
        The property's result.

    Raises:
        ValueError: If the property was not replayed or has another kind.

    Example:
        >>> results = {"target": {"kind": "assert"}}
        >>> _replayed(results, "target", "assert")
        {'kind': 'assert'}
        >>> _replayed(results, "target", "cover")
        Traceback (most recent call last):
        ...
        ValueError: target: replayed as assert
    """
    result = results.get(name)
    if result is None:
        raise ValueError(f"{kind} not replayed: {name}")

    require(result.get("kind") == kind, f"{name}: replayed as {result.get('kind')}")
    return result


def _check_obligation(results: dict[str, Json], name: str, allowed: set[str]) -> None:
    """Check that an obligation was proven assuming only what it declares.

    Args:
        results: The replayed properties keyed by ID.
        name: The obligation's ID.
        allowed: The dependency and premise IDs the obligation may assume.

    Raises:
        TypeError: If the result's assumed field is not a list.
        ValueError: If the obligation was not replayed as a proven assert
            with an engine, or assumed an undeclared ID.

    Example:
        >>> proven = {"kind": "assert", "status": "proven", "engine": "Hp"}
        >>> results = {"target": proven | {"assumed": ["helper"]}}
        >>> _check_obligation(results, "target", {"helper"})
        >>> _check_obligation(results, "target", set())
        Traceback (most recent call last):
        ...
        ValueError: target: undeclared assumptions ['helper']
    """
    result = _replayed(results, name, "assert")
    require(
        result.get("status") == "proven",
        f"{name}: replay status {result.get('status')}",
    )
    require_texts(result, "engine")

    assumed = set(unique_strings(result.get("assumed"), f"{name} assumed"))
    require(
        assumed <= allowed,
        f"{name}: undeclared assumptions {sorted(assumed - allowed)}",
    )


def _check_cover(results: dict[str, Json], name: str) -> None:
    """Check that a nonvacuity cover was reached.

    Args:
        results: The replayed properties keyed by ID.
        name: The cover's ID.

    Raises:
        ValueError: If the cover was not replayed as a cover or not covered.

    Example:
        >>> _check_cover({"cov": {"kind": "cover", "status": "covered"}}, "cov")
        >>> _check_cover({"cov": {"kind": "cover", "status": "unreachable"}}, "cov")
        Traceback (most recent call last):
        ...
        ValueError: cov: cover status unreachable
    """
    result = _replayed(results, name, "cover")
    require(
        result.get("status") == "covered",
        f"{name}: cover status {result.get('status')}",
    )


def _failure(check: Callable[[], None]) -> str | None:
    """Run a check and capture its validation error.

    Args:
        check: A check that raises TypeError or ValueError on failure.

    Returns:
        The error message, or None if the check passes.

    Example:
        >>> _failure(lambda: require(False, "not proven"))
        'not proven'
        >>> _failure(lambda: None) is None
        True
    """
    try:
        check()
    except (TypeError, ValueError) as exc:
        return str(exc)

    return None


if __name__ == "__main__":
    sys.exit(main())
