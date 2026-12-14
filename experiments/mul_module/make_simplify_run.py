"""Write run.json and the agents' inputs for the run that simplifies the multiplier-module proofs.

Each agent gets one benchmark, the certificate that the 2026-12-10 run found for it, the Ibex
`insn_mul` certificate that proof was carried over from, and the minimal version of that
certificate. It hands in a certificate with fewer lemmas.

Run from the repository root:

    /opt/homebrew/bin/python3.12 experiments/mul_module/make_simplify_run.py

It writes ``results/<RUN>/inputs/`` (the certificates, under the names the agents see) and
``results/<RUN>/run.json`` for ``experiments/orchestrate.py``. The benchmarks, their titles
and their setups are those of the 2026-12-10 run's run.json.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

RUN = "2026-12-14-claude-opus55-mul-module-simplify"
PREVIOUS_RUN = Path("results/2026-12-10-claude-opus55-mul-module")
ORIGINAL = Path("results/2026-12-08-proof-audit/certs/rvf-ibex/insn_mul_ch0")
MINIMAL = Path(
    "results/2026-12-04-claude-opus55-rvf-ibex-undetermined/dag-explorer-data/"
    "minimized/induction/certs/ibex_insn_mul"
)
INPUTS = Path("results") / RUN / "inputs"
CERTIFICATE = "certificate.tcl"
VERDICT = "check.txt"
HOSTS = ["vlsi-72", "vlsi-77"]
AGENTS_PER_HOST = 4
CHECK_HOST = "vlsi-75"
REFERENCE_PROOF = "the reference proof"
NODE_TIME = re.compile(r"^NODE \S+ \S+ time_s=(\S+)", re.MULTILINE)
LEMMA = re.compile(r"^lemma \S+ \{.*\} \{([^{}]*)\} \{[^{}]*\} \{.*\}$", re.MULTILINE)
TARGET = re.compile(r"^target \S+ \{([^{}]*)\} \{[^{}]*\} \{.*\}$", re.MULTILINE)

PROMPT = (
    "Use @accelerate-sva-proofs/SKILL.md to simplify the proof in bench/previous_proof of the "
    "assert in <Task name> from <Dataset name>: write a certificate with fewer lemmas that "
    "passes the checker. You can use any engine in jasper and only jasper; Jasper runs on "
    "<Host>, which you reach with jgu.\n\nHave a 900 second time limit for each engine run."
)

CONTEXT = f"""## The task
- The benchmark is one SystemVerilog file, `bench/<benchmark>.sv`, also at `~/{RUN}/benchmark/data/custom/mul-module/<benchmark>.sv`. Its top module `mul_bench` drives the multiplier the way its core does and declares `property prop`; the comment above `mul_bench` states the environment and the property. The benchmark has no assumes.
- The setup is `harness/proof-check/setup_lrgmin.tcl` of the benchmark tree `~/{RUN}/benchmark`, run with `CHECK_BENCH=data/custom/mul-module/<benchmark>.sv`: it asserts `prop` as the target `mul_bench.target`, elaborates without blackboxes, and uses the input `rst` as the reset (high in the reset phase, low afterwards); registers without a reset start with any value.
- `bench/previous_proof/` is a certificate that passed the checker for this benchmark: `certificate.tcl`, its observers and `check.txt`, the checker's verdict with the proof time of every node. "Reference baseline" above gives its size. Its "do not re-run" is about the unaccelerated proof of the target: you may run the nodes of this certificate.
- Your result is a simpler certificate for the same target, `certs/<benchmark>/certificate.tcl`: fewer lemmas first, then fewer dependencies between the nodes. It must pass the checker, with a time limit of at most 900 s for a node.
- You may delete lemmas and dependencies, change the engines and abstractions of a node, and replace lemmas by others when that leaves fewer lemmas. Do not add a premise and do not change the target.
- A lemma family is not all or nothing: the certificate may keep some members of a family.
- If nothing can be removed, hand in the previous certificate unchanged and say what you tried.

## The guide: the minimal proof of the Ibex multiplier
`bench/ibex_mul_original/` is the certificate of the riscv-formal check `insn_mul` on the Ibex core (RV32MFast) that the previous proof was carried over from. `bench/ibex_mul_minimal/` is the same proof after a minimization. Both passed the checker (`check.txt` in each).

How it was minimized. For every node, a search found the smallest sets of lemmas under which the node is still k-inductive at the depth k it has in the original proof (k <= 4), each check within 60 s. A node without such a depth had to be proven by its own engine within 60 s. Then the fewest lemmas were chosen such that every kept node has one of its sets.

What is left. Of the 26 lemma groups (a group is a family such as `ts_c_*`), 11 remain:
- `ts_c_*` -> `TS`
- `tr_c_*` -> `TR` -> `rt_*`
- `h_all` -> `k_stab` -> `v_ops` -> `b1_*`, `b3_*`
- `v_res`
- the target assumes `TS`, `b1_*`, `b3_*`, `rt_*`, `v_ops`, `v_res`

What was removed:
- `ts_s_*`, `ts_d_*` and `tr_s_*`: two of the three families of the `ts` ladder and one of the two of the `tr` ladder
- the delay lines `t_albh`, `t_ahbl`, `o_albh`, `o_ahbl`, `r_albh`, `r_ahbl`
- `b2_*`, the state lemmas `k_busy`, `k_exec`, `k_first`, and `asm`, `asm_ts`

