# Report format

Every report uses the layout below: a report of one task, and a suite report that summarizes several tasks.
Fill the template, keep its section order and table shapes, and drop a section only when it has nothing to say.
Never drop the DAGs section: every report, including the final suite report, shows the proof DAG of every task it covers.

## Template

````markdown
# <task or suite>: accelerated <verifier> proofs (<YYYY-MM-DD>)

<One sentence: the agent (model, effort), the skill, the verifier and its version, and the reference the times are compared with.>

<One sentence with the finding to remember, such as the share of CPU spent on the final check.>

## Headline

Run summary
| | |
|---|---|
| Proved | **<proved>/<total> instances**, unbounded; the checker passed every certificate |
| Run wall time | <min> |
| Agent cost | **$<cost>** (<billed or estimated>) |
| Total CPU | **<s>** |
| Discovery CPU | <s> |
| Proof (check) CPU | **<s>** |
| Verifier calls | <n> |
| DAG (nodes / depth) | <n> / <d> |
| Abstractions used | <list, or "none; every proof is a helper-lemma DAG"> |

## Per task

Key
Task: <what a row is>.
Reference: <where the reference times come from>.
Total CPU: Total CPU time the agent took to find the proof.
Proof CPU: The CPU time the verifier takes to check the proof.
DAG (nodes / depth): the dimensions of the proof DAG
Agent wall: The time the agent took from reading the assert and design, to the certification of its proof.

"Trivial" means the verifier proved the target within 60 seconds.

| Task (instances) | Reference (s) | Total CPU | Proof CPU | DAG (nodes / depth) | Agent wall | Billed |
|---|---|---|---|---|---|---|
| buffer (32/64/128) | 188 / 435 / TO | 3,391.9 | 63.1 (2.1 / 9.7 / 51.3) | 2 / 2 | 1,749 s | $1.46 |
| dp | 6 | 2.9 | 0.9 | 1 (trivial, Hp) | 183 s | $0.68 |

## What the proofs look like

- **<Proof category>**: <what its proofs have in common>
  - <task> (<the lemma that carries the proof>)
- Engines: <which engine proved which nodes fastest, and which timed out>.

## DAGs

In this section we visualize the DAGs of the proofs, as given by each task's `certs/*/certificate.tcl`.
An arrow points from a lemma to the node that assumes it, so the target is at the top.
Statements are abbreviated and omit the clock and the `disable iff (rst)` clause.

### <task> <instances>

<One sentence defining the abbreviations used in the diagram.>

```mermaid
flowchart BT
  rng["rng: ∀i: ranks[i] < N"]
  dist["dist: ∀i < j: ranks[i] ≠ ranks[j]"]
  d_k[["d_k (×D): one node per slot"]]
  target["target: chosen ∧ grant[a] → ¬req[b] ∨ ranks[a] < ranks[b]"]
  rng --> dist
  rng --> target
  dist --> target
  d_k --> target
```

## Check

<The check commands, and where the certificates and verdicts are stored.>

## Notes

### <Topic>
````

## Rules

- **Headline:** a two-column table with an empty header row, holding the statistics required by the skill. Bold the values a reader looks for first.
- **Per task:** one row per task in a suite report, one row per instance in a task report. A `Key` defines every column before the table. Separate the values of a parameter sweep with ` / `, write `TO` for a timeout, and use thousands separators.
- **What the proofs look like:** classify the proofs, one bullet per category with a bold name, and name the lemma that carries each proof.
- **DAGs:** required in every report. A suite report draws the DAG of every task it summarizes, rebuilt from that task's certificates; pointing to the task reports is not enough.
  - One `###` subsection and one `flowchart BT` per proof, with node ids taken from the certificate.
  - Label each node `id: statement`, abbreviated with `≤ ≠ ∧ ∨ ¬ → ∀ ∃`.
  - Draw a family of lemmas as a single `[[id (×N): statement]]` node.
  - Mark an abstraction on the obligation it applies to, as a last label line `abs: <kind> <signal>`.
  - Instances that share a DAG shape share one diagram, with a table of their parameters below it.
  - Single-node proofs and flat DAGs of leaf lemmas go in a table (`Task | Target | Leaf lemmas`) with one example diagram.
- **Check:** only in a task report.
- Take every status and proof time from the checker's verdicts, every other number from the logs, and say where one is missing.
