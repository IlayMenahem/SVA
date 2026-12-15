"""Merge logic and page output of build_site.py."""

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

import build_site as bs

KMAX = 10


def obligation(node_id: str, deps: list[str]) -> dict[str, Any]:
    return {
        "id": node_id,
        "statement": f"statement of {node_id}",
        "scope": "scope",
        "dependencies": deps,
    }


def fifo_ledger(slots: int = 3) -> dict[str, Any]:
    """A miniature fifo_ref ledger with ``slots`` grouped d_<i> nodes."""
    slot_ids = [f"d_{i}" for i in range(slots)]
    return {
        "target": "target",
        "obligations": [
            obligation("target", ["s_ptr", *slot_ids]),
            obligation("s_ptr", []),
            obligation("s_occ", ["s_ptr"]),
            *[obligation(slot, ["s_occ", "s_ptr"]) for slot in slot_ids],
            obligation("cov", []),
        ],
    }


def sweep(
    node: str, assumed: list[str], k: int | None, source: str = "measured"
) -> dict[str, Any]:
    return {
        "node": node,
        "toggles": [],
        "assumed": sorted(assumed),
        "k": k,
        "source": source,
        "checks": [{"k": 1, "status": "fail", "time_s": 0.5}],
    }


def reasoned(
    node: str,
    assumed: list[str],
    k: int | str,
    evidence: str = "jasper-checked",
    instance: str = "fifo-3",
) -> dict[str, Any]:
    return {
        "instance": instance,
        "node": node,
        "assumed": assumed,
        "k": k,
        "argument": "because",
        "evidence": evidence,
        "jasper_runs": ["run-1"],
    }


GROUPS = {"d_k": r"^d_\d+$"}


