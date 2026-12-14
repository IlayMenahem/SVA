# Experiments

```
install.sh   installs EBMC 6.0, the Pi harness, and the Large Lemma Miners benchmarks
ebmc/        EBMC build (hw-cbmc, gitignored) and the recorded setup (setup.json)
pi/          Pi + lean-ctx campaign harness, its config, tests, and validation probes
dag_explorer/  builds the proof DAG website; minimize.py shrinks a proof DAG while every node stays 1-inductive,
               or (timed_sweep.py, --scope timed) keeps its induction depth
rvf_baseline/  plain-Jasper baseline of the riscv-formal hard checks, one session per instance
orchestrate.py  one sandboxed agent per task; each task's certificates are checked by ../harness/proof-check
proof_audit/   certificates extracted from earlier runs' replays, and the audit that checks them
```

Run outputs go in `../results/`, one folder per run (gitignored).

## Install

```sh
./install.sh
```

Needs Homebrew and lean-ctx. Put `OPENROUTER_API_KEY=...` in `pi/.env`.
Benchmarks land in `../data/raw/large-lemma-miners` at the paper's revision.

## Validate and run

```sh
cd pi
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python validation/validate_pi.py
.venv/bin/python campaign.py run --run-root ../../results/<date>-<name>
.venv/bin/python report.py --checkpoint ../../results/<date>-<name>/checkpoint.json
```
