"""Splitting, grouping and command-rewriting logic of kind_sweep.py."""

import json
import unittest
from pathlib import Path

from support import KIND_TCL, TempDirTest
from support import kind_sweep as ks

RECORDED = [
    "/usr/bin/python3.12",
    "/x/jasper-utils/bin/jgu",
    "run",
    "--host",
    "vlsi",
    "--root",
    "llm_hard_1025/ex15",
    "--run",
    "replay-001",
    "--tcl",
    "formal/replay.tcl",
    "--sync",
    "bench",
    "--sync",
    "formal",
    "--timeout",
    "1200",
    "--jobs",
    "5",
    "--jg",
    "jg",
    "--env",
    "N=16",
    "--env",
    "LIMIT=900",
    "--out",
    "jgu-runs/replay-001",
]


def result(node: str, assumed: list[str], toggles: list[str], k: int | None) -> dict:
    return {
        "node": node,
        "toggles": toggles,
        "assumed": assumed,
        "k": k,
        "source": "measured",
        "checks": [],
    }


def full_results(node: str, toggles: list[str], k: int = 1) -> list[dict]:
    return [result(node, list(s), toggles, k) for s in ks.all_subsets(toggles)]


LEDGER = {
    "obligations": [
        {"id": "t", "dependencies": ["a", "d_1", "d_2"]},
        {"id": "a", "dependencies": []},
        {"id": "cov", "dependencies": []},
    ],
    "replay": {"covers": ["cov"]},
}
INSTANCE = ks.Instance("x", "task", "ledger.json", (), (("d_k", r"^d_\d+$"),))


class Toggles(unittest.TestCase):
    def test_groups_merge_matching_dependencies(self) -> None:
        self.assertEqual(
            ks.toggles_of(["d_2", "s", "d_10"], {"d_k": r"^d_\d+$"}), ["d_k", "s"]
        )

    def test_without_groups_every_dependency_is_a_toggle(self) -> None:
        self.assertEqual(ks.toggles_of(["b", "a"], {}), ["a", "b"])

    def test_subsets_are_complete_and_ordered_by_size(self) -> None:
        subsets = ks.all_subsets(["b", "a", "c"])
        self.assertEqual(len(subsets), 8)
        self.assertEqual(subsets[0], ())
        self.assertEqual([len(s) for s in subsets], sorted(len(s) for s in subsets))
        self.assertEqual(ks.all_subsets([]), [()])


class Commands(unittest.TestCase):
    def test_parse_replay(self) -> None:
        replay = ks.parse_replay(RECORDED)
        self.assertEqual(replay.tcl, "formal/replay.tcl")
        self.assertEqual(replay.sync, ("bench", "formal"))
        self.assertEqual(replay.env, (("N", "16"), ("LIMIT", "900")))

    def test_instance_env_overrides_the_recorded_env(self) -> None:
        merged = ks.merge_env((("N", "16"), ("LIMIT", "900")), (("N", "4"),))
        self.assertEqual(merged, (("N", "4"), ("LIMIT", "900")))

    def test_kind_env_leaves_out_unset_values(self) -> None:
        env = dict(ks.kind_env(ks.SweepSettings(), {}))
        self.assertEqual(env, {"KIND_KMAX": "10", "KIND_LIMIT_S": "60"})

    def test_kind_env_forwards_groups_and_restrictions(self) -> None:
        settings = ks.SweepSettings(
            5, 30, ks.Restriction(nodes=("t",), assumed=(), k_list=(7, 8))
        )
        env = dict(ks.kind_env(settings, {"d_k": r"^d_\d+$"}))
        self.assertEqual(env["KIND_GROUPS"], r"d_k=^d_\d+$")
        self.assertEqual(env["KIND_K_LIST"], "7 8")
        self.assertEqual(env["KIND_NODES"], "t")
        self.assertEqual(env["KIND_ASSUMED"], "none")
        self.assertEqual(env["KIND_KMAX"], "5")

    def test_sweep_command_rewrites_the_recorded_run(self) -> None:
        command = ks.sweep_command(
            python="py",
            work=Path("/w"),
            replay=ks.parse_replay(RECORDED),
            host="vlsi-77",
            root="llm_hard_1025_kind/ex15",
            run="kind-ex15-1",
            env=(("N", "4"),),
            timeout_s=999,
            jobs=2,
            out=Path("/w/o"),
        )
        self.assertEqual(command[:3], ["py", "/w/jasper-utils/bin/jgu", "run"])
        flags = " ".join(command)
        self.assertIn(
            "--host vlsi-77 --root llm_hard_1025_kind/ex15 --run kind-ex15-1", flags
        )
        self.assertIn("--sync bench --sync formal", flags)
        self.assertIn("--timeout 999 --jobs 2", flags)
        self.assertIn("--env N=4", flags)
        self.assertTrue(command[-2:] == ["--out", "/w/o"])
        self.assertNotIn("vlsi ", flags.replace("vlsi-77", ""))

    def test_restriction_from_arguments(self) -> None:
        args = ks.parse_arguments(
            ["--node", "a,b", "--assumed", "none", "--k-list", "7 8"]
        )
        restriction = ks.restriction_from(args)
        self.assertEqual(restriction, ks.Restriction(("a", "b"), (), (7, 8)))
        self.assertTrue(restriction.active)
        self.assertFalse(ks.restriction_from(ks.parse_arguments([])).active)


