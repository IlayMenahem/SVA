"""The orchestrator's isolation settings and certificate checks (no agents, no hosts)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import orchestrate as orch

SETUP = "harness/proof-check/setup_lrgmin.tcl"
NEXT_PID = 4242
BENCH = "CHECK_BENCH=data/custom/lrgmin-hard/ex15_ebmc.sv"
RUN_JSON = {
    "dataset": "toy",
    "prompt": "Prove <Task name> on <Host>.",
    "hosts": ["agent-host"],
    "remote_root": "~/toy_run",
    "tasks": {
        "ex15": {"benchmarks": {"ex15": {"setup": SETUP, "settings": [BENCH]}}},
        "ex3": {},
    },
    "check": {"tree": "lrgmin-hard", "host": "check-host"},
}


class OrchestrateTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        work = mock.patch.object(orch, "WORK_ROOT", self.root / "work")
        work.start()
        self.addCleanup(work.stop)

    def load(self, raw: dict[str, object] | None = None) -> orch.Run:
        run_dir = self.root / "results" / "toy-run"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run.json").write_text(json.dumps(raw or RUN_JSON))

        return orch.load_run(run_dir)

    def test_agents_work_outside_the_run_directory(self) -> None:
        run = self.load()
        ag = orch.agent(run, "ex15")

        self.assertEqual(ag.cwd, self.root / "work" / "toy-run" / "tasks" / "ex15")
        self.assertNotIn(run.dir, ag.cwd.parents)

    def test_settings_hide_the_repository_and_the_other_agents(self) -> None:
        run = self.load()
        settings = orch.agent_settings(run, "ex15")
        hidden = settings["sandbox"]["filesystem"]["denyRead"]

        self.assertIn(str(orch.REPO), hidden)
        self.assertIn(str(orch.agent(run, "ex3").cwd), hidden)
        self.assertNotIn(str(orch.agent(run, "ex15").cwd), hidden)
        self.assertFalse(settings["sandbox"]["allowUnsandboxedCommands"])
        self.assertEqual(settings["sandbox"]["excludedCommands"], ["jgu", "jgu *"])
        self.assertIn(f"Edit(/{orch.REPO}/**)", settings["permissions"]["deny"])

    def test_a_task_agent_is_confined_and_the_suite_agent_is_not(self) -> None:
        run = self.load()
        task_command = orch.build_cmd(run, orch.agent(run, "ex15"), "sid", None)
        suite_command = orch.build_cmd(run, orch.agent(run, orch.SUITE), "sid", None)

        self.assertIn("dontAsk", task_command)
        self.assertNotIn("--dangerously-skip-permissions", task_command)
        self.assertIn("--dangerously-skip-permissions", suite_command)

    def test_the_context_lists_what_to_certify(self) -> None:
        run = self.load()
        context = orch.render_context(run, run.tasks["ex15"])

        self.assertIn("certs/<benchmark>/certificate.tcl", context)
        self.assertIn("--env BENCHMARK=toy_run/benchmark", context)
        self.assertIn(f"`--env SETUP={SETUP}` `--env {BENCH}`", context)
        self.assertNotIn("Certificates", orch.render_context(run, run.tasks["ex3"]))

    def test_the_check_host_may_not_run_agents(self) -> None:
        raw = {**RUN_JSON, "check": {"tree": "lrgmin-hard", "host": "agent-host"}}

        with self.assertRaises(ValueError):
            self.load(raw)

    def test_benchmarks_need_a_check(self) -> None:
        raw = {key: value for key, value in RUN_JSON.items() if key != "check"}

        with self.assertRaises(ValueError):
            self.load(raw)

    def test_a_missing_certificate_fails_and_releases_the_suite(self) -> None:
        run = self.load()
        records: orch.Records = {
            "ex15": {"status": "done", "launches": 1, "checks": {"ex15": None}},
            "ex3": {"status": "done", "launches": 1, "checks": {}},
        }
        state = {"check_tree": "0" * 40}

        self.assertNotIn(orch.SUITE, orch.activate(run, ["ex15", "ex3"], records))
        with mock.patch.object(orch, "log"):
            self.assertFalse(orch.advance_checks(run, state, records))

        self.assertEqual(records["ex15"]["checks"], {"ex15": orch.NO_CERTIFICATE})
        self.assertEqual(
            orch.check_file(run, "ex15", "ex15").read_text(),
            orch.NO_CERTIFICATE + "\n",
        )
        self.assertIn(orch.SUITE, orch.activate(run, ["ex15", "ex3"], records))

    def ended_batch(self, run: orch.Run, printed: str) -> dict[str, object]:
        """The state of a run whose batch with the one job ex15/ex15 has ended."""
        (run.dir / orch.CHECK_BATCH_OUTPUT).write_text(printed)
        certificate = orch.certificate_dir(run, "ex15", "ex15") / orch.CERTIFICATE
        certificate.parent.mkdir(parents=True)
        certificate.write_text("")

        return {
            "check_tree": "0" * 40,
            "check": {"jobs": [["ex15", "ex15"]], "pid": NEXT_PID},
        }

    def test_an_ended_batch_records_each_verdict(self) -> None:
        run = self.load()
        records: orch.Records = {"ex15": {"status": "done", "checks": {"ex15": None}}}
        state = self.ended_batch(
            run, "TREE t\nCHECK 1 s\nVERDICT PASS\nNODE a proven\n"
        )

        with mock.patch.object(orch, "log"), mock.patch.object(orch, "alive") as alive:
            alive.return_value = False
            self.assertFalse(orch.advance_checks(run, state, records))

        self.assertEqual(records["ex15"]["checks"], {"ex15": "VERDICT PASS"})
        self.assertEqual(
            orch.check_file(run, "ex15", "ex15").read_text(),
            "TREE t\nCHECK 1 s\nVERDICT PASS\nNODE a proven\n",
        )

    def test_a_check_without_a_verdict_is_started_again(self) -> None:
        run = self.load()
        records: orch.Records = {"ex15": {"status": "done", "checks": {"ex15": None}}}
        state = self.ended_batch(run, "ssh: connection reset\n")

        with (
            mock.patch.object(orch, "log"),
            mock.patch.object(orch, "alive") as alive,
            mock.patch.object(orch, "start_checks") as start_checks,
        ):
            alive.return_value = False
            start_checks.return_value = NEXT_PID
            self.assertTrue(orch.advance_checks(run, state, records))

        self.assertEqual(records["ex15"]["checks"], {"ex15": None})
        self.assertEqual(state["check"], {"jobs": [("ex15", "ex15")], "pid": NEXT_PID})

    def test_collect_copies_the_work_directory_into_the_run(self) -> None:
        run = self.load()
        ag = orch.agent(run, "ex15")
        (ag.cwd / "certs" / "ex15").mkdir(parents=True)
        (ag.cwd / "certs" / "ex15" / "certificate.tcl").write_text("x\n")
        (ag.cwd / "link").symlink_to("/nonexistent")

        orch.collect(run, ag)

        copied = run.dir / "tasks" / "ex15"
        self.assertEqual((copied / "certs/ex15/certificate.tcl").read_text(), "x\n")
        self.assertTrue((copied / "link").is_symlink())


if __name__ == "__main__":
    unittest.main()
