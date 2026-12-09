---
name: accelerate-sva-proofs
description: Accelerate formal proofs of existing SystemVerilog Assertions by composing helper-lemma DAGs, assume-guarantee reasoning, and abstractions. Use for slow or timed-out SVA proofs.
---

# Accelerate SVA proofs

Reduce total CPU time by composing three strategies:

1. **Helper-lemma DAG:** represent proof obligations as nodes, with edges from each obligation to the helpers it assumes.
2. **Assume-guarantee reasoning:** prove local guarantees under interface assumptions, assigning generated assumptions to obligations at their owning scope.
3. **Abstractions:** replace expensive state or logic with a simpler model and add its preservation obligations to the DAG. Common abstractions include cutpoints (stopat), initial value abstraction, counter abstractions, and blackboxing.

## Workflow

1. **Baseline:** Inspect the target's cone, RTL, harness, clock/reset, initial states, parameters, supplied premises, and proof commands. While continuing with the next steps, check that the target isn't trivial with a short recorded run (about 60 s). If it proves, or a counterexample shows it is false, you completed your task.
2. **Bottleneck identification:** Use the baseline run's diagnostics to identify the bottleneck; its CPU time is the baseline CPU time.
3. **Shrink:** If parameters are large, derive a reduced configuration for fast iteration (see [Scaling](#scaling)).
4. **DAG build:** Build a DAG of obligations and abstractions layer by layer, top to bottom, starting with the target. Each layer is a set of obligations and abstractions that can be proved with k-induction (k<=4) assuming only the layers below it; the bottom layer assumes only supplied premises. When a lemma or the target resists proof, hunt for a counterexample (see [Counterexample hunting](#counterexample-hunting)) instead of adding an assumption.
5. **Certificate:** Write the proof at the original parameters as a [certificate](references/certificate.md): each node with the single engine that proved it fastest, assuming only its proved parent lemmas. Run the checker on it yourself. The proof is accepted only if the checker passes the certificate.
6. **Report:** Follow [Evidence and reporting](#evidence-and-reporting).

## Compositions

| Difficulty | Composition | Key obligations |
| --- | --- | --- |
| Induction admits unreachable states | Invariant helpers for bounds, state exclusivity, or pointer/occupancy relations; try the design's own assertions first | Initialization and preservation under transitions. |
| Arithmetic compared across register stages | Symbolic-constant operands (rigid free registers) with a reference model evaluated on them | Every concrete violation maps to an abstract one with the constants set to its operands. |
| Wide arithmetic identity | Bit splitting, MSB first for division, each bit assuming the bits already proved | Every bit proved; the split covers the whole word. |
| Target depends on few control signals | Cut those signals, constrained by a lemma proved on the concrete design | The lemma holds without assuming the target or the cut. |
| Target spans a pipeline or hierarchy boundary | Local guarantees under interface assumptions | Cycle alignment, validity, stalls, flushes, and reset. |
| Expensive logic drives a small interface | Cutpoints constrained by helper contracts | The concrete drivers satisfy the contracts, including temporal correlations. |
| Initial-state detail dominates reasoning | Initial value abstraction that retains relevant relations | The abstract initial set includes every legal concrete initial state and preserves required cross-state relations. |
| Wide counters dominate the cone | Bound/relation helpers, then smaller abstract counters | Wraparound, saturation, enable/reset priority, comparisons, and target-visible behavior. |

## Counterexample hunting

A target that stays undetermined may be false, with a counterexample deeper than bounded model checking reaches, for example after a wide counter wraps.
Hunt for it alongside the DAG build:

- Run deep-trace engines (e.g. Ht, Bm) with a time limit.
- Shrink the parameters that set the depth, such as counter widths or buffer sizes, so the deep behavior becomes shallow, and look for a counterexample there.
- Start from an abstract initial state (initial value abstraction) to reach deep states in few cycles. Then concretize the counterexample: show that its start state is reachable from reset in the original design, by a trace or by an argument from the design, such as a counter that steps by one through every value.
- When an induction step fails, check whether its counterexample state is reachable before excluding it with a helper lemma.

A counterexample whose start state is reachable from reset in the original design shows that the target is false: report it with its trace and the reachability argument, and stop.
Give a false target as a `witness` node of the certificate, so the checker reproduces the counterexample on the unabstracted design.
Never add an assumption that excludes reachable behavior to make the target provable; the only premises of a proof are the benchmark's own. The checker enforces this: it proves every node with only the benchmark's assumes and the node's parent lemmas enabled.

## Scaling

If our module has a large parameter size, we first work on the module with shrunk parameters, writing a proof that will be accepted fast for the original parameters.
Evaluate how a proof or a lemma scales, i.e., how its CPU time grows with parameter size: exponential, polynomial, linear, logarithmic, or constant.
The lower in the hierarchy the CPU time grows, the better.
The scaling of a proof is the sum of the scaling of the lemmas; take into account whether the number of lemmas grows with the parameter size.

Note: we want to minimize the total CPU time (Proof discovery + final validation), so you shouldn't try to check scaling beyond the target's parameter size.

## Symmetries, redundancies, and equivalence of a module to a simpler one

Utilize symmetries, redundancies, and equivalence of a module to a simpler one to get a proof that is accepted fast for the original parameters.
If there is a symmetry, a property can be proved by first proving the symmetry, and then proving the property for one representative of the symmetry class.

Examples:
- Symmetry: an arbiter with N interchangeable requesters, or N identical channels. Prove the target for requester 0 only; it holds for the rest because permuting the indices maps the design, premises, and target onto themselves. Fixed priorities and index-specific reset values break the symmetry. The lemma count no longer grows with N.
- Redundancy: state determined by other state, such as a FIFO `count` that equals `wr_ptr - rd_ptr`, a one-hot copy of a binary-encoded state, lockstep or TMR replicas, or parity bits. Prove the relation as a helper, then cut the redundant register and constrain it with the relation, so the engine reasons about one copy.
- Equivalence: a pipelined or carry-save multiplier against `a * b`, or a clock-gated or retimed block against its plain version. Prove the target on the simple model and, as a separate node, that the two agree on every signal the target reads, including latency.
- Symmetry, redundancy, and equivalence: data integrity of an N-entry, W-bit memory. Entries are interchangeable, so watch one symbolic address; data is moved without being inspected, so track one symbolic bit; unwatched entries and bits cannot affect the target, so cut them. The memory is then equivalent to a 1-bit register for the watched address, and CPU time is constant in N and W.

## Evidence and reporting

Hand in the proof as a [certificate](references/certificate.md); the checker's verdict on it is the result.

Write every report, for one task or for a suite of tasks, in the [report format](references/reporting.md).

Report the dependency DAG, abstractions, and the check command.
Include a render of the proof DAG: a diagram with one node per obligation and an edge from each obligation to every helper it assumes, with abstractions marked on the obligations they apply to.

The report's headline table should list the following statistics:
- Whether the target was proved
- Agent time cost: the API cost, or an estimate from API pricing and token usage.
- wall time: the total time from the start of your run to the end of your own check of the certificate, or of the baseline if it settles the target.
- discovery CPU time (including failed attempts and baseline acquisition)
- proof CPU time (including helpers and preservation obligations).
- number of verifier calls
- Proof DAG size and depth, and number of abstractions

## General advice and notes

- Time-limit each lemma proof attempt; with the right assumptions and abstractions, each lemma should prove within seconds to minutes.
- Use free variables and bit splitting to simplify proofs and let the proof engine do its optimizations. Bit splitting can allow for parallelization.
- Schedule obligations by expected payoff, running the prover on several in parallel.
- Different helper lemmas can have its own abstractions and be proved with a different proof engine.
