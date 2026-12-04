# riscv-formal plain-Jasper baseline

`run_baseline.py` runs one JasperGold session per instance of each core's riscv-formal harness
(`harness/riscv-formal`) and writes the results per core. No agent is involved: each session sets up
the instance and runs one `prove` of all its targets in Jasper's automatic engine mode, with a prove
time limit (default 900 s). Elaboration is outside the limit and is reported as `setup_s`.

## Setup (once)

The remote workspace (`--remote-root`, default `~/rvf_baseline_1202` on the vlsi hosts, shared home)
must contain the read-only sources:

```
src/riscv-formal   YosysHQ/riscv-formal @c992aa61
src/ibex           lowRISC/ibex @4dd3932a (CHERIoT-merged snapshot)
src/picorv32       picorv32.v from YosysHQ/picorv32 @ef203c2b
src/toooba         Verilog_RTL/ and bsc_lib/ from harness/riscv-formal/cores/toooba/build_verilog.sh
```

A Toooba session needs about 10 GB of memory and 1 min of elaboration, and its prove wall time can exceed
the limit (a 120 s limit gave about 260 s).

Generate the harnesses into the run directory (from the repository root):

```sh
RUN=results/2026-12-02-rvf-baseline
for core in nerv ibex picorv32 toooba; do
  python3.12 harness/riscv-formal/gen_harness.py --core $core \
      --rvf-src <local riscv-formal checkout @c992aa61> --out $RUN/harness/$core
done
```

## Run

```sh
nohup python3.12 experiments/rvf_baseline/run_baseline.py --run-dir $RUN \
    --cores nerv,ibex,picorv32,toooba > $RUN/driver.out 2>&1 &
```

For long runs, start the driver on a vlsi host rather than the Mac, so the run does not stop when the
Mac sleeps or loses its connection: copy `experiments/rvf_baseline`, `harness/jasper-utils` and the
run directory there (e.g. `~/rvf_driver/SVA`), start it in `tmux` with `python3.12` (the vlsi
`~/.ssh/config` names the hosts), and copy the run directory back when it finishes. tmux runs its
command with csh, so put the redirections in an `sh` script.

Defaults: `--time-limit 900`, session wall limit 900 + `--setup-allowance 1800` s, hosts
`vlsi,vlsi-72,vlsi-75,vlsi-77`, `--slots 3` sessions per host, and a wait while a host has less than
`--min-mem-gb 8` available. It uploads `$RUN/harness` first (`--no-push` skips that). A rerun skips
instances already recorded; `--rerun-errors` repeats the ones without a result, `--only a,b` restricts
the instances. When the ssh connection of a running session drops, the driver waits for the remote
session (`jgu wait --fetch`, retried while the host is unreachable) instead of recording an error.

## Reusing results after a harness change

Regenerate the harnesses into a new run directory, then copy the results of instances whose generated
inputs did not change (see the docstring of `reuse_results.py` for what counts as unchanged):

```sh
python3.12 experiments/rvf_baseline/reuse_results.py --old <earlier run dir> --new $RUN \
    --cores nerv,ibex,picorv32,toooba --reviewed common.tcl,wrapper.sv
```

`--reviewed` names core-level files whose changes were checked by hand to leave the other instances
unchanged; any other changed core-level file stops the script. The reused instances are listed in
`$RUN/reused.json`, and `run_baseline.py` then runs only the rest.

## Outputs (in the run directory)

- `<core>.csv`: one row per target property, with its instance's columns.
- `<core>.json`: `groups` (verdict counts per property group) and `instances` (one record per session,
  properties nested).
- `<core>.jsonl`: the raw records, appended as sessions finish.
- `jgu-runs/<core>-<instance>-r<n>/`: `jg.log`, `time.txt`, `cpu_sample.txt` of each session.

Instance `verdict`: `proven` (every target proven or covered), `falsified` (a cex or an unreachable
cover), `undetermined`, `timeout` (killed at the session wall limit before any result) or `error` (no
result; `error` holds the first Jasper error line). Columns: `group` (number in
`data/riscv-formal-hard-checks.md`), `setup_s`, `prove_wall_s`, `session_wall_s`, `cpu_s` (jgu's
`effective_cpu_s`), and per property `status`, `engine`, `property_time_s`, `min_length`, `max_length`.
