"""Behavioral tests use synthetic commands, not formal-verification results."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from proof_io import digest
from validate_proof import validate

Json = dict[str, Any]


@unittest.skipUnless(os.name == "posix", "recorder requires POSIX")
class Helpers(unittest.TestCase):
    """Exercise record_run.py and validate_proof.py on synthetic runs in a temp directory."""

    def setUp(self) -> None:
        """Create a temporary project with one input file and its manifest."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

        self.source = self.root / "input.sv"
        self.source.write_text("original RTL snapshot\n")
        self.manifest = self.root / "inputs.json"
        self.manifest.write_text(json.dumps({"files": ["input.sv"]}))

        self.serial = 0

    def run_command(
        self,
        code: str = "print('synthetic result')",
        timeout: float = 5,
        extra: tuple[str, ...] = (),
        arguments: tuple[str, ...] = (),
        output: Path | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path]:
        """Record a Python snippet with record_run.py.

        Args:
            code: The Python source the recorded command runs.
            timeout: The recorder's --timeout in seconds.
            extra: Recorder flags placed before `--`, such as --report.
            arguments: Extra arguments passed to the snippet.
            output: The output directory; a fresh numbered one by default.

        Returns:
            The recorder's completed process and the output directory.
        """
        self.serial += 1
        folder = output or self.root / f"run-{self.serial}"
        command = [
            sys.executable,
            str(SCRIPTS / "record_run.py"),
            "--cwd",
            str(self.root),
            "--manifest",
            str(self.manifest),
            "--output",
            str(folder),
            "--timeout",
            str(timeout),
            "--tool-version",
            "synthetic test executable",
            *extra,
            "--",
            sys.executable,
            "-c",
            code,
            *arguments,
        ]
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=15, check=False
        )
        return result, folder

    def ledger(self) -> Json:
        """Build a two-obligation ledger without a replay.

        Returns:
            A ledger whose target depends on one helper.
        """
        return {
            "schema_version": 1,
            "target": "target",
            "premises": [],
            "transformations": [],
            "obligations": [node("helper"), node("target", ["helper"])],
        }

    def replayed_ledger(self, properties: list[Json]) -> Json:
        """Record a replay reporting the given properties and attach it to a ledger.

        Args:
            properties: The replayed property results the synthetic prover writes.

        Returns:
            The ledger from `ledger` with a replay entry citing the recorded results.
        """
        self.serial += 1
        results = f"results-{self.serial}.json"
        code = f"from pathlib import Path; Path({results!r}).write_text({json.dumps({'properties': properties})!r})"
        result, folder = self.run_command(code, extra=("--report", results))
        self.assertEqual(result.returncode, 0, result.stderr)

        run = json.loads((folder / "run.json").read_text())
        evidence = f"reports/000-{results}"
        return self.ledger() | {
            "replay": {
                "run": str(folder / "run.json"),
                "run_sha256": digest(folder / "run.json"),
                "proof_kind": "unbounded",
                "evidence": {
                    "file": evidence,
                    "sha256": run["evidence"][evidence],
                    "locator": "synthetic replay results",
                },
                "context_review": "synthetic replay fixture",
                "covers": ["cov"],
            }
        }

    def validate_ledger(self, ledger: Json) -> Json:
        """Write a ledger to disk and validate it.

        Args:
            ledger: The ledger to validate.

        Returns:
            The validator's result.
        """
        path = self.root / "ledger.json"
        path.write_text(json.dumps(ledger))
        return validate(path)

    def errors(self, ledger: Json) -> str:
        """Validate a ledger that must be rejected.

        Args:
            ledger: The ledger to validate.

        Returns:
            The validator's errors as one string, for substring assertions.
        """
        result = self.validate_ledger(ledger)
        self.assertFalse(result["accepted"])
        return str(result["errors"])

    def test_success_preserves_literal_arguments_and_does_not_infer_proof(
        self,
    ) -> None:
        """Arguments reach the command verbatim, without a shell, and no proof is claimed."""
        args = ("a b", "$(touch NEVER)", "`literal`", "x;y", "a\nb")
        result, folder = self.run_command(
            "import sys,json; print(json.dumps(sys.argv[1:]))", arguments=args
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((folder / "stdout.log").read_text()), list(args))

        run = json.loads((folder / "run.json").read_text())
        self.assertNotIn("proof_kind", run)
        self.assertNotIn("outcome", run)
        self.assertFalse((self.root / "NEVER").exists())

    def test_failure_timeout_and_launch_error(self) -> None:
        """A nonzero exit returns 1, a timeout 124, and a failed launch 1 (launch_error)."""
        result, folder = self.run_command("import sys; sys.exit(7)")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads((folder / "run.json").read_text())["exit_code"], 7)

        result, folder = self.run_command("import time; time.sleep(10)", timeout=0.1)
        self.assertEqual(result.returncode, 124)
        self.assertEqual(
            json.loads((folder / "run.json").read_text())["status"], "timeout"
        )

        launch = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "record_run.py"),
                "--cwd",
                str(self.root),
                "--manifest",
                str(self.manifest),
                "--output",
                str(self.root / "missing"),
                "--timeout",
                "1",
                "--",
                str(self.root / "nonexistent"),
            ],
            capture_output=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(launch.returncode, 1)
        self.assertEqual(
            json.loads((self.root / "missing/run.json").read_text())["status"],
            "launch_error",
        )

    def test_no_overwrite_and_changed_input(self) -> None:
        """Reusing an output directory returns 2; an input changed by the command returns 1."""
        result, folder = self.run_command()
        old = digest(folder / "run.json")
        result, _ = self.run_command(output=folder)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(digest(folder / "run.json"), old)

        result, folder = self.run_command(
            "from pathlib import Path; Path('input.sv').write_text('changed')"
        )
        self.assertEqual(result.returncode, 1)
        self.assertFalse(
            json.loads((folder / "run.json").read_text())["inputs_unchanged"]
        )

    def test_invalid_manifest_is_a_setup_error(self) -> None:
        """An empty or duplicate manifest returns 2 before any output is created."""
        for content in ('{"files": []}', '{"files": ["input.sv", "./input.sv"]}'):
            with self.subTest(content=content):
                self.manifest.write_text(content)
                result, folder = self.run_command()
                self.assertEqual(result.returncode, 2)
                self.assertFalse(folder.exists())

    def test_timeout_kills_child_workers(self) -> None:
        """A timeout kills the workers the command spawned, not only the command."""
        worker = "import time; from pathlib import Path; time.sleep(.6); Path('worker-survived').touch()"
        parent = (
            "import subprocess,sys,time; "
            f"subprocess.Popen([sys.executable, '-c', {worker!r}]); "
            "print('worker launched', flush=True); time.sleep(10)"
        )

        result, folder = self.run_command(parent, timeout=0.3)
        self.assertEqual(result.returncode, 124)
        self.assertIn("worker launched", (folder / "stdout.log").read_text())

        time.sleep(0.7)
        self.assertFalse((self.root / "worker-survived").exists())

    def test_reports_must_be_fresh_and_are_archived(self) -> None:
        """Reports are archived; an existing report returns 2 and a missing one 1."""
        result, folder = self.run_command(
            "from pathlib import Path; Path('result.txt').write_text('report')",
            extra=("--report", "result.txt"),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((folder / "reports/000-result.txt").read_text(), "report")

        result, _ = self.run_command(extra=("--report", "result.txt"))
        self.assertEqual(result.returncode, 2)

        result, folder = self.run_command(extra=("--report", "absent.txt"))
        self.assertEqual(result.returncode, 1)

    def test_validator_accepts_clean_replay_and_rejects_violations(self) -> None:
        """A clean replay is accepted; missing, unproven, or over-assuming results are not."""
        good = good_replay()
        result = self.validate_ledger(self.replayed_ledger(good))
        self.assertTrue(result["accepted"], result)
        self.assertEqual(result["formal_validity"], "not_certified")

        cases = {
            "undeclared assumptions": [
                good[0] | {"assumed": ["target"]},
                good[1],
                good[2],
            ],
            "replay status": [good[0] | {"status": "undetermined"}, good[1], good[2]],
            "not replayed: helper": [good[1], good[2]],
            "cover not replayed": good[:2],
            "cover status": [*good[:2], good[2] | {"status": "unreachable"}],
        }
        for message, properties in cases.items():
            with self.subTest(message=message):
                self.assertIn(message, self.errors(self.replayed_ledger(properties)))

        self.assertIn("missing or invalid replay entry", self.errors(self.ledger()))

    def test_validator_property_level_violations(self) -> None:
        """Malformed replay results are rejected with a message naming the problem."""
        good = good_replay()
        cases = {
            "replayed as cover": [good[0] | {"kind": "cover"}, good[1], good[2]],
            "missing text: engine": [good[0] | {"engine": ""}, good[1], good[2]],
            "duplicate entry in helper assumed": [
                good[0] | {"assumed": ["x", "x"]},
                good[1],
                good[2],
            ],
            "replayed as assert": [*good[:2], good[2] | {"kind": "assert"}],
            "duplicate replay property ID": [*good, good[0]],
        }

        for message, properties in cases.items():
            with self.subTest(message=message):
                self.assertIn(message, self.errors(self.replayed_ledger(properties)))

    def test_validator_dag_violations(self) -> None:
        """Cycles, unknown dependencies, and generated premises are rejected."""
        original = self.replayed_ledger(good_replay())

        cycle = copy.deepcopy(original)
        cycle["obligations"][0]["dependencies"] = ["target"]
        self.assertIn("cycle", self.errors(cycle))

        unknown = copy.deepcopy(original)
        unknown["obligations"][1]["dependencies"] = ["helper", "missing"]
        self.assertIn("unknown dependencies: ['missing']", self.errors(unknown))

        generated = copy.deepcopy(original)
        generated["premises"] = [
            {
                "id": "bad",
                "kind": "generated",
                "statement": "test",
                "source": "agent",
                "scope": "test",
            }
        ]
        self.assertIn("generated assumptions", self.errors(generated))

    def test_validator_transformation_obligations(self) -> None:
        """Each use of a transformation must depend on the transformation's obligations."""
        ledger = self.replayed_ledger(good_replay())
        transform = {
            "id": "cut",
            "kind": "cutpoint",
            "description": "synthetic interface relation",
            "applies_to": ["target"],
            "obligations": ["helper"],
        }
        ledger["transformations"] = [transform]
        self.assertTrue(self.validate_ledger(ledger)["accepted"])

        transform["obligations"] = []
        self.assertIn("lacks uses or obligations", self.errors(ledger))

        transform["obligations"] = ["helper"]
        ledger["obligations"][1]["dependencies"] = []
        self.assertIn("missing transformation dependencies", self.errors(ledger))

    def test_validator_allows_premises_and_ignores_unused_candidates(self) -> None:
        """Declared premises may be assumed; obligations outside the closure need no replay."""
        ledger = self.replayed_ledger(good_replay())
        ledger["premises"] = [
            {
                "id": "env",
                "kind": "supplied",
                "statement": "s",
                "source": "harness",
                "scope": "top",
            }
        ]
        ledger["obligations"][1]["premises"] = ["env"]
        ledger["obligations"].append(node("unused") | {"outcome": "failed"})
        self.assertTrue(self.validate_ledger(ledger)["accepted"])

        ledger["replay"] = self.replayed_ledger(
            [
                p | {"assumed": ["helper", "env"]} if p["id"] == "target" else p
                for p in good_replay()
            ]
        )["replay"]
        result = self.validate_ledger(ledger)
        self.assertTrue(result["accepted"], result)

    def test_validator_replay_record_integrity(self) -> None:
        """Missing covers, bounded proofs, altered results, and stale inputs are rejected."""
        ledger = self.replayed_ledger(good_replay())
        ledger["replay"]["covers"] = []
        self.assertIn("at least one", self.errors(ledger))

        ledger = self.replayed_ledger(good_replay())
        ledger["replay"]["proof_kind"] = "bounded"
        self.assertIn("proof_kind must be unbounded", self.errors(ledger))

        ledger = self.replayed_ledger(good_replay())
        replay = ledger["replay"]
        results = Path(replay["run"]).parent / replay["evidence"]["file"]
        results.write_text(results.read_text().replace("proven", "proven "))
        self.assertIn("evidence hash mismatch", self.errors(ledger))

        ledger = self.replayed_ledger(good_replay())
        self.source.write_text("changed")
        self.assertIn("stale input", self.errors(ledger))
        self.source.write_text("original RTL snapshot\n")

        ledger["replay"]["evidence"]["file"] = "../input.sv"
        self.assertIn("cited evidence hash mismatch", self.errors(ledger))

    def test_validator_rejects_tampered_run_record(self) -> None:
        """An edited run.json and evidence escaping the run directory are rejected."""
        ledger = self.replayed_ledger(good_replay())
        path = Path(ledger["replay"]["run"])
        run = json.loads(path.read_text())

        path.write_text(path.read_text() + "\n")
        self.assertIn("record hash mismatch", self.errors(ledger))

        path.write_text(
            json.dumps(run | {"evidence": run["evidence"] | {"../input.sv": "x"}})
        )
        ledger["replay"]["run_sha256"] = digest(path)
        self.assertIn("escaping evidence", self.errors(ledger))

    def test_validator_rejects_failed_replay_run(self) -> None:
        """A replay whose command exited nonzero is rejected."""
        _, folder = self.run_command(
            "from pathlib import Path; import sys; Path('r.json').write_text('[]'); sys.exit(3)",
            extra=("--report", "r.json"),
        )
        run = json.loads((folder / "run.json").read_text())

        ledger = self.replayed_ledger(good_replay())
        ledger["replay"].update(
            run=str(folder / "run.json"),
            run_sha256=digest(folder / "run.json"),
            evidence={
                "file": "reports/000-r.json",
                "sha256": run["evidence"]["reports/000-r.json"],
                "locator": "x",
            },
        )

        self.assertIn("successful completed", self.errors(ledger))

    def test_validator_cli_exit_codes(self) -> None:
        """The CLI exits 0 when accepted and 1, without a traceback, on invalid JSON."""
        path = self.root / "ledger.json"
        path.write_text(json.dumps(self.replayed_ledger(good_replay())))
        command = [sys.executable, str(SCRIPTS / "validate_proof.py"), str(path)]

        result = subprocess.run(
            command, capture_output=True, text=True, timeout=10, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(json.loads(result.stdout)["accepted"])

        for content in [
            "[]",
            '{"x":NaN}',
            "not json",
            '{"schema_version":1,"schema_version":1}',
        ]:
            with self.subTest(content=content):
                path.write_text(content)
                result = subprocess.run(
                    command, capture_output=True, text=True, timeout=10, check=False
                )
                self.assertEqual(result.returncode, 1)
                self.assertFalse(json.loads(result.stdout)["accepted"])
                self.assertNotIn("Traceback", result.stderr)

    def test_template_is_rejected_without_replay(self) -> None:
        """The bundled ledger template has no replay, so it is rejected."""
        template = SCRIPTS.parent / "assets/proof-ledger.json"
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "validate_proof.py"), str(template)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "missing or invalid replay entry", str(json.loads(result.stdout)["errors"])
        )


def node(name: str, deps: list[str] | None = None) -> Json:
    """Build an obligation entry.

    Args:
        name: The obligation's ID.
        deps: The IDs of obligations it may assume; none by default.

    Returns:
        The obligation, assuming no supplied premises.
    """
    return {
        "id": name,
        "statement": f"synthetic {name}",
        "scope": "test scope",
        "dependencies": deps or [],
        "premises": [],
    }


def good_replay() -> list[Json]:
    """Build replay results that prove the ledger fixture.

    Returns:
        Results proving helper, proving target assuming helper, and covering cov.
    """
    return [
        {
            "id": "helper",
            "kind": "assert",
            "status": "proven",
            "engine": "N",
            "assumed": [],
        },
        {
            "id": "target",
            "kind": "assert",
            "status": "proven",
            "engine": "Hp",
            "assumed": ["helper"],
        },
        {
            "id": "cov",
            "kind": "cover",
            "status": "covered",
            "engine": "Ht",
            "assumed": [],
        },
    ]


if __name__ == "__main__":
    unittest.main()