class FifoMergeTest(unittest.TestCase):
    def setUp(self) -> None:
        nodes = bs.build_nodes(fifo_ledger()["obligations"], GROUPS, {})
        self.nodes, self.omitted = bs.reachable_nodes(nodes, "target")
        self.ids = {node["id"] for node in self.nodes}

    def merge(self, results: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return bs.merge_sweep(self.nodes, self.ids | set(self.omitted), results, KMAX)

    def test_group_collapses_members_into_one_node(self) -> None:
        by_id = {node["id"]: node for node in self.nodes}
        self.assertEqual(
            [node["id"] for node in self.nodes], ["target", "s_ptr", "s_occ", "d_k"]
        )
        self.assertEqual(by_id["d_k"]["members"], ["d_0", "d_1", "d_2"])
        self.assertEqual(by_id["d_k"]["deps"], ["s_occ", "s_ptr"])
        self.assertEqual(by_id["target"]["deps"], ["s_ptr", "d_k"])
        self.assertEqual(self.omitted, ["cov"])

    def test_group_k_is_the_max_over_members(self) -> None:
        results = [
            sweep("d_0", ["s_occ", "s_ptr"], 1),
            sweep("d_1", ["s_occ", "s_ptr"], 4),
            sweep("d_2", ["s_occ", "s_ptr"], 2, "implied"),
        ]
        entry = self.merge(results)["d_k"]["s_occ,s_ptr"]
        self.assertEqual(entry["k"], 4)
        self.assertEqual(entry["critical"], "d_1")
        self.assertEqual(entry["source"], "implied")
        self.assertEqual(entry["checks"], results[1]["checks"])

    def test_group_k_is_null_when_any_member_is_null(self) -> None:
        results = [
            sweep("d_0", ["s_ptr"], 3),
            sweep("d_1", ["s_ptr"], None),
            sweep("d_2", ["s_ptr"], 7),
        ]
        entry = self.merge(results)["d_k"]["s_ptr"]
        self.assertIsNone(entry["k"])
        self.assertEqual(entry["critical"], "d_1")

    def test_group_cell_missing_when_a_member_lacks_it(self) -> None:
        results = [sweep("d_0", ["s_ptr"], 3), sweep("d_1", ["s_ptr"], 2)]
        self.assertNotIn("s_ptr", self.merge(results)["d_k"])

    def test_group_cell_unresolved_even_if_a_member_lacks_it(self) -> None:
        results = [sweep("d_0", ["s_ptr"], None), sweep("d_1", ["s_ptr"], 2)]
        self.assertIsNone(self.merge(results)["d_k"]["s_ptr"]["k"])

    def test_plain_node_keeps_its_sweep_entry(self) -> None:
        entry = self.merge([sweep("target", ["d_k", "s_ptr"], 2)])["target"][
            "d_k,s_ptr"
        ]
        self.assertEqual(
            entry,
            {"k": 2, "source": "measured", "kmax": KMAX, "checks": entry["checks"]},
        )

    def test_unknown_node_in_sweep_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown node 'ghost'"):
            self.merge([sweep("ghost", [], 1)])

    def test_unknown_source_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown source"):
            self.merge([sweep("s_ptr", [], 1, "guess")])

    def test_conflicting_duplicates_are_an_error_but_equal_ones_merge(self) -> None:
        self.merge([sweep("s_ptr", [], 1), sweep("s_ptr", [], 1)])
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.merge([sweep("s_ptr", [], 1), sweep("s_ptr", [], 2)])

    def test_group_member_ids_are_valid_sweep_nodes(self) -> None:
        self.merge([sweep("d_2", ["s_ptr"], 1)])


class ReasonedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ids = {"target", "s_ptr", "d_k"}
        self.table: dict[str, dict[str, Any]] = {
            "target": {
                "s_ptr": {"k": None, "source": "measured", "kmax": KMAX, "checks": [1]},
                "d_k,s_ptr": {"k": 2, "source": "measured", "kmax": KMAX, "checks": []},
            },
            "s_ptr": {},
            "d_k": {},
        }

    def apply(self, entries: list[dict[str, Any]]) -> None:
        bs.apply_reasoned(self.table, self.ids, entries, KMAX)

    def test_reasoned_fills_a_null_cell_keeping_the_sweep_checks(self) -> None:
        self.apply([reasoned("target", ["s_ptr"], 12)])
        cell = self.table["target"]["s_ptr"]
        self.assertEqual(
            (cell["k"], cell["source"], cell["evidence"]),
            (12, "checked", "jasper-checked"),
        )
        self.assertEqual(cell["checks"], [1])
        self.assertEqual(cell["argument"], "because")
        self.assertEqual(cell["jasper_runs"], ["run-1"])

    def test_reasoned_only_and_infinity(self) -> None:
        self.apply([reasoned("target", ["s_ptr"], "inf", "reasoned-only")])
        cell = self.table["target"]["s_ptr"]
        self.assertEqual((cell["k"], cell["source"]), ("inf", "reasoned"))

    def test_reasoned_fills_a_missing_cell_and_a_group_node(self) -> None:
        self.apply([reasoned("d_k", ["s_ptr"], 11), reasoned("target", [], 3)])
        self.assertEqual(self.table["d_k"]["s_ptr"]["k"], 11)
        self.assertEqual(self.table["target"][""]["kmax"], KMAX)

    def test_contradicting_a_measured_integer_fails_clearly(self) -> None:
        with self.assertRaisesRegex(
            ValueError, r"reasoned k=5 contradicts measured k=2 for node 'target'"
        ):
            self.apply([reasoned("target", ["d_k", "s_ptr"], 5)])

    def test_infinity_contradicts_a_measured_integer(self) -> None:
        with self.assertRaisesRegex(ValueError, "contradicts"):
            self.apply([reasoned("target", ["d_k", "s_ptr"], "inf")])

    def test_agreeing_with_a_measured_integer_changes_nothing(self) -> None:
        self.apply([reasoned("target", ["d_k", "s_ptr"], 2)])
        self.assertEqual(self.table["target"]["d_k,s_ptr"]["source"], "measured")

    def test_malformed_entries_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown node"):
            self.apply([reasoned("ghost", [], 1)])
        with self.assertRaisesRegex(ValueError, "assumes an unknown node"):
            self.apply([reasoned("target", ["ghost"], 1)])
        with self.assertRaisesRegex(ValueError, "unknown evidence"):
            self.apply([reasoned("target", [], 1, "vibes")])
        with self.assertRaisesRegex(ValueError, "invalid k"):
            self.apply([reasoned("target", [], "many")])


class BigIntegerTest(unittest.TestCase):
    def test_encode_k_keeps_small_integers_and_stringifies_huge_ones(self) -> None:
        self.assertEqual(bs.encode_k(2**53 - 1), 2**53 - 1)
        self.assertEqual(bs.encode_k(2**53), str(2**53))
        self.assertEqual(bs.encode_k(2**512 + 1), str(2**512 + 1))
        self.assertEqual(len(bs.encode_k(2**512 + 1)), 155)
        self.assertEqual(bs.encode_k("inf"), "inf")
        self.assertIsNone(bs.encode_k(None))

    def test_embedded_json_carries_huge_k_as_exact_decimal_string(self) -> None:
        table = {
            "t": {"": {"k": 2**512 + 1, "source": "reasoned", "k_display": "2^512 + 1"}}
        }
        text = bs.script_safe_json({"k": bs.encode_table(table)})
        self.assertIn(f'"k":"{2**512 + 1}"', text)
        self.assertEqual(json.loads(text)["k"]["t"][""]["k"], str(2**512 + 1))
        self.assertNotIn("e+", text)

    def test_k_display_is_stored_and_validated(self) -> None:
        ids = {"target"}
        table: dict[str, dict[str, Any]] = {"target": {}}
        entry = reasoned("target", [], 2**512 + 1)
        bs.apply_reasoned(table, ids, [{**entry, "k_display": "2^512 + 1"}], KMAX)
        cell = table["target"][""]
        self.assertEqual((cell["k"], cell["k_display"]), (2**512 + 1, "2^512 + 1"))
        plain: dict[str, dict[str, Any]] = {"target": {}}
        bs.apply_reasoned(plain, ids, [entry], KMAX)
        self.assertNotIn("k_display", plain["target"][""])
        for bad in ("", "   ", 5, None, ["2^3"]):
            with self.assertRaisesRegex(ValueError, "invalid k_display"):
                bs.apply_reasoned(
                    {"target": {}}, ids, [{**entry, "k_display": bad}], KMAX
                )

    def test_reasoned_k_must_be_an_integer_or_inf(self) -> None:
        bad_values: list[Any] = [True, 2.5, "7", None]
        for bad in bad_values:
            entry = {**reasoned("target", [], 1), "k": bad}
            with self.assertRaisesRegex(ValueError, "invalid k"):
                bs.apply_reasoned({"target": {}}, {"target"}, [entry], KMAX)

    def test_build_embeds_a_huge_reasoned_k_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir()
            (run_dir / "l.json").write_text(
                json.dumps({"target": "t", "obligations": [obligation("t", [])]})
            )
            data_dir = root / "data"
            (data_dir / "reasoned").mkdir(parents=True)
            big = {
                **reasoned("t", [], 3 * 2**128 - 98, "reasoned-only", "x"),
                "k_display": "3*2^128 - 98",
            }
            (data_dir / "reasoned" / "x.json").write_text(json.dumps([big]))
            manifest = {
                "run_dir": str(run_dir),
                "instances": [
                    {"id": "x", "task": "x", "label": "x", "ledger": "l.json"}
                ],
            }
            data = bs.build_data(manifest, run_dir, data_dir, {})
        cell = data["tasks"][0]["instances"][0]["k"]["t"][""]
        self.assertEqual(cell["k"], str(3 * 2**128 - 98))
        self.assertEqual(cell["k_display"], "3*2^128 - 98")


class CoverageTest(unittest.TestCase):
    def test_counts_every_subset_of_dependencies(self) -> None:
        nodes = [
            {"id": "t", "deps": ["a", "b"]},
            {"id": "a", "deps": []},
            {"id": "b", "deps": []},
        ]
        table = {
            "t": {
                "a,b": {"k": 1, "source": "measured"},
                "a": {"k": 2, "source": "implied"},
                "b": {"k": None, "source": "measured"},
            },
            "a": {"": {"k": 12, "source": "checked"}},
            "b": {},
        }
        self.assertEqual(
            bs.coverage(nodes, table),
            {"measured": 2, "reasoned": 1, "unresolved": 1, "missing": 2, "total": 6},
        )


class BuildDataTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.run_dir = self.root / "run"
        self.write(self.run_dir / "ledger.json", fifo_ledger())
        self.manifest = {
            "run_dir": str(self.run_dir),
            "instances": [
                {
                    "id": "fifo-3",
                    "task": "fifo",
                    "label": "D = 3",
                    "ledger": "ledger.json",
                    "groups": GROUPS,
                }
            ],
        }
        self.data_dir = self.run_dir / "dag-explorer-data"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def write(path: Path, content: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content))

    def build(self, labels: dict[str, Any] | None = None) -> dict[str, Any]:
        return bs.build_data(self.manifest, self.run_dir, self.data_dir, labels or {})

    def test_missing_data_is_tolerated(self) -> None:
        instance = self.build()["tasks"][0]["instances"][0]
        self.assertEqual(instance["k"], {})
        self.assertEqual(instance["kmax"], bs.DEFAULT_KMAX)
        self.assertEqual(instance["coverage"]["measured"], 0)
        self.assertEqual(instance["coverage"]["missing"], instance["coverage"]["total"])
        self.assertEqual(instance["coverage"]["total"], 4 + 2 + 1 + 4)

    def test_sweep_and_reasoned_files_merge_into_the_k_table(self) -> None:
        results = [
            sweep(slot, ["s_ptr"], k)
            for slot, k in (("d_0", 2), ("d_1", None), ("d_2", 3))
        ]
        self.write(
            self.data_dir / "kind" / "fifo-3.json",
            {"instance": "fifo-3", "kmax": 8, "results": results},
        )
        self.write(
            self.data_dir / "reasoned" / "fifo.json", [reasoned("d_k", ["s_ptr"], 9)]
        )
        instance = self.build()["tasks"][0]["instances"][0]
        cell = instance["k"]["d_k"]["s_ptr"]
        self.assertEqual((cell["k"], cell["source"], cell["kmax"]), (9, "checked", 8))
        self.assertEqual(instance["coverage"]["reasoned"], 1)

    def minimized(self, directory: str, **fields: Any) -> None:
        """Write a report into ``minimized/<directory>``; its scope is the directory's name
        unless ``fields`` give another."""
        self.write(
            self.data_dir / "minimized" / directory / "fifo-3.json",
            {"instance": "fifo-3", "scope": directory, "target": "target", **fields},
        )

    def minimal_fifo(
        self, directory: str, slot_support: list[str], **fields: Any
    ) -> None:
        self.minimized(
            directory,
            **fields,
            status="minimized",
            lemmas_before=3,
            lemmas_after=2,
            edges_before=5,
            edges_after=3,
            removed=["s_occ"],
            alternatives=1,
            nodes=[
                {"id": "target", "support": ["s_ptr", "d_k"], "new_edges": []},
                {"id": "s_ptr", "support": [], "new_edges": []},
                {"id": "d_k", "support": slot_support, "new_edges": []},
            ],
        )

    def test_minimized_dag_is_embedded_and_its_supports_are_one_inductive(self) -> None:
        self.minimal_fifo("declared", ["s_occ"])
        self.minimal_fifo("rewire", ["s_ptr"])
        instance = self.build()["tasks"][0]["instances"][0]
        minimal = instance["minimal"]
        self.assertEqual((minimal["scope"], minimal["status"]), ("rewire", "minimized"))
        self.assertEqual((minimal["lemmas_before"], minimal["lemmas_after"]), (3, 2))
        self.assertEqual(minimal["removed"], ["s_occ"])
        self.assertEqual(
            minimal["supports"],
            {"target": ["d_k", "s_ptr"], "s_ptr": [], "d_k": ["s_ptr"]},
        )
        cell = instance["k"]["d_k"]["s_ptr"]
        self.assertEqual((cell["k"], cell["source"]), (1, "measured"))
        self.assertEqual(instance["k"]["target"]["d_k,s_ptr"]["k"], 1)

    def test_timed_minimal_dag_carries_its_depths_and_no_one_inductive_supports(
        self,
    ) -> None:
        self.minimized(
            "induction",
            scope="timed",
            status="minimized",
            lemmas_before=3,
            lemmas_after=1,
            edges_before=5,
            edges_after=1,
            removed=["s_occ", "d_k"],
            nodes=[
                {"id": "target", "support": ["s_ptr"], "new_edges": []},
                {"id": "s_ptr", "support": [], "new_edges": []},
            ],
            budget={"kmax": 4, "limit_s": 60},
            times={"target": {"base_s": 0.5, "budget_s": 60, "time_s": 0.75}},
            all_supports={"target": [["s_ptr"]]},
            depths={"target": {"k": 1, "passed": [["s_ptr"]], "failed": [[]]}},
        )
        instance = self.build()["tasks"][0]["instances"][0]
        minimal = instance["minimal"]
        self.assertEqual(minimal["scope"], "timed")
        self.assertEqual(minimal["budget"], {"kmax": 4, "limit_s": 60})
        self.assertEqual(minimal["supports"], {"target": ["s_ptr"], "s_ptr": []})
        self.assertEqual(
            minimal["depths"],
            {"target": {"k": 1, "passed": [["s_ptr"]], "failed": [[]]}},
        )
        self.assertNotIn("times", minimal)
        self.assertNotIn("all_supports", minimal)
        self.assertNotIn("s_ptr", instance["k"].get("target", {}))

    def test_one_inductive_dag_is_preferred_over_a_timed_one(self) -> None:
        self.minimal_fifo("induction", ["s_occ"], scope="timed")
        self.minimal_fifo("declared", ["s_occ"])
        minimal = self.build()["tasks"][0]["instances"][0]["minimal"]
        self.assertEqual(minimal["scope"], "declared")

    def test_minimal_dag_is_preferred_over_a_report_without_one(self) -> None:
        self.minimized(
            "rewire",
            status="not_one_inductive",
            lemmas_before=3,
            edges_before=5,
            unsupported=["target"],
        )
        self.minimal_fifo(
            "induction",
            ["s_occ"],
            scope="timed",
            unsettled=["d_k"],
            limits={"s_occ": 300},
            needs={"target": ["s_occ"]},
        )
        minimal = self.build()["tasks"][0]["instances"][0]["minimal"]
        self.assertEqual((minimal["scope"], minimal["status"]), ("timed", "minimized"))
        self.assertEqual(minimal["unsettled"], ["d_k"])
        self.assertEqual(minimal["limits"], {"s_occ": 300})
        self.assertEqual(minimal["needs"], {"target": ["s_occ"]})

    def test_declared_scope_is_used_without_a_rewire_report(self) -> None:
        self.minimal_fifo("declared", ["s_occ"])
        minimal = self.build()["tasks"][0]["instances"][0]["minimal"]
        self.assertEqual(minimal["scope"], "declared")

    def test_instance_without_a_one_inductive_dag_names_the_unsupported_nodes(
        self,
    ) -> None:
        self.minimized(
            "rewire",
            status="not_one_inductive",
            lemmas_before=3,
            edges_before=5,
            unsupported=["target"],
        )
        instance = self.build()["tasks"][0]["instances"][0]
        self.assertEqual(instance["minimal"]["unsupported"], ["target"])
        self.assertNotIn("supports", instance["minimal"])
        self.assertEqual(instance["k"], {})

    def test_structure_only_instance_merges_groups_with_different_dependencies(
        self,
    ) -> None:
        ledger = fifo_ledger()
        ledger["obligations"][3]["dependencies"] = ["s_ptr", "d_1"]
        self.write(self.run_dir / "ledger.json", ledger)
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.build()
        self.manifest["instances"][0]["structure_only"] = True
        instance = self.build()["tasks"][0]["instances"][0]
        group = next(node for node in instance["nodes"] if node["id"] == "d_k")
        self.assertEqual(group["deps"], ["s_ptr", "s_occ"])
        self.assertTrue(instance["structure_only"])

    def test_suite_title_and_instance_labels_reach_the_page_data(self) -> None:
        self.manifest["suite"] = "Suite A"
        self.manifest["instances"][0]["labels"] = {"s_ptr": "override"}
        labels = {"fifo": {"title": "FIFO", "labels": {"s_ptr": "p", "s_occ": "o"}}}
        task = self.build(labels)["tasks"][0]
        self.assertEqual((task["suite"], task["title"]), ("Suite A", "FIFO"))
        by_id = {node["id"]: node["label"] for node in task["instances"][0]["nodes"]}
        self.assertEqual((by_id["s_ptr"], by_id["s_occ"]), ("override", "o"))

    def test_outline_and_explanations_reach_the_page_data(self) -> None:
        self.manifest["instances"][0]["explanations"] = {
            "s_ptr": {"asserts": "override", "why": "because"}
        }
        labels = {
            "fifo": {
                "outline": ["First `s_ptr`.", "Then `target`."],
                "explanations": {
                    "s_ptr": {"asserts": "a", "why": "w"},
                    "d_k": {"asserts": "slots agree"},
                },
            }
        }
        instance = self.build(labels)["tasks"][0]["instances"][0]
        self.assertEqual(instance["outline"], ["First `s_ptr`.", "Then `target`."])
        by_id = {node["id"]: node for node in instance["nodes"]}
        self.assertEqual(
            (by_id["s_ptr"]["asserts"], by_id["s_ptr"]["why"]), ("override", "because")
        )
        self.assertEqual(by_id["d_k"]["asserts"], "slots agree")
        self.assertNotIn("why", by_id["d_k"])
        self.assertNotIn("asserts", by_id["target"])
        self.manifest["instances"][0]["outline"] = ["Only step."]
        self.assertEqual(
            self.build(labels)["tasks"][0]["instances"][0]["outline"], ["Only step."]
        )

    def test_coverage_counts_table_cells_without_listing_subsets(self) -> None:
        deps = [f"l{i}" for i in range(40)]
        nodes = [{"id": "t", "deps": deps}]
        table = {
            "t": {
                "l0": {"k": 1, "source": "measured"},
                "x": {"k": 1, "source": "measured"},
            }
        }
        counts = bs.coverage(nodes, table)
        self.assertEqual((counts["measured"], counts["total"]), (1, 2**40))

    def test_several_manifests_merge_and_repeated_ids_fail(self) -> None:
        first = self.root / "a.json"
        second = self.root / "b.json"
        self.write(first, self.manifest)
        other = {**self.manifest, "suite": "B"}
        other["instances"] = [
            {**self.manifest["instances"][0], "id": "fifo-b", "task": "fifo_b"}
        ]
        self.write(second, other)
        out_dir, data = bs.build_all([first, second], None, None, {})
        self.assertEqual(out_dir, self.run_dir)
        self.assertEqual([task["id"] for task in data["tasks"]], ["fifo", "fifo_b"])
        with self.assertRaisesRegex(ValueError, "more than once"):
            bs.build_all([first, first], None, None, {})
        with self.assertRaisesRegex(ValueError, "single manifest"):
            bs.build_all([first, second], None, self.data_dir, {})

    def test_design_files_are_embedded_once_with_the_property_file_first(self) -> None:
        design = self.data_dir / "design"
        for path, text in (
            ("rvf/src/core.sv", "core"),
            ("rvf/harness/check.sv", "check"),
        ):
            (design / "files" / path).parent.mkdir(parents=True, exist_ok=True)
            (design / "files" / path).write_text(text)
        files = [
            {"path": "rvf/src/core.sv", "cone": [[1, 1]], "property": []},
            {"path": "rvf/harness/check.sv", "cone": [], "property": [[1, 1]]},
        ]
        self.write(design / "fifo-3.json", {"instance": "fifo-3", "files": files})
        second = {**self.manifest["instances"][0], "id": "fifo-4"}
        self.manifest["instances"].append(second)
        self.write(design / "fifo-4.json", {"instance": "fifo-4", "files": files})
        manifest = self.root / "m.json"
        self.write(manifest, self.manifest)
        _, data = bs.build_all([manifest], None, None, {})
        shown = data["tasks"][0]["instances"][0]["design"]
        self.assertEqual([f["path"] for f in shown], ["harness/check.sv", "core.sv"])
        self.assertEqual(sorted(data["sources"].values()), ["check", "core"])
        self.assertEqual(data["sources"][shown[1]["source"]], "core")
        self.assertNotIn("text", shown[0])

    def test_minimized_dag_is_left_out_on_request(self) -> None:
        self.minimal_fifo("rewire", ["s_ptr"])
        data = bs.build_data(
            self.manifest, self.run_dir, self.data_dir, {}, with_minimal=False
        )
        instance = data["tasks"][0]["instances"][0]
        self.assertNotIn("minimal", instance)
        self.assertEqual(instance["k"], {})

    def test_minimal_support_contradicting_the_table_fails(self) -> None:
        results = [sweep(slot, ["s_ptr"], 2) for slot in ("d_0", "d_1", "d_2")]
        self.write(
            self.data_dir / "kind" / "fifo-3.json",
            {"instance": "fifo-3", "kmax": KMAX, "results": results},
        )
        self.minimal_fifo("rewire", ["s_ptr"])
        with self.assertRaisesRegex(ValueError, "minimal DAG assumes"):
            self.build()

    def test_minimal_support_fills_an_unresolved_cell(self) -> None:
        results = [sweep(slot, ["s_ptr"], None) for slot in ("d_0", "d_1", "d_2")]
        self.write(
            self.data_dir / "kind" / "fifo-3.json",
            {"instance": "fifo-3", "kmax": KMAX, "results": results},
        )
        self.minimal_fifo("rewire", ["s_ptr"])
        instance = self.build()["tasks"][0]["instances"][0]
        self.assertEqual(instance["k"]["d_k"]["s_ptr"]["k"], 1)
        self.assertEqual(instance["coverage"]["unresolved"], 0)

    def test_minimal_dag_using_an_undrawn_node_fails(self) -> None:
        self.minimal_fifo("rewire", ["cov"])
        with self.assertRaisesRegex(ValueError, "not drawn"):
            self.build()

    def test_reasoned_contradiction_fails_the_build(self) -> None:
        results = [sweep(slot, ["s_ptr"], 2) for slot in ("d_0", "d_1", "d_2")]
        self.write(
            self.data_dir / "kind" / "fifo-3.json",
            {"instance": "fifo-3", "results": results},
        )
        self.write(
            self.data_dir / "reasoned" / "fifo.json", [reasoned("d_k", ["s_ptr"], 6)]
        )
        with self.assertRaisesRegex(ValueError, "contradicts measured k=2"):
            self.build()

    def test_reasoned_entry_for_unknown_instance_fails(self) -> None:
        self.write(
            self.data_dir / "reasoned" / "fifo.json",
            [reasoned("d_k", [], 1, instance="fifo-9")],
        )
        with self.assertRaisesRegex(ValueError, "unknown instances"):
            self.build()

    def test_kind_file_for_another_instance_fails(self) -> None:
        self.write(
            self.data_dir / "kind" / "fifo-3.json", {"instance": "other", "results": []}
        )
        with self.assertRaisesRegex(ValueError, "declares instance"):
            self.build()

    def test_invalid_json_names_the_file(self) -> None:
        path = self.data_dir / "kind" / "fifo-3.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json")
        with self.assertRaisesRegex(ValueError, "fifo-3.json: invalid JSON"):
            self.build()

    def test_labels_fall_back_to_the_statement_and_strip_variant_suffixes(self) -> None:
        labels = {
            "fifo": {
                "labels": {"s_ptr": "ptr < D"},
            }
        }
        task = self.build(labels)["tasks"][0]
        nodes = {node["id"]: node for node in task["instances"][0]["nodes"]}
        self.assertEqual(nodes["s_ptr"]["label"], "ptr < D")
        self.assertEqual(nodes["s_occ"]["label"], "statement of s_occ")
        self.assertEqual(bs.pick_label({"inv": "I"}, "inv_v3"), "I")
        self.assertIsNone(bs.pick_label({}, "inv_v3"))

    def test_missing_ledger_fails(self) -> None:
        self.manifest["instances"][0]["ledger"] = "nope.json"
        with self.assertRaises(FileNotFoundError):
            self.build()


class PagesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_script_safe_json_cannot_close_the_script_tag(self) -> None:
        text = bs.script_safe_json({"s": "</script><!-- &  "})
        for forbidden in ("<", ">", "&", " "):
            self.assertNotIn(forbidden, text)
        self.assertEqual(json.loads(text)["s"], "</script><!-- &  ")

    def test_standalone_wraps_the_artifact_content(self) -> None:
        artifact = (
            '<title>T</title>\n<meta name="x">\n<style>a{}</style>\n<div>body</div>\n'
        )
        page = bs.standalone_page(artifact)
        self.assertTrue(page.startswith("<!doctype html>"))
        self.assertIn('<meta charset="utf-8">', page)
        self.assertIn("viewport-fit=cover", page)
        self.assertLess(page.index("<title>"), page.index("</head>"))
        self.assertLess(page.index("</head>"), page.index("<div>body</div>"))
        self.assertTrue(page.rstrip().endswith("</html>"))

    def test_template_without_placeholders_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            bs.fill_template("<title>x</title>", "", {})

    def test_main_writes_both_pages_from_the_same_data(self) -> None:
        run = self.root / "run"
        (run / "tasks").mkdir(parents=True)
        (run / "tasks" / "l.json").write_text(json.dumps(fifo_ledger()))
        manifest = self.root / "instances.json"
        manifest.write_text(
            json.dumps(
                {
                    "run_dir": str(run),
                    "instances": [
                        {
                            "id": "fifo-3",
                            "task": "fifo",
                            "label": "D = 3",
                            "ledger": "tasks/l.json",
                            "groups": GROUPS,
                        }
                    ],
                }
            )
        )
        self.assertEqual(bs.main(["--manifest", str(manifest)]), 0)
        standalone = (run / "dag-explorer.html").read_text()
        artifact = (run / "dag-explorer-data" / "artifact.html").read_text()
        self.assertTrue(standalone.startswith("<!doctype html>"))
        self.assertTrue(artifact.startswith("<title>"))
        self.assertNotIn("<html", artifact)
        self.assertNotIn("<body", artifact)
        self.assertNotIn(bs.DATA_PLACEHOLDER, standalone)
        self.assertNotIn(bs.LOGIC_PLACEHOLDER, standalone)
        for page in (standalone, artifact):
            match = re.search(
                r'<script type="application/json" id="dag-data">(.*?)</script>',
                page,
                re.DOTALL,
            )
            self.assertIsNotNone(match)
            assert match is not None
            self.assertEqual(json.loads(match.group(1))["tasks"][0]["id"], "fifo")
            if shutil.which("node"):
                self.assertEqual(len(json.loads(match.group(1))["layouts"]), 1)
        if shutil.which("node"):
            self.assertTrue((run / "dag-explorer-data" / bs.LAYOUT_CACHE_NAME).is_file())

    def test_main_fails_with_a_message_on_bad_data(self) -> None:
        manifest = self.root / "instances.json"
        manifest.write_text(
            json.dumps(
                {
                    "run_dir": str(self.root),
                    "instances": [
                        {"id": "x", "task": "x", "label": "x", "ledger": "none.json"}
                    ],
                }
            )
        )
        self.assertEqual(
            bs.main(["--manifest", str(manifest), "--out-dir", str(self.root / "o")]), 1
        )


