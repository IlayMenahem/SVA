# Certificate and check

The result of a task is one certificate per benchmark: `certs/<benchmark>/certificate.tcl`.
A checker proves every node of it again, on sources you cannot change, and its verdict is the
task's result. The format and what a passing verdict means are in the
[checker's README](../../proof-check/README.md).

## Write the certificate

- Give every helper lemma as a `lemma` line with its parents, and every assert target of the
  benchmark as a `target` line. A cover target, or an assert target you found false, gets a
  `witness` line.
- List parents before children. A node may assume only its parent lemmas and the benchmark's
  own assumes. The checker enables exactly those and fails the node otherwise, so an assumption
  the proof needs must itself be a lemma that is proven from the benchmark's assumes.
- A proof may use cutpoints, initial-value abstraction and counter abstraction, per node. A
  witness may use extra constraints and no abstraction.
- State that lemmas need beyond the design goes in an observer file beside the certificate.
  An observer may read any design signal. It may not add an assume, an assert or a cover, and
  it may not drive a design signal, redefine a design module or change a design parameter.
- Give each node the one engine that proved it fastest and a time limit in seconds.

## Check it yourself

`CONTEXT.md` gives the benchmark tree on the host and each benchmark's setup script and
settings. Run the same checker through `jgu`:

```sh
jgu run --run check-001 --timeout 3600 --tcl proof-check/self_check.tcl \
    --sync proof-check --sync certs/<benchmark> --env BENCHMARK=<tree on the host> \
    --env SETUP=<setup script> --env CERT=certs/<benchmark> [--env NAME=VALUE]...
```

The verdict is `jgu-runs/check-001/out/verdict.txt`: `VERDICT PASS`, or `VERDICT FAIL` with
the reason, then the benchmark's assumes and targets and one line per node. No `verdict.txt`
means the checker stopped on an error; read `jg.log`.

## The check that counts

After you finish, the orchestrator runs the checker on a host that runs nothing else, with the
checker and the sources taken from a pinned git tree. Only that verdict is reported. Its proof
times are the proof CPU time of the task.
