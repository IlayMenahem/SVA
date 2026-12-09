# proof-check

An independent checker for the proofs that agents produce. An agent hands in a **certificate**:
a data file that names lemmas, their parents and the abstractions each node uses. The checker
re-proves every node with Jasper on sources taken from one git tree, and nothing else the agent
wrote is read or run.

## What a PASS verdict means

For the benchmark fixed by the setup script and the git tree:

- Every assert target is proven, every cover target is reached, and every target claimed false
  has a counterexample.
- Each proof used only the benchmark's own assumes and the node's declared parent lemmas, each of
  which was proven earlier in the same way. Jasper's list of enabled assumes is read back before
  every prove and must equal exactly that set.
- A proof may use over-approximations only: cutpoints, initial-value abstraction and counter
  abstraction. A cover or counterexample may use under-approximations only: extra assumes on the
  unabstracted design.
- An observer file changes nothing the benchmark depends on. The benchmark is set up without
  the observers and again with them, and both setups must give the same assumes and targets
  and, for every signal in the fan-in cone of those, the same drivers, fan-in and kind, and
  the same parameters of every design instance.
- The design, the properties and the checker come from the git tree, and no shipped file
  changed while Jasper ran.

Trusted without checking: Jasper, the shell tools, and the benchmark content in the tree (RTL,
riscv-formal checkers, the wrapper). No file an agent wrote needs to be read.

## Code to read

These five files are everything that decides a verdict. `tests/test_line_budget.py` keeps their
code under 250 lines.

| File | Role |
|---|---|
| `check.tcl` | The checker; runs inside Jasper. |
| `run_check.sh` | Ships one git tree and a batch of certificates to a new directory on the host. |
| `remote_check.sh` | Runs one Jasper per certificate there with a clean environment; voids the batch on tampering. |
| `setup_lrgmin.tcl` | Benchmark setup of a Large Lemma Miners hard bench. |
| `../riscv-formal/common.tcl` | Benchmark setup of a riscv-formal instance. |

The other files decide nothing about a verdict:

| File | Role |
|---|---|
| `batch.py` | Writes the batch directory `run_check.sh` ships and splits its output per job. |
| `benchmark_tree.py` | Writes the git tree a check ships and keeps it as `refs/proof-check/<name>`; list it with `git ls-tree -r`. |
| `self_check.tcl` | Lets an agent run `check.tcl` through `jgu` before it hands a certificate in. |

## Benchmark setup scripts

A setup script must elaborate with `-disable_auto_bbox`. Jasper otherwise blackboxes wide
multipliers, dividers and arrays, which is an over-approximation that a cover or a
counterexample may not rest on.

## Certificate

`certificate.tcl` holds one Tcl list per line, parents before children. It is parsed as data;
a backslash or a non-printable character is refused.

```
aux     {aux_hist.sv}
lemma   le9 {q <= 4'd9} {} {} {Hp 60}
lemma   prev9 {##1 hist.prev <= 4'd9} {le9} {} {Hp 60}
target  never12 {prev9 le9} {stopat q} {Hp 60}
witness reach9 {en} {Ht 60}
witness never5 {} {Ht 60}
```

| Entry | Fields | Claim |
|---|---|---|
| `aux` | observer files, first line only | none |
| `lemma` | name, expression, parents, abstractions, `{engine seconds}` | the expression is proven |
| `target` | assert target, parents, abstractions, `{engine seconds}` | the target is proven |
| `witness` | target, constraint expressions, `{engine seconds}` | a cover target is reached, or an assert target has a counterexample |

- `engine` is one Jasper engine name, or several separated by spaces inside braces
  (`{{Hp N} 900}`).
- Abstractions are pairs of a kind and a signal: `stopat`, `iva` (`abstract -init_value`) or
  `counter` (`abstract -counter`). They last for that node only. The clock and the reset may not
  be abstracted.
- Parents are lemmas only. Every target of the benchmark needs exactly one node.
- An observer is a SystemVerilog file beside the certificate that adds state for lemmas to refer
  to, usually a module bound into the design. It may hold any SystemVerilog and may read any
  design signal. The certificate is refused when its observers add an assume, an assert or a
  cover, or change how any signal that an assume or a target depends on is driven: a new
  driver, a redefined module, a changed parameter.

## Running

```sh
sh harness/proof-check/run_check.sh <host> <tree> <batch-dir>
```

The batch directory holds a file `jobs` and one directory per job, named by the job's line
number in `jobs` and holding `certificate.tcl` with its observers. A `jobs` line is the
benchmark setup script, a path in the tree, followed by its `NAME=VALUE` settings.
`batch.py` writes such a directory.

The tree is shipped whole, so pass a tree that holds only the checker and the benchmark
(`benchmark_tree.py`; `experiments/proof_audit/build_trees.sh` builds the four used so far).
All jobs of a batch run at the same time, each in its own Jasper session, so the batch size
bounds the memory and the licenses used. Output:

```
TREE 59848c0add5efd6260e4b37db1bb350d359aa757
WORK vlsi-77:/tmp/proof-check.Oa71VwJM
CHECK 1 harness/proof-check/setup_lrgmin.tcl CHECK_BENCH=data/custom/lrgmin-hard/ex15_ebmc.sv
VERDICT PASS
BENCHMARK ex15.target assert 0 target
NODE l_xn proven time_s=0.0022 with=
NODE ex15.target proven time_s=0.0035 with=l_xn__twin,l_mx__twin,l_done__twin
CHECK 2 harness/proof-check/setup_lrgmin.tcl CHECK_BENCH=data/custom/lrgmin-hard/ex3_ebmc.sv
VERDICT FAIL ...
```

A `CHECK` line gives a job's number, setup and settings; the lines after it are that job's
verdict. `BENCHMARK` lines give the name, type, disabled flag and expression of each benchmark
assume and target. `NODE` lines give the status Jasper reported, its proof time and the
assumes that were enabled besides the benchmark's.

Every check of a batch is void (`VERDICT FAIL`) when the user that runs it has a process
outside the batch's own ssh session, a cron entry or an `at` job on the host. That includes an
interactive login of the same user, for example to watch `top`. Run one batch at a time on a
host used for nothing else.

## Tests

```sh
python3.12 -m unittest discover -s harness/proof-check/tests
PROOF_CHECK_HOST=vlsi-77 python3.12 -m unittest discover -s harness/proof-check/tests
```

The second form runs the 28 certificates of `tests/toy/cases` through real Jasper (under a
minute) and checks each verdict against `tests/toy/expected.tsv`, then checks that an edited
file, a foreign process, a verdict file shipped with a certificate and an unsafe argument each
stop a check.
