"""Assemble a batch for run_check.sh and split what it prints into one text per job.

Nothing here decides a verdict: run_check.sh numbers the jobs itself, and each text returned
by `split_output` carries the `CHECK <N> <setup> ...` line that the driver printed for it.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

RUN_CHECK = "harness/proof-check/run_check.sh"
JOBS = "jobs"
CHECK_PREFIX = "CHECK "
FIRST_JOB = 1


@dataclass(frozen=True)
class Job:
    """One certificate to check.

    Attributes:
        setup: The benchmark setup script, a path in the benchmark tree.
        certificate: The local directory with certificate.tcl and its observer files.
        settings: NAME=VALUE settings of the setup script.
    """

    setup: str
    certificate: Path
    settings: tuple[str, ...] = ()


def write_batch(jobs: Sequence[Job], directory: Path) -> None:
    """Write the batch directory that run_check.sh ships.

    Args:
        jobs: The jobs, in the order of their numbers.
        directory: A directory to create; it gets the file `jobs` and a copy of each job's
            certificate directory, named by the job's number.

    Raises:
        FileExistsError: If the directory exists.

    Example:
        Two jobs give `jobs` with two lines and the directories `1` and `2`.
    """
    directory.mkdir(parents=True)
    lines = [" ".join([job.setup, *job.settings]) for job in jobs]
    (directory / JOBS).write_text("".join(f"{line}\n" for line in lines))
    for number, job in enumerate(jobs, FIRST_JOB):
        shutil.copytree(job.certificate, directory / str(number))


def split_output(printed: str, count: int) -> list[str]:
    """Split the output of run_check.sh into one text per job.

    Args:
        printed: Everything run_check.sh printed.
        count: The number of jobs in the batch.

    Returns:
        For each job, the lines printed before the first `CHECK` line (the tree, the work
        directory, any error) followed by the job's own section. A job the driver printed
        nothing for gets the leading lines only, so its text has no verdict.

    Example:
        `"TREE t\\nCHECK 1 s\\nVERDICT PASS\\nCHECK 2 s\\nVERDICT FAIL x\\n"` with count 2
        gives `["TREE t\\nCHECK 1 s\\nVERDICT PASS\\n", "TREE t\\nCHECK 2 s\\nVERDICT FAIL x\\n"]`.
    """
    leading: list[str] = []
    sections: dict[str, list[str]] = {}
    current = leading
    for line in printed.splitlines(keepends=True):
        if line.startswith(CHECK_PREFIX):
            current = sections.setdefault(line.split()[1], [])
        current.append(line)

    return [
        "".join(leading + sections.get(str(number), []))
        for number in range(FIRST_JOB, FIRST_JOB + count)
    ]


def run_batch(host: str, tree: str, jobs: Sequence[Job], repo: Path) -> list[str]:
    """Check a batch of certificates with run_check.sh and wait for it.

    Args:
        host: The ssh host that runs Jasper; the jobs run there at the same time.
        tree: The git tree to ship.
        jobs: The certificates to check.
        repo: The repository root, which holds the tree and run_check.sh.

    Returns:
        One text per job, as `split_output` gives them.
    """
    with tempfile.TemporaryDirectory() as scratch:
        batch = Path(scratch) / "batch"
        write_batch(jobs, batch)
        done = subprocess.run(
            ["sh", RUN_CHECK, host, tree, str(batch)],
            cwd=repo,
            capture_output=True,
            check=False,
        )

    return split_output((done.stdout + done.stderr).decode(), len(jobs))