Cautions from that minimization:
- Some lemmas stayed only because a check without them did not finish in time, not because of a counterexample: `ts_c_*` for `TS`, `tr_c_*` for `TR`, `b1_*` and `b3_*` for the target. Such lemmas are there for the solver's speed.
- A node keeps the engine chosen for its original parents, which may no longer prove it. The target of the minimal proof needed `Hp` in place of `N`. In the proofs of mulh, mulhsu and mulhu, minimized the same way, a `ts_c` step without `ts_s_*` and `ts_d_*` was proven by `Hp` in about 30 s where `N` did not finish in 300 s. Try another engine before you conclude that a removal fails.
- Fewer lemmas can mean harder steps: the minimal certificate has 97 lemmas instead of 207, and the checker's node proof time is 130 s instead of 106 s.

Use this as a guide to what your proof does not need: the lemmas of the previous certificate that correspond to removed groups are the first candidates. It is evidence about the core-level Ibex proof only, so confirm every removal on this benchmark.

## Report
REPORT.md must also give, for the previous and for the new certificate, the number of lemmas, the number of dependencies and the checker's node proof time, and list what you removed, what you changed and what you tried without success.
"""

BASELINE_SOURCE = (
    "The certificate that the 2026-12-10 run found for this benchmark (`bench/previous_proof`), "
    "which passed the checker on vlsi-75. Lemmas and dependencies are counted from its "
    "certificate; the proof time is the sum of the node times in the checker's verdict."
)


def dependencies(certificate: str) -> int:
    """The number of parents declared by the lemmas and targets of a certificate.

    Example: ``lemma b {x} {a} {} {{N} 9}`` and ``target t {a b} {} {{N} 9}`` give 3.
    """
    declared = LEMMA.findall(certificate) + TARGET.findall(certificate)

    return sum(len(parents.split()) for parents in declared)


def staged(source: Path, name: str, verdict: Path) -> str:
    """Copy a certificate directory and its checker verdict to ``INPUTS/<name>``.

    Args:
        source: Directory with ``certificate.tcl`` and its observers.
        name: Path of the copy below ``INPUTS``.
        verdict: The checker's output for the certificate; tar's clock warnings are dropped.

    Returns:
        The repository-relative path of the copy.
    """
    target = INPUTS / name
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("meta.json", VERDICT))
    lines = [
        line
        for line in verdict.read_text().splitlines()
        if not line.startswith("tar: ")
    ]
    (target / VERDICT).write_text("\n".join(lines) + "\n")

    return str(target)


def previous_size(name: str) -> str:
    """One line with the size of the previous certificate of a benchmark."""
    certificate = (
        PREVIOUS_RUN / "tasks" / name / "certs" / name / CERTIFICATE
    ).read_text()
    verdict = (PREVIOUS_RUN / "tasks" / name / "check" / f"{name}.txt").read_text()
    proof_s = sum(float(seconds) for seconds in NODE_TIME.findall(verdict))

    return (
        f"{len(LEMMA.findall(certificate))} lemmas, {dependencies(certificate)} dependencies, "
        f"{proof_s:.1f} CPU s of node proof time in the checker"
    )


def task(name: str, earlier: dict[str, Any], guides: list[str]) -> dict[str, Any]:
    """The run.json entry of one benchmark.

    Args:
        name: The benchmark.
        earlier: Its entry in the run.json of the 2026-12-10 run.
        guides: Repository-relative paths of the two Ibex certificates.
    """
    previous = staged(
        PREVIOUS_RUN / "tasks" / name / "certs" / name,
        f"{name}/previous_proof",
        PREVIOUS_RUN / "tasks" / name / "check" / f"{name}.txt",
    )

    return {
        "title": earlier["title"],
        "variants": [name],
        "files": [f"data/custom/mul-module/{name}.sv", previous, *guides],
        "baselines": {name: previous_size(name)},
        "context": earlier["context"].replace(REFERENCE_PROOF, "the Ibex proof"),
        "benchmarks": earlier["benchmarks"],
    }


def main() -> None:
    """Stage the inputs and write run.json."""
    earlier_tasks = json.loads((PREVIOUS_RUN / "run.json").read_text())["tasks"]
    guides = [
        staged(ORIGINAL, "ibex_mul_original", ORIGINAL / VERDICT),
        staged(MINIMAL, "ibex_mul_minimal", MINIMAL / VERDICT),
    ]
    tasks = {
        name: task(name, earlier, guides) for name, earlier in earlier_tasks.items()
    }
    run = {
        "dataset": "the module-level multiplier benchmarks (data/custom/mul-module)",
        "prompt": PROMPT,
        "harness": True,
        "hosts": HOSTS,
        "max_per_host": AGENTS_PER_HOST,
        "remote_root": f"~/{RUN}",
        "remote_sources": [
            (
                f"~/{RUN}/benchmark (the benchmark tree: `data/custom/mul-module` holds "
                "the benchmarks, `harness/proof-check` the setup and the checker)"
            )
        ],
        "baseline_source": BASELINE_SOURCE,
        "context": CONTEXT,
        "check": {"tree": "mul-module", "host": CHECK_HOST},
        "tasks": tasks,
    }
    path = Path("results") / RUN / "run.json"
    path.write_text(json.dumps(run, indent=1) + "\n")
    print(f"wrote {path}: {len(tasks)} tasks")


if __name__ == "__main__":
    main()
