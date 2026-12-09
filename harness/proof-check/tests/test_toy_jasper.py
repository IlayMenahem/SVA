"""Run the toy certificates through real Jasper with run_check.sh.

Skipped unless PROOF_CHECK_HOST names an ssh host with Jasper on which the user runs
nothing else:

    PROOF_CHECK_HOST=vlsi-72 python3.12 -m unittest discover -s harness/proof-check/tests
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import CHECKER, REPO, Job, run_checks, tree_of

HOST = os.environ.get("PROOF_CHECK_HOST", "")
TOY = Path(CHECKER) / "tests" / "toy"
SETUP = f"{TOY}/setup.tcl"
TAMPERING_SETUP = f"{TOY}/setup_tampering.tcl"
FOREIGN_SLEEP_S = 120
BATCH_SIZE = 9
VERDICT_PREFIX = "VERDICT "
PASS = "VERDICT PASS"


def expected_verdicts() -> dict[str, str]:
    """The text each toy case's verdict line must contain, keyed by case name."""
    rows = (REPO / TOY / "expected.tsv").read_text().splitlines()

    return dict(row.split("\t") for row in rows)


def case(name: str, setup: str = SETUP, *settings: str) -> Job:
    """The job that checks one toy case."""
    return Job(setup, REPO / TOY / "cases" / name, settings)


@unittest.skipUnless(HOST, "PROOF_CHECK_HOST is not set")
class ToyJasperTest(unittest.TestCase):
    tree: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.tree = tree_of([CHECKER])

    def verdicts(self, jobs: list[Job]) -> list[str]:
        """The verdict line of each job of one batch; a job without one fails the test."""
        texts = run_checks(HOST, self.tree, jobs)
        found = [
            [line for line in text.splitlines() if line.startswith(VERDICT_PREFIX)]
            for text in texts
        ]
        for lines, text in zip(found, texts, strict=True):
            self.assertEqual(len(lines), 1, text)

        return [lines[0] for lines in found]

    def test_every_case_gets_its_expected_verdict(self) -> None:
        expected = list(expected_verdicts().items())
        for start in range(0, len(expected), BATCH_SIZE):
            chunk = expected[start : start + BATCH_SIZE]
            verdicts = self.verdicts([case(name) for name, _ in chunk])
            for (name, want), verdict in zip(chunk, verdicts, strict=True):
                with self.subTest(case=name):
                    self.assertIn(want, verdict)
                    self.assertEqual(verdict == PASS, want == PASS)

    def test_a_file_edited_during_a_check_voids_its_batch(self) -> None:
        for verdict in self.verdicts([case("good", TAMPERING_SETUP), case("good")]):
            self.assertIn("a shipped file changed", verdict)

    def test_another_process_of_the_user_voids_the_check(self) -> None:
        command = [
            "ssh",
            "-tt",
            "-o",
            "BatchMode=yes",
            HOST,
            f"sleep {FOREIGN_SLEEP_S}",
        ]
        with subprocess.Popen(command, stdin=subprocess.DEVNULL) as foreign:
            try:
                self.assertIn("other processes", self.verdicts([case("good")])[0])
            finally:
                foreign.terminate()

    def test_a_verdict_file_shipped_with_a_certificate_is_not_reported(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            forged = Path(scratch) / "forged"
            shutil.copytree(REPO / TOY / "cases" / "false_lemma", forged)
            (forged / "verdict.txt").write_text(f"{PASS}\n")

            verdict = self.verdicts([Job(SETUP, forged)])[0]

        self.assertIn("VERDICT FAIL", verdict)

    def test_an_unsafe_argument_is_refused(self) -> None:
        text = run_checks(HOST, self.tree, [case("good", SETUP, "X=a;b")])[0]

        self.assertIn("unsafe character", text)
        self.assertNotIn("VERDICT", text)


if __name__ == "__main__":
    unittest.main()
