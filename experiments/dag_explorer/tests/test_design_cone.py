"""Tests of the pure parts of design_cone.py."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import design_cone as dc

CONE = """PROP ._assert_2 <embedded>::tb.checker_inst._assert_2 ../../rvf/src/check.sv 44 44
LINE ._assert_2 ../../rvf/src/core.sv 10 12
LINE ._assert_2 ../../rvf/src/core.sv 11 14

LINE @assumes ../../rvf/harness/wrapper.sv 3 3
LINE @assumes ../../rvf/src/core.sv 20 20
DONE
"""
BENCH = "module m;\n  reg c;\n  property prop;\n    c;\n  endproperty\n  always c = 1;\nendmodule\n"


def target(wanted: str) -> dc.Target:
    benchmark = dc.Benchmark("rvf-ibex", "setup.tcl", ())
    return dc.Target("inst", Path("."), benchmark, wanted)


class WantedTargetTest(unittest.TestCase):
    def ledger(self, target: str, statement: str) -> dict[str, object]:
        return {
            "target": target,
            "obligations": [{"id": target, "statement": statement}],
        }

    def test_names_from_the_id_the_statement_and_the_certificate(self) -> None:
        self.assertEqual(dc.wanted_target("lrgmin-hard", self.ledger("t", ""), ""), "*")
        self.assertEqual(
            dc.wanted_target("rvf", self.ledger("assert_3", ""), ""), "._assert_3"
        )
        statement = "rvfi_testbench.checker_inst._assert_16: pc"
        self.assertEqual(
            dc.wanted_target("rvf", self.ledger("target", statement), ""), "._assert_16"
        )
        certificate = "target a.checker_inst._assert_15 {x y} {} {}\ntarget a._assert_1 {} {} {}\n"
        self.assertEqual(
            dc.wanted_target("rvf", self.ledger("target", "s"), certificate),
            "._assert_15",
        )
        with self.assertRaisesRegex(ValueError, "0 certificate targets"):
            dc.wanted_target("rvf", self.ledger("target", "s"), "")


class InstanceDesignTest(unittest.TestCase):
    def test_target_and_assume_cones_are_joined_per_tree_file(self) -> None:
        props, lines = dc.parse_cone(CONE)
        named = {
            "../../rvf/src/check.sv",
            "../../rvf/src/core.sv",
            "../../rvf/harness/wrapper.sv",
        }
        to_tree = {file: dc.tree_path(file, "run/1", "/w") for file in named}
        files = dc.instance_design(target("._assert_2"), props, lines, to_tree, None)
        self.assertEqual(
            list(files),
            ["rvf/harness/wrapper.sv", "rvf/src/check.sv", "rvf/src/core.sv"],
        )
        self.assertEqual(files["rvf/src/core.sv"].cone, [(10, 14), (20, 20)])
        self.assertEqual(files["rvf/src/check.sv"], dc.Located([], [(44, 44)]))

    def test_unknown_target_and_incomplete_file_fail(self) -> None:
        props, lines = dc.parse_cone(CONE)
        with self.assertRaisesRegex(ValueError, "no target"):
            dc.instance_design(target("._assert_9"), props, lines, {}, None)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            dc.parse_cone(CONE.replace("DONE", ""))

    def test_bench_copy_lines_map_back_and_the_property_block_is_marked(self) -> None:
        cone = "PROP * main.target copy.sv 6 6\nLINE * copy.sv 2 2\nLINE * copy.sv 7 7\nDONE\n"
        props, lines = dc.parse_cone(cone)
        files = dc.instance_design(
            target("*"), props, lines, {"copy.sv": "b.sv"}, BENCH
        )
        self.assertEqual(files["b.sv"], dc.Located([(2, 2), (6, 6)], [(3, 5)]))


if __name__ == "__main__":
    unittest.main()