class Splitting(unittest.TestCase):
    def results(self) -> list[dict]:
        return full_results("t", ["a", "d_k"], 2) + full_results("a", [], 1)

    def test_complete_results_are_split_and_sorted(self) -> None:
        document = ks.split_results(
            INSTANCE, LEDGER, self.results()[::-1], 10, complete=True
        )
        self.assertEqual(document["instance"], "x")
        entries = document["results"]
        self.assertEqual(len(entries), 5)
        self.assertEqual(entries[0]["node"], "t")
        self.assertEqual(
            list(entries[0]), ["node", "toggles", "assumed", "k", "source", "checks"]
        )

    def test_covers_listed_as_obligations_are_not_nodes(self) -> None:
        self.assertEqual(list(ks.ledger_dependencies(LEDGER)), ["t", "a"])

    def test_foreign_nodes_are_dropped(self) -> None:
        extra = full_results("other", [], 1)
        document = ks.split_results(
            INSTANCE, LEDGER, self.results() + extra, 10, complete=True
        )
        self.assertEqual({r["node"] for r in document["results"]}, {"t", "a"})

    def test_missing_subset_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "t: 3 results, expected 4"):
            ks.split_results(INSTANCE, LEDGER, self.results()[1:], 10, complete=True)

    def test_missing_node_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "a: 0 results"):
            ks.split_results(
                INSTANCE, LEDGER, full_results("t", ["a", "d_k"]), 10, complete=True
            )

    def test_wrong_toggles_are_an_error(self) -> None:
        wrong = full_results("t", ["a", "d_1", "d_2"]) + full_results("a", [])
        with self.assertRaisesRegex(ValueError, "toggles differ"):
            ks.split_results(INSTANCE, LEDGER, wrong, 10, complete=True)

    def test_partial_results_pass_when_not_complete(self) -> None:
        document = ks.split_results(
            INSTANCE, LEDGER, self.results()[:2], 10, complete=False
        )
        self.assertEqual(len(document["results"]), 2)

    def test_monotonicity(self) -> None:
        good = full_results("t", ["a", "b"], 1)
        self.assertEqual(ks.monotonicity_violations(good), [])
        bad = [
            result("t", [], ["a"], 2),
            result("t", ["a"], ["a"], 3),
        ]
        self.assertEqual(len(ks.monotonicity_violations(bad)), 1)
        null_ok = [result("t", [], ["a"], None), result("t", ["a"], ["a"], 4)]
        self.assertEqual(ks.monotonicity_violations(null_ok), [])
        null_bad = [result("t", [], ["a"], 2), result("t", ["a"], ["a"], None)]
        self.assertEqual(len(ks.monotonicity_violations(null_bad)), 1)


class Workspace(TempDirTest):
    def test_work_dir_gets_the_overlay_appended(self) -> None:
        task = self.tmp / "task"
        (task / "jasper-utils" / "tcl").mkdir(parents=True)
        (task / "jasper-utils" / "tcl" / "jglib.tcl").write_text("# lib\n")
        (task / "formal").mkdir()
        (task / "formal" / "a.tcl").write_text("x")
        ks.prepare_work_dir(task, self.tmp / "work")
        jglib = (self.tmp / "work" / "jasper-utils" / "tcl" / "jglib.tcl").read_text()
        self.assertTrue(jglib.startswith("# lib\n"))
        self.assertTrue(jglib.endswith(KIND_TCL.read_text()))
        self.assertTrue((self.tmp / "work" / "formal" / "a.tcl").exists())
        self.assertEqual(
            (task / "jasper-utils" / "tcl" / "jglib.tcl").read_text(), "# lib\n"
        )

    def test_minsup_mode_appends_both_overlays_in_order(self) -> None:
        task = self.tmp / "task"
        (task / "jasper-utils" / "tcl").mkdir(parents=True)
        (task / "jasper-utils" / "tcl" / "jglib.tcl").write_text("# lib\n")
        ks.prepare_work_dir(task, self.tmp / "work", ks.MINSUP_MODE.overlays)
        jglib = (self.tmp / "work" / "jasper-utils" / "tcl" / "jglib.tcl").read_text()
        kind_at = jglib.index(KIND_TCL.read_text())
        self.assertGreater(jglib.index(ks.MINSUP_OVERLAY.read_text()), kind_at)

    def test_minsup_results_are_read_from_their_own_file(self) -> None:
        self.write("out/minsup-results.json", json.dumps({"results": [{"node": "t"}]}))
        self.assertEqual(ks.load_unit_results(self.tmp), [])
        self.assertEqual(
            ks.load_unit_results(self.tmp, ks.MINSUP_MODE.result_file), [{"node": "t"}]
        )

    def test_pushed_dirs_are_found_in_scripts(self) -> None:
        self.write("formal/common.tcl", "analyze $::env(JGU_ROOT)/bench/f.sv\n")
        self.write("formal/dag.tcl", "puts hi\n")
        self.assertEqual(ks.pushed_dirs(self.tmp / "formal"), ["bench"])

    def test_unit_results_are_read_from_out(self) -> None:
        self.assertEqual(ks.load_unit_results(self.tmp), [])
        self.write("out/kind-results.json", json.dumps({"results": [{"node": "t"}]}))
        self.assertEqual(ks.load_unit_results(self.tmp), [{"node": "t"}])

    def test_units_group_instances_that_share_a_replay_run(self) -> None:
        for name in ("a", "b", "c"):
            run = self.tmp / "tasks" / "t" / "proof-runs" / "r" / "run.json"
            run.parent.mkdir(parents=True, exist_ok=True)
            run.write_text("{}")
            self.write(
                f"tasks/t/{name}.json",
                json.dumps(
                    {"obligations": [], "replay": {"run": "proof-runs/r/run.json"}}
                ),
            )
        instances = [
            ks.Instance("a", "t", "tasks/t/a.json"),
            ks.Instance("b", "t", "tasks/t/b.json"),
            ks.Instance("c", "t", "tasks/t/c.json", (("N", "4"),)),
        ]
        units, ledgers = ks.build_units(self.tmp, instances)
        self.assertEqual(sorted(u.name for u in units), ["a+b", "c"])
        self.assertEqual(set(ledgers), {"a", "b", "c"})

    def test_heavy_instances_run_last(self) -> None:
        run = self.tmp / "tasks" / "t" / "proof-runs" / "r" / "run.json"
        run.parent.mkdir(parents=True)
        run.write_text("{}")
        self.write(
            "tasks/t/l.json",
            json.dumps({"obligations": [], "replay": {"run": "proof-runs/r/run.json"}}),
        )
        instances = [
            ks.Instance("fifo_ref-64", "t", "tasks/t/l.json"),
            ks.Instance("ex15", "t", "tasks/t/l.json", (("N", "1"),)),
        ]
        units, _ = ks.build_units(self.tmp, instances)
        self.assertEqual([u.name for u in units], ["ex15", "fifo_ref-64"])


