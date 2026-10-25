#!/usr/bin/env python3
"""Record one bounded POSIX command without interpreting its proof outcome."""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import NamedTuple, TypedDict

from proof_io import (
    Json,
    digest,
    json_object,
    load_json,
    require,
    resolve,
    unique_strings,
    write_json,
)


class RunRecord(TypedDict):
    """The schema of run.json, which validate_proof.py checks.

    Attributes:
        schema_version: Always 1.
        command: The executed argument vector.
        cwd: The command's absolute working directory.
        timeout_seconds: The wall-clock limit of the command.
        tool_version: The caller-supplied prover version, recorded verbatim.
        manifest: The input manifest as supplied.
        inputs_before: The SHA-256 of each manifest file before the run, keyed
            by absolute path.
        inputs_after: The same after the run; None for a file that became
            unreadable.
        inputs_unchanged: Whether inputs_after equals inputs_before.
        started_at: The Unix time just before launch.
        finished_at: The Unix time after the process group was killed.
        elapsed_seconds: The monotonic duration of execution and cleanup.
        status: "completed", "timeout", "interrupted", or "launch_error".
        exit_code: The command's exit code; None if it never launched.
        errors: Launch, input, and archive errors.
        evidence: The SHA-256 of stdout.log, stderr.log, and each archived
            report, keyed by path relative to the output directory.
    """

    schema_version: int
    command: list[str]
    cwd: str
    timeout_seconds: float
    tool_version: str
    manifest: Json
    inputs_before: dict[str, str]
    inputs_after: dict[str, str | None]
    inputs_unchanged: bool
    started_at: float
    finished_at: float
    elapsed_seconds: float
    status: str
    exit_code: int | None
    errors: list[str]
    evidence: dict[str, str]


@dataclass(frozen=True)
class _Request:
    """A checked recording request.

    Attributes:
        cwd: The command's absolute working directory.
        manifest: The input manifest as supplied.
        inputs: The manifest files as absolute paths.
        reports: The report files to archive, as absolute paths that do not
            exist yet.
        output: The absolute path of the output directory to create.
        timeout: The wall-clock limit in seconds.
        tool_version: The caller-supplied prover version.
        command: The argument vector to execute without a shell.
    """

    cwd: Path
    manifest: Json
    inputs: list[Path]
    reports: list[Path]
    output: Path
    timeout: float
    tool_version: str
    command: list[str]


class _Execution(NamedTuple):
    """The outcome of running the command.

    Attributes:
        status: "completed", "timeout", "interrupted", or "launch_error".
        exit_code: The command's exit code; None if it never launched.
        errors: The launch error, if any.
    """

    status: str
    exit_code: int | None
    errors: list[str]


class _Attempt(NamedTuple):
    """The outcome of a file operation that yields a hash.

    Attributes:
        sha256: The resulting hash; None if the operation failed.
        error: The operation's error; None if it succeeded.
    """

    sha256: str | None
    error: OSError | None


