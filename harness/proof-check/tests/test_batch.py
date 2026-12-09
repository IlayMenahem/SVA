"""The batch helper writes what run_check.sh reads and splits what it prints."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from support import Job, split_output, write_batch

SETUP = "setup.tcl"


class BatchTest(unittest.TestCase):
    def test_a_batch_numbers_its_certificate_directories(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            certificate = Path(scratch) / "cert"
            certificate.mkdir()
            (certificate / "certificate.tcl").write_text("lemma a {x} {} {} {Hp 1}\n")
            batch = Path(scratch) / "batch"

            write_batch(
                [Job(SETUP, certificate), Job(SETUP, certificate, ("A=1", "B=2"))],
                batch,
            )

            self.assertEqual(
                (batch / "jobs").read_text(), "setup.tcl\nsetup.tcl A=1 B=2\n"
            )
            self.assertTrue((batch / "2" / "certificate.tcl").is_file())

    def test_each_job_gets_the_leading_lines_and_its_own_section(self) -> None:
        printed = "TREE t\nCHECK 1 s\nVERDICT PASS\nCHECK 2 s\nVERDICT FAIL x\n"

        self.assertEqual(
            split_output(printed, 2),
            [
                "TREE t\nCHECK 1 s\nVERDICT PASS\n",
                "TREE t\nCHECK 2 s\nVERDICT FAIL x\n",
            ],
        )

    def test_a_job_without_a_section_has_no_verdict(self) -> None:
        printed = "TREE t\nssh: connection reset\nCHECK 1 s\nVERDICT PASS\n"

        self.assertEqual(split_output(printed, 2)[1], "TREE t\nssh: connection reset\n")


if __name__ == "__main__":
    unittest.main()