class RunDirTest(unittest.TestCase):
    def test_relative_run_dir_is_found_in_an_ancestor_of_the_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "runs" / "r").mkdir(parents=True)
            (root / "tools").mkdir()
            self.assertEqual(
                bs.resolve_run_dir("runs/r", root / "tools" / "m.json"),
                root / "runs" / "r",
            )
            with self.assertRaises(FileNotFoundError):
                bs.resolve_run_dir("runs/none", root / "tools" / "m.json")


class RealManifestTest(unittest.TestCase):
    def test_all_instances_build_without_k_data(self) -> None:
        manifest_path = PACKAGE_ROOT / "instances.json"
        manifest = json.loads(manifest_path.read_text())
        try:
            run_dir = bs.resolve_run_dir(manifest["run_dir"], manifest_path)
        except FileNotFoundError:
            self.skipTest("run directory not available")
        labels = json.loads((PACKAGE_ROOT / "labels.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            data = bs.build_data(manifest, run_dir, Path(tmp), labels)
        instances = [item for task in data["tasks"] for item in task["instances"]]
        self.assertEqual(len(instances), len(manifest["instances"]))
        self.assertEqual(len(data["tasks"]), 21)
        for instance in instances:
            self.assertEqual(instance["k"], {})
            self.assertTrue(all(node["label"] for node in instance["nodes"]))
        fifo = next(item for item in instances if item["id"] == "fifo_ref-16")
        group = next(node for node in fifo["nodes"] if node["id"] == "d_k")
        self.assertEqual(len(group["members"]), 16)
        self.assertEqual(len(fifo["nodes"]), 7)


if __name__ == "__main__":
    unittest.main()