class RealInstances(unittest.TestCase):
    @unittest.skipUnless(ks.INSTANCES.exists(), "instances.json missing")
    def test_every_instance_resolves_to_a_recorded_command(self) -> None:
        run_dir, instances = ks.load_instances(ks.INSTANCES)
        if not run_dir.exists():
            self.skipTest("run directory missing")
        units, ledgers = ks.build_units(run_dir, instances)
        self.assertEqual(len(instances), 31)
        self.assertEqual(len(units), 27)
        for unit in units:
            replay = ks.parse_replay(json.loads(unit.run_json.read_text())["command"])
            self.assertTrue(replay.tcl.startswith("formal/"))
        for instance in instances:
            deps = ks.ledger_dependencies(ledgers[instance.id])
            self.assertTrue(deps)


def support(node: str, supports: list[list[str]], statuses: list[str]) -> dict:
    return {
        "node": node,
        "candidates": ["a"],
        "declared": [],
        "supports": supports,
        "checks": [{"assumed": [], "status": s, "time_s": 0.1} for s in statuses],
    }


class SupportDocuments(unittest.TestCase):
    INSTANCE = ks.Instance(id="i", task="task", ledger="l.json")

    def test_results_are_split_in_ledger_order_without_covers(self) -> None:
        results = [
            support("a", [[]], ["pass"]),
            support("other", [[]], ["pass"]),
            support("t", [["a"]], ["pass", "cex"]),
            support("d_2", [[]], ["pass"]),
            support("d_1", [[]], ["pass"]),
        ]
        document = ks.split_supports(self.INSTANCE, LEDGER, results, 60, complete=True)
        self.assertEqual([r["node"] for r in document["results"]], ["t", "a"])
        self.assertEqual((document["instance"], document["limit_s"]), ("i", 60))

    def test_missing_or_repeated_nodes_fail_a_complete_split(self) -> None:
        results = [support("t", [["a"]], ["pass"]), support("t", [["a"]], ["pass"])]
        with self.assertRaises(ValueError):
            ks.split_supports(self.INSTANCE, LEDGER, results, 60, complete=True)
        partial = ks.split_supports(self.INSTANCE, LEDGER, results, 60, complete=False)
        self.assertEqual(len(partial["results"]), 2)

    def test_gap_counts(self) -> None:
        entries = [
            support("t", [], ["unknown"]),
            support("a", [[]], ["pass", "cex"]),
        ]
        self.assertEqual(
            ks.count_support_gaps(entries),
            {"results": 2, "unsupported": 1, "checks": 3, "unknown": 1},
        )

    def test_minsup_mode_rejects_kind_only_options(self) -> None:
        with self.assertRaises(SystemExit):
            ks.parse_arguments(["--mode", "minsup", "--k-list", "1"])
        with self.assertRaises(SystemExit):
            ks.parse_arguments(["--mode", "minsup", "--assumed", "none"])
        self.assertEqual(ks.parse_arguments(["--mode", "minsup"]).mode, "minsup")


if __name__ == "__main__":
    unittest.main()
