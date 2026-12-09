"""Certificates built from observed prove calls."""

from __future__ import annotations

import doctest
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import certificate
import extract_cert
from certificate import Prop, Prove, build


def lemma(name: str, expression: str) -> Prop:
    return Prop(name, "assert", True, False, expression)


def twin(name: str, expression: str) -> Prop:
    return Prop(name + certificate.TWIN_SUFFIX, "assume", True, False, expression)


HDL_TARGET = Prop("tb.checker._assert_1", "assert", False, False, "checker._assert_1")
HDL_ASSUME = Prop("tb.checker._assume_0", "assume", False, False, "checker._assume_0")
RIGID = Prop("jgu_rigid_k", "assume", True, False, "##1 $stable(k)")


class BuildTest(unittest.TestCase):
    def test_benchmark_assumes_are_not_parents(self) -> None:
        calls = [Prove((lemma("a", "x"),), (HDL_ASSUME, RIGID))]

        self.assertEqual(build(calls, {}).text, "lemma a {x} {} {} {{Hp} 900}\n")

    def test_an_assume_without_a_proof_becomes_a_parentless_lemma(self) -> None:
        premise = Prop("nowrap", "assume", True, False, "o >= $past(o)")
        calls = [Prove((HDL_TARGET,), (premise,), engines=("N",), limit="900s")]

        built = build(calls, {HDL_TARGET.name: HDL_TARGET.name})

        self.assertEqual(
            built.text,
            "lemma nowrap {o >= $past(o)} {} {} {{Hp Ht N B AM I Tri} 900}\n"
            "target tb.checker._assert_1 {nowrap} {} {{N} 900}\n",
        )
        self.assertIn("premise nowrap", built.notes[0])

    def test_parents_are_placed_before_children(self) -> None:
        calls = [
            Prove((lemma("child", "y"),), (twin("parent", "x"),)),
            Prove((lemma("parent", "x"),), ()),
        ]

        lines = build(calls, {}).text.splitlines()

        self.assertEqual([line.split()[1] for line in lines], ["parent", "child"])

    def test_one_prove_of_several_targets_gives_each_the_same_parents(self) -> None:
        other = Prop(
            "tb.checker._assert_2", "assert", False, False, "checker._assert_2"
        )
        calls = [
            Prove((lemma("out", "x"),), ()),
            Prove((HDL_TARGET, other), (twin("out", "x"),), engines=("N",)),
        ]
        targets = {HDL_TARGET.name: HDL_TARGET.name, other.name: other.name}

        lines = build(calls, targets).text.splitlines()

        self.assertEqual(
            lines[1:],
            [
                "target tb.checker._assert_1 {out} {} {{N} 900}",
                "target tb.checker._assert_2 {out} {} {{N} 900}",
            ],
        )

    def test_a_name_the_checker_refuses_is_rewritten(self) -> None:
        calls = [
            Prove((lemma("g.l[0]", "x"),), ()),
            Prove((lemma("t", "y"),), (twin("g.l[0]", "x"),)),
        ]

        self.assertEqual(
            build(calls, {}).text,
            "lemma l_g_l_0 {x} {} {} {{Hp} 900}\nlemma t {y} {l_g_l_0} {} {{Hp} 900}\n",
        )

    def test_a_twin_with_another_text_is_noted(self) -> None:
        calls = [
            Prove((lemma("a", "x"),), ()),
            Prove((lemma("b", "y"),), (twin("a", "x && z"),)),
        ]

        self.assertIn("different text", build(calls, {}).notes[0])


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    tests.addTests(doctest.DocTestSuite(certificate))
    tests.addTests(doctest.DocTestSuite(extract_cert))

    return tests


if __name__ == "__main__":
    unittest.main()
