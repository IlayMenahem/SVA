"""A certificate becomes the ledgers and the replay that the explorer's tools read."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import certificate_replay as cr

CERTIFICATE = """lemma base {a |-> {b, c} == 2'd0} {} {} {N 900}
lemma step {b |=> c} base {} {{Hp N} 60}
target top.check._assert_1 {step base} {} {N 900}
target top.check._assert_2 step {} {N 900}
witness top.reach {en} {Ht 60}
"""
IDS = {"top.check._assert_1": "target_one", "top.check._assert_2": "target_two"}


class CertificateReplayTest(unittest.TestCase):
    def test_proof_nodes_keep_parents_and_the_first_engine(self) -> None:
        nodes = cr.read_nodes(CERTIFICATE)

        self.assertEqual([node.name for node in nodes][:2], ["base", "step"])
        self.assertEqual(nodes[0].expression, "a |-> {b, c} == 2'd0")
        self.assertEqual(
            (nodes[1].parents, nodes[1].engine, nodes[1].limit_s),
            (("base",), "Hp", "60"),
        )
        self.assertEqual(nodes[2].parents, ("step", "base"))
        self.assertEqual(len(nodes), 4)

    def test_a_node_with_an_abstraction_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "abstraction"):
            cr.read_nodes("lemma a {x} {} {stopat q} {Hp 60}\n")

    def test_the_replay_declares_every_lemma_before_the_first_node(self) -> None:
        script = cr.replay_script(
            cr.read_nodes(CERTIFICATE), "run/benchmark", "setup.tcl", ["A=1"], IDS
        )
        lines = script.splitlines()

        self.assertIn("source $benchmark/setup.tcl", lines)
        self.assertIn("set ::env(A) {1}", lines)
        self.assertLess(
            lines.index("jgu::lemma step {b |=> c}"),
            lines.index("jgu::prove_node base {} N 900 base"),
        )
        self.assertIn(
            "jgu::prove_node top.check._assert_1 {step base} N 900 target_one", lines
        )

    def test_each_target_gets_a_ledger_with_every_lemma(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch) / "task"

            paths = cr.write_task(
                out, CERTIFICATE, "run/benchmark", "setup.tcl", [], IDS, "host"
            )
            ledger = json.loads(paths[0].read_text())
            command = json.loads((out / cr.RUN_JSON).read_text())["command"]

        self.assertEqual(
            [path.name for path in paths],
            ["proof-ledger-target_one.json", "proof-ledger-target_two.json"],
        )
        self.assertEqual(ledger["target"], "target_one")
        self.assertEqual(
            [(o["id"], o["dependencies"]) for o in ledger["obligations"]],
            [("base", []), ("step", ["base"]), ("target_one", ["step", "base"])],
        )
        self.assertEqual(command[command.index("--tcl") + 1], cr.REPLAY_TCL)

    def test_ledger_only_accepts_abstractions_and_writes_no_replay(self) -> None:
        certificate = "lemma a {x} {} {stopat q} {Hp 60}\n" + CERTIFICATE
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch) / "task"

            paths = cr.write_task(
                out, certificate, "b", "s.tcl", [], IDS, "host", ledger_only=True
            )
            ledger = json.loads(paths[0].read_text())
            written = sorted(path.name for path in out.iterdir())

        self.assertEqual(
            written, ["proof-ledger-target_one.json", "proof-ledger-target_two.json"]
        )
        self.assertEqual(ledger["obligations"][0]["id"], "a")

    def test_an_unknown_target_is_refused(self) -> None:
        with (
            tempfile.TemporaryDirectory() as scratch,
            self.assertRaisesRegex(ValueError, "not targets"),
        ):
            cr.write_task(
                Path(scratch) / "task",
                CERTIFICATE,
                "b",
                "s.tcl",
                [],
                {"nope": "x"},
                "host",
            )


if __name__ == "__main__":
    unittest.main()
