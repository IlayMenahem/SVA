"""The certificate of a minimal DAG (timed_certificate.py)."""

import sys
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

import timed_certificate as tc

GROUPS = {"s_k": r"^s\d$", "c_k": r"^c\d$"}
CERTIFICATE = """aux {obs.sv}
lemma s0 {x == y} {} {} {{N} 3600}
lemma s1 {x == z} {} {} {{N} 3600}
lemma a {p |-> {q, r}} {} {stopat m.sig} {{Hp} 300}
lemma c1 {u} {s0} {} {{N} 300}
lemma c2 {v} {c1 s1 a} {} {{N} 300}
lemma unused {w} {a} {} {{Hp} 300}
target top.t0 {} {} {{Hp N} 900}
target top.t1 {c2 a} {stopat m.sig} {{N} 600}
"""


class MinimalCertificate(unittest.TestCase):
    def lines(self, supports: dict[str, list[str]]) -> list[str]:
        return tc.minimal_certificate(CERTIFICATE, GROUPS, supports).splitlines()

    def test_removed_lemmas_and_edges_are_left_out(self) -> None:
        lines = self.lines({"target": ["c_k"], "c_k": ["s_k"], "s_k": []})
        self.assertEqual(
            lines,
            [
                "aux {obs.sv}",
                "lemma s0 {x == y} {} {} {{N} 3600}",
                "lemma s1 {x == z} {} {} {{N} 3600}",
                "lemma c1 {u} {s0} {} {{N} 300}",
                "lemma c2 {v} {c1 s1} {} {{N} 300}",
                "target top.t1 {c2} {stopat m.sig} {{N} 600}",
                "target top.t0 {} {} {{Hp N} 900}",
            ],
        )

    def test_family_members_keep_the_parents_inside_their_family(self) -> None:
        lines = self.lines({"target": ["c_k"], "c_k": []})
        self.assertIn("lemma c1 {u} {} {} {{N} 300}", lines)
        self.assertIn("lemma c2 {v} {c1} {} {{N} 300}", lines)

    def test_undeclared_family_is_assumed_whole_and_comes_first(self) -> None:
        lines = self.lines({"target": ["a"], "a": ["s_k"], "s_k": []})
        self.assertEqual(
            lines[1:5],
            [
                "lemma s0 {x == y} {} {} {{N} 3600}",
                "lemma s1 {x == z} {} {} {{N} 3600}",
                "lemma a {p |-> {q, r}} {s0 s1} {stopat m.sig} {{Hp} 300}",
                "target top.t1 {a} {stopat m.sig} {{N} 600}",
            ],
        )

    def test_child_before_its_new_parent_is_moved_after_it(self) -> None:
        text = tc.minimal_certificate(
            CERTIFICATE, GROUPS, {"target": ["s_k"], "s_k": ["a"], "a": []}
        )
        names = [
            line.split()[1] for line in text.splitlines() if line.startswith("lemma")
        ]
        self.assertEqual(names, ["a", "s0", "s1"])

    def test_named_node_gets_other_engines(self) -> None:
        text = tc.minimal_certificate(
            CERTIFICATE,
            GROUPS,
            {"target": ["c_k"], "c_k": []},
            {"top.t1": "Hp B", "c2": "Hp"},
        )
        self.assertEqual(
            text.splitlines()[1:4],
            [
                "lemma c1 {u} {} {} {{N} 300}",
                "lemma c2 {v} {c1} {} {{Hp} 300}",
                "target top.t1 {c2} {stopat m.sig} {{Hp B} 600}",
            ],
        )

    def test_two_targets_with_parents_need_the_target_to_be_named(self) -> None:
        two = CERTIFICATE.replace("target top.t0 {}", "target top.t0 {unused}")
        with self.assertRaises(ValueError):
            tc.minimal_certificate(two, GROUPS, {"target": []})
        with self.assertRaises(ValueError):
            tc.minimal_certificate(two, GROUPS, {"target": []}, target="top.t9")

    def test_other_target_keeps_its_declared_parents_and_their_lemmas(self) -> None:
        text = tc.minimal_certificate(
            CERTIFICATE.replace("target top.t0 {}", "target top.t0 {unused}"),
            GROUPS,
            {"target": ["c_k"], "c_k": [], "a": []},
            target="top.t1",
        )
        self.assertEqual(
            text.splitlines(),
            [
                "aux {obs.sv}",
                "lemma a {p |-> {q, r}} {} {stopat m.sig} {{Hp} 300}",
                "lemma c1 {u} {} {} {{N} 300}",
                "lemma c2 {v} {c1} {} {{N} 300}",
                "lemma unused {w} {a} {} {{Hp} 300}",
                "target top.t0 {unused} {} {{Hp N} 900}",
                "target top.t1 {c2} {stopat m.sig} {{N} 600}",
            ],
        )

    def test_lemma_shared_with_another_target_gets_its_minimal_support(self) -> None:
        text = tc.minimal_certificate(
            CERTIFICATE.replace("target top.t0 {}", "target top.t0 {c2}"),
            GROUPS,
            {"target": ["a"], "a": []},
            target="top.t1",
        )
        self.assertEqual(
            text.splitlines()[1:],
            [
                "lemma s0 {x == y} {} {} {{N} 3600}",
                "lemma s1 {x == z} {} {} {{N} 3600}",
                "lemma a {p |-> {q, r}} {} {stopat m.sig} {{Hp} 300}",
                "lemma c1 {u} {s0} {} {{N} 300}",
                "lemma c2 {v} {a c1 s1} {} {{N} 300}",
                "target top.t0 {c2} {} {{Hp N} 900}",
                "target top.t1 {a} {stopat m.sig} {{N} 600}",
            ],
        )


if __name__ == "__main__":
    unittest.main()
