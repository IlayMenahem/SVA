import json, sys
RUN = "2026-12-10-claude-opus55-mul-module"
REF = "results/2026-12-08-proof-audit/certs/rvf-ibex/insn_mul_ch0"
baselines = json.load(open(sys.argv[1])) if len(sys.argv) > 1 else {}
benches = {
 "ibex_fast": ("Ibex `ibex_multdiv_fast` (RV32MFast; the same file as OpenTitan's vendored Ibex)",
   "Same multiplier as the reference proof (17x17 multiply-accumulate over the ALBL/ALBH/AHBL states); only the surroundings differ."),
 "ibex_single_cycle": ("Ibex `ibex_multdiv_fast` with RV32MSingleCycle",
   "Three 16x16 products in one cycle, in the same file as the reference proof's multiplier."),
 "zeroriscy_fast": ("zero-riscy `zeroriscy_multdiv_fast`",
   "Ibex's ancestor: the same 17x17 multiply-accumulate state machine as the reference proof."),
 "ibex_slow": ("Ibex `ibex_multdiv_slow` (RV32MSlow)",
   "Iterative shift-and-add through the ALU adder, one partial-product row per cycle."),
 "zeroriscy_slow": ("zero-riscy `zeroriscy_multdiv_slow`",
   "Iterative shift-and-add through the ALU adder, one partial-product row per cycle."),
 "picorv32_pcpi_mul": ("PicoRV32 `picorv32_pcpi_mul`",
   "Iterative shift-and-add, one row per cycle, into a carry-save accumulator (rd, rdx)."),
 "bsg_imul_iterative": ("BaseJump STL `bsg_imul_iterative`",
   "Iterative shift-and-add, one row per cycle, with operand and result negation steps for signed operands."),
 "bsg_mul_array": ("BaseJump STL `bsg_mul_array` (32-bit, 3 pipeline stages)",
   "Array multiplier: one ripple-carry row per partial product, pipeline registers after rows 7, 15 and 23."),
}
context = f"""## The task
- The benchmark is one SystemVerilog file, `bench/<benchmark>.sv`, also at `~/{RUN}/benchmark/data/custom/mul-module/<benchmark>.sv`. Its top module `mul_bench` drives the multiplier the way its core does and declares `property prop`; the comment above `mul_bench` states the environment and the property. The benchmark has no assumes.
- The setup is `harness/proof-check/setup_lrgmin.tcl` of the benchmark tree `~/{RUN}/benchmark`, run with `CHECK_BENCH=data/custom/mul-module/<benchmark>.sv`: it asserts `prop` as the target `mul_bench.target`, elaborates without blackboxes, and uses the input `rst` as the reset (high in the reset phase, low afterwards); registers without a reset start with any value.
- The unaccelerated reference is: the setup, then one `prove` of the target with Jasper's automatic engines and a 900 s limit. Its result is under "Reference baseline"; do not run it yourself.
- Your certificate must prove `mul_bench.target` in that setup. Every fact you use must be a lemma of the certificate that is proven from the benchmark.
- If the target is false as stated, certify the counterexample with a `witness` line and stop. Do not add a premise to make it provable.

## Starting point: a proof of the Ibex multiplier
`bench/insn_mul_ch0/` is a certificate that passed the checker for the riscv-formal check `insn_mul` on the Ibex core (RV32MFast): `certificate.tcl`, its observer `aux_observer.sv` and the checker's verdict `check.txt`. It was made at the core level, so its signal paths and its core-level lemmas do not apply here. Its arithmetic is the part to reuse:
- `ts_*`: a ladder over the bits of rs1 that proves the specification's `rs1 * rs2` equal to Ibex's decomposition into 17x17 signed products, each written as a sum of shifted rows (`r17`, `rtl_mull` in the observer). Each step adds one row and is a small proof.
- `tr_*`: the same kind of ladder proving the RTL's 17x17 `*` equal to its row sum.
- `o_*`, `r_*`, `v_*`, `rt*`, `b*`: delay lines and state lemmas that tie each multiplier state to the operand halves and the accumulator, and the per-bit match of the specification's rows to the RTL's.
The task is to carry this proof over to the design of this benchmark.
"""
tasks = {}
for name, (title, design) in benches.items():
    tasks[name] = {
        "title": f"the module-level multiplier benchmark `{name}` ({title})",
        "variants": [name],
        "files": [f"data/custom/mul-module/{name}.sv", REF],
        "baselines": {name: baselines.get(name, "not measured")},
        "context": f"## This benchmark\n`{name}`: {title}. {design}\n",
        "benchmarks": {name: {"setup": "harness/proof-check/setup_lrgmin.tcl",
                              "settings": [f"CHECK_BENCH=data/custom/mul-module/{name}.sv"]}},
    }
run = {
 "dataset": "the module-level multiplier benchmarks (data/custom/mul-module)",
 "prompt": open("experiments/prompts/harness.md").read().strip(),
 "harness": True,
 "hosts": ["vlsi-71", "vlsi-72", "vlsi-77"],
 "max_per_host": 3,
 "remote_root": f"~/{RUN}",
 "remote_sources": [f"~/{RUN}/benchmark (the benchmark tree: `data/custom/mul-module` holds the benchmarks, `harness/proof-check` the setup and the checker)"],
 "baseline_source": "Plain JasperGold 2024.06 (no agent) on vlsi-77, 2026-12-10: the setup, then one prove of the target in automatic engine mode with a 900 s prove time limit. Depth is Jasper's bounded-proof min_length.",
 "context": context,
 "check": {"tree": "mul-module", "host": "vlsi-75"},
 "tasks": tasks,
}
json.dump(run, open(f"results/{RUN}/run.json", "w"), indent=1)
print("written")