def main() -> int:
    """Record the command given after `--` on the command line.

    The output directory receives stdout.log, stderr.log, archived reports,
    and run.json; run.json's path, hash, and execution status are printed.

    Returns:
        The exit status: 0 for a completed zero-exit run with unchanged inputs
        and no recording errors, 1 for any other finished recording, 2 for
        invalid setup, 124 on timeout, and 130 on interruption.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument(
        "--output", required=True, help="new directory; never overwrite"
    )
    parser.add_argument("--timeout", required=True, type=_positive_timeout)
    parser.add_argument(
        "--tool-version", default="", help="recorded verbatim; not probed"
    )
    parser.add_argument(
        "--report", action="append", default=[], help="report path relative to cwd"
    )
    parser.add_argument("command", nargs=argparse.REMAINDER)

    try:
        return _record(_parse_request(parser.parse_args()))
    except (OSError, TypeError, ValueError) as exc:
        print(f"recording error: {exc}", file=sys.stderr)
        return 2


def _positive_timeout(value: str) -> float:
    """Parse the --timeout argument.

    Args:
        value: The argument as typed.

    Returns:
        The timeout in seconds.

    Raises:
        ValueError: If value is not a number.
        argparse.ArgumentTypeError: If the number is not finite and positive.

    Example:
        >>> _positive_timeout("2.5")
        2.5
        >>> _positive_timeout("0")
        Traceback (most recent call last):
        ...
        argparse.ArgumentTypeError: timeout must be finite and positive
    """
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("timeout must be finite and positive")
    return number


def _parse_request(args: argparse.Namespace) -> _Request:
    """Check the parsed command line and the manifest it names.

    Args:
        args: The parsed command-line arguments.

    Returns:
        The checked request.

    Raises:
        OSError: If the cwd or manifest cannot be read.
        TypeError: If the manifest has the wrong JSON type.
        ValueError: If the platform is not POSIX, the cwd is not a directory,
            the manifest is invalid, no command is given, or a report path
            repeats or already exists.
    """
    require(os.name == "posix", "timed recording requires POSIX process groups")

    cwd = Path(args.cwd).resolve(strict=True)
    require(cwd.is_dir(), "cwd must be a directory")
    manifest, inputs = _load_manifest(Path(args.manifest), cwd)

    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    require(bool(command), "supply an executable and arguments after --")

    return _Request(
        cwd=cwd,
        manifest=manifest,
        inputs=inputs,
        reports=_fresh_reports(cwd, args.report),
        output=Path(args.output).resolve(),
        timeout=args.timeout,
        tool_version=args.tool_version,
        command=command,
    )


def _load_manifest(path: Path, cwd: Path) -> tuple[Json, list[Path]]:
    """Load the input manifest and resolve its files.

    Args:
        path: The manifest file.
        cwd: The directory manifest entries resolve from.

    Returns:
        The manifest as supplied, and its files as absolute paths.

    Raises:
        OSError: If the manifest cannot be read.
        TypeError: If the manifest is not an object or its files are not a
            list.
        ValueError: If the manifest is not valid JSON, its files are empty,
            invalid, or resolve to the same path, or its settings are not an
            object.
    """
    manifest = json_object(load_json(path), "manifest")
    names = unique_strings(manifest.get("files"), "manifest files")
    require(bool(names), "manifest files must not be empty")
    require(
        isinstance(manifest.get("settings", {}), dict),
        "manifest settings must be an object",
    )

    inputs = [resolve(cwd, name) for name in names]
    require(
        len(set(inputs)) == len(inputs), "manifest contains duplicate resolved paths"
    )
    return manifest, inputs


def _fresh_reports(cwd: Path, names: list[str]) -> list[Path]:
    """Resolve the report paths, which the command must create.

    Args:
        cwd: The directory report paths resolve from.
        names: The --report arguments.

    Returns:
        The report paths as absolute paths.

    Raises:
        ValueError: If two names resolve to the same path or a report already
            exists, so a stale report could be archived as new evidence.

    Example:
        >>> [p.as_posix() for p in _fresh_reports(Path("/nonexistent"), ["r.json"])]
        ['/nonexistent/r.json']
    """
    reports = [resolve(cwd, name) for name in names]
    require(len(set(reports)) == len(reports), "duplicate report paths")
    require(
        not any(report.exists() for report in reports),
        "report paths must be fresh; choose a new prover output location",
    )
    return reports


def _record(request: _Request) -> int:
    """Run the command, archive its evidence, and write run.json.

    Args:
        request: The checked recording request.

    Returns:
        The exit status described in main.

    Raises:
        OSError: If an input cannot be hashed before the run, or the output
            directory or its logs cannot be created.
    """
    before = {str(path): digest(path) for path in request.inputs}
    request.output.mkdir(parents=True, exist_ok=False)

    started, timer = time.time(), time.monotonic()
    execution = _execute(request)
    finished, elapsed = time.time(), time.monotonic() - timer

    after, input_errors = _fingerprint_after(request.inputs)
    evidence, archive_errors = _archive_evidence(request.output, request.reports)

    run: RunRecord = {
        "schema_version": 1,
        "command": request.command,
        "cwd": str(request.cwd),
        "timeout_seconds": request.timeout,
        "tool_version": request.tool_version,
        "manifest": request.manifest,
        "inputs_before": before,
        "inputs_after": after,
        "inputs_unchanged": before == after,
        "started_at": started,
        "finished_at": finished,
        "elapsed_seconds": elapsed,
        "status": execution.status,
        "exit_code": execution.exit_code,
        "errors": [*execution.errors, *input_errors, *archive_errors],
        "evidence": evidence,
    }
    write_json(request.output / "run.json", run)

    print(
        f"{request.output / 'run.json'}\nsha256={digest(request.output / 'run.json')}\n"
        f"execution={run['status']} exit_code={run['exit_code']} (proof outcome not inferred)"
    )
    return _exit_status(run)


def _execute(request: _Request) -> _Execution:
    """Run the command in its own session, logging stdout and stderr.

    Args:
        request: The checked recording request.

    Returns:
        The execution outcome; a failed launch is reported, not raised.

    Raises:
        OSError: If stdout.log or stderr.log cannot be created in the output
            directory.
    """
    with (
        (request.output / "stdout.log").open("xb") as stdout,
        (request.output / "stderr.log").open("xb") as stderr,
    ):
        try:
            process = subprocess.Popen(
                request.command,
                cwd=request.cwd,
                stdout=stdout,
                stderr=stderr,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            return _Execution("launch_error", None, [str(exc)])

        try:
            status = _wait_status(process, request.timeout)
        finally:
            _kill_remaining_workers(process)

    return _Execution(status, process.returncode, [])


def _wait_status(process: subprocess.Popen[bytes], timeout: float) -> str:
    """Wait for the command to exit.

    Args:
        process: The running command.
        timeout: The wall-clock limit in seconds.

    Returns:
        "completed" if it exited, "timeout" if the limit passed first, or
        "interrupted" if the recorder received Ctrl-C.
    """
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return "timeout"
    except KeyboardInterrupt:
        return "interrupted"

    return "completed"


def _kill_remaining_workers(process: subprocess.Popen[bytes]) -> None:
    """Kill the command's whole process group and reap the command.

    A synchronous prover command must not leave workers writing evidence
    after the recording ends.

    Args:
        process: A command started in its own session.
    """
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)

    process.wait()


def _attempt(action: Callable[[], str]) -> _Attempt:
    """Run a file operation, capturing its OSError.

    Args:
        action: An operation that returns a hash.

    Returns:
        The hash, or the error the operation raised.

    Example:
        >>> _attempt(lambda: "0a1b")
        _Attempt(sha256='0a1b', error=None)
        >>> _attempt(lambda: digest("/nonexistent/input.sv")).sha256 is None
        True
    """
    try:
        return _Attempt(action(), None)
    except OSError as exc:
        return _Attempt(None, exc)


def _fingerprint_after(
    paths: list[Path],
) -> tuple[dict[str, str | None], list[str]]:
    """Hash the inputs again after the run.

    Args:
        paths: The manifest files as absolute paths.

    Returns:
        Each file's SHA-256 keyed by path, None for an unreadable file, and
        one error per unreadable file.
    """
    attempts = {path: _attempt(partial(digest, path)) for path in paths}

    hashes = {str(path): attempt.sha256 for path, attempt in attempts.items()}
    errors = [
        f"input unavailable after run: {path}: {attempt.error}"
        for path, attempt in attempts.items()
        if attempt.error is not None
    ]
    return hashes, errors


def _copy_and_digest(source: Path, destination: Path) -> str:
    """Copy a file and hash the copy.

    Args:
        source: The file to copy.
        destination: The new file's path.

    Returns:
        The SHA-256 of the copy.

    Raises:
        OSError: If the copy or hash fails.
    """
    shutil.copyfile(source, destination)
    return digest(destination)


def _archive_evidence(
    output: Path, reports: list[Path]
) -> tuple[dict[str, str], list[str]]:
    """Hash the logs and archive the reports into the output directory.

    Reports are copied to reports/NNN-<name>, numbered in --report order.

    Args:
        output: The output directory holding stdout.log and stderr.log.
        reports: The report files to archive.

    Returns:
        The SHA-256 of each log and archived report, keyed by path relative
        to output, and one error per report that could not be archived.

    Raises:
        OSError: If a log cannot be read or the reports directory cannot be
            created.
    """
    logs = {name: digest(output / name) for name in ("stdout.log", "stderr.log")}
    if reports:
        (output / "reports").mkdir()

    names = {
        report: f"reports/{index:03d}-{report.name}"
        for index, report in enumerate(reports)
    }
    attempts = {
        report: _attempt(partial(_copy_and_digest, report, output / name))
        for report, name in names.items()
    }

    archived = {
        names[report]: attempt.sha256
        for report, attempt in attempts.items()
        if attempt.sha256 is not None
    }
    errors = [
        f"could not archive report {report}: {attempt.error}"
        for report, attempt in attempts.items()
        if attempt.error is not None
    ]
    return logs | archived, errors


def _exit_status(run: RunRecord) -> int:
    """Map a run record to the recorder's exit status.

    Args:
        run: The run record written to run.json.

    Returns:
        124 on timeout, 130 on interruption, 0 for a completed zero-exit run
        with unchanged inputs and no errors, and 1 otherwise.
    """
    if run["status"] == "timeout":
        return 124
    if run["status"] == "interrupted":
        return 130

    succeeded = (
        run["status"] == "completed"
        and run["exit_code"] == 0
        and run["inputs_unchanged"]
        and not run["errors"]
    )
    return 0 if succeeded else 1


if __name__ == "__main__":
    sys.exit(main())
