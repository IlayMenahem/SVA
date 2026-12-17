#!/usr/bin/env python3.12
"""Compare Claude with and without the harness on the tasks of a previous run, then report.

The three ways compared are Plain Jasper (the previous run's reference baselines, never re-run),
Claude with the harness (the accelerate-sva-proofs skill and jasper-utils) and Claude without it.

Usage, from experiments/:

    nohup ./compare.py ../results/<run> --from ../results/<previous run> > ../results/<run>/compare.out 2>&1 &
    ./compare.py ../results/<run>                       # restart: keeps run.json files and live runs
    ./compare.py ../results/<run> --from ../results/<prev> --hosts vlsi-72 vlsi-75 --prepare-only

The first call copies dataset, tasks (with their merged sweeps and baselines), hosts,
max_per_host, remote_sources, baseline_source and context from <previous run>/run.json, and
writes two orchestrate.py runs that differ only in harness, prompt and remote_root:

    <run>/harness/run.json   harness true,  prompts/harness.md, remote root ~/<run name>/harness
    <run>/plain/run.json     harness false, prompts/plain.md,   remote root ~/<run name>/plain

The previous run's backend, model, effort and prompt are dropped, so the orchestrate.py defaults
apply. Both runs list the tasks in the same order, so each task runs on the same host in both.

The two orchestrators run at the same time, each with its own usage pauses and suite report.
max_per_host applies per run, so a host carries up to twice that many agents; 2 per run is a
sane value. A dead orchestrator of an unfinished run is restarted (it adopts its state.json).
When both runs are finished, one Claude agent reads <run>/ and writes COMPARISON.md; its
transcript is comparison.log.jsonl and its prompt comparison_prompt.md. Events go to
<run>/events.log.

Errors: FileExistsError when --from is given but the run already has run.json files,
ValueError when neither exists or --hosts comes without --from, RuntimeError when an orchestrator exits with an error or the
comparison agent runs out of launches, plus the errors of orchestrate.load_run.
"""

import argparse
import json
import subprocess
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import orchestrate as orch

HERE: Path = Path(__file__).resolve().parent
ARMS: Mapping[str, bool] = {"harness": True, "plain": False}
COPIED_KEYS: tuple[str, ...] = (
    "dataset",
    "tasks",
    "hosts",
    "max_per_host",
    "remote_sources",
    "baseline_source",
    "context",
)
COMPARISON: str = "_comparison"

COMPARISON_PROMPT: str = """This directory holds a comparison on {dataset} of three ways to prove its asserts:
1. Plain Jasper: the reference baselines given in harness/run.json (described by its baseline_source); no agent ran them.
2. Claude with the harness: harness/, an experiments/orchestrate.py run whose agents had the accelerate-sva-proofs skill and jasper-utils.
3. Claude without the harness: plain/, the same tasks, hosts, model and effort, without the skill or jasper-utils.
The two runs ran at the same time, each task on the same host in both. Each run.json holds its prompt.

Each of harness/ and plain/ has SUITE_REPORT.md (its suite agent's summary; missing if that agent failed), run.json, state.json (status, launches, agent_wall_s), events.log (starts with the repository commit, launches, usage pauses, host outages) and tasks/<experiment>/ with REPORT.md, prompt.md, CONTEXT.md and log.jsonl, the agent's transcript. {log_note}

Write COMPARISON.md in this directory:
- Setup: dates, model and effort, the two prompts, hosts, repository commit, and how the benchmarks were merged into experiments.
- The main finding in one or two sentences.
- A table with one row per experiment: the Plain Jasper reference, then for each Claude run the final status, total Jasper CPU, proof (replay) CPU, DAG nodes / depth, agent wall time and cost. Separate the values of a sweep with ` / `, write TO for a timeout, and end with the totals of each run.
- How the proofs differ: methods, lemmas, abstractions and DAG shapes where the two runs differ, and every target one run proved and the other did not.
- Caveats: the reference's machine and unit against the agents' CPU seconds on the vlsi hosts, pauses, outages, failed experiments, and any claim in a report that its own evidence does not support.
Take every number from the files in this directory; where a SUITE_REPORT.md disagrees with a task's REPORT.md or logs, use the latter and say so, and say where a number is missing. Read only files inside this directory.
"""


def write_arms(run_dir: Path, prev_dir: Path, hosts: list[str] | None) -> None:
    """Write <run_dir>/<arm>/run.json for every arm from <prev_dir>/run.json.

    hosts, when given, replaces the previous run's hosts.
    """
    prev: dict[str, Any] = json.loads((prev_dir / "run.json").read_text())
    base = {k: prev[k] for k in COPIED_KEYS if k in prev}
    if hosts:
        base["hosts"] = hosts
    for arm, harness in ARMS.items():
        spec = {
            **base,
            "prompt": (HERE / "prompts" / f"{arm}.md").read_text().strip(),
            "harness": harness,
            "remote_root": f"~/{run_dir.name}/{arm}",
        }
        (run_dir / arm).mkdir(parents=True, exist_ok=True)
        (run_dir / arm / "run.json").write_text(json.dumps(spec, indent=2) + "\n")


def arm_finished(arm_dir: Path) -> bool:
    """True when every task of the arm and its suite agent are done or failed."""
    run = orch.load_run(arm_dir)
    records = orch.load_state(run).get("agents", {})
    return all(
        records.get(name, {}).get("status") in orch.FINISHED
        for name in [*run.tasks, orch.SUITE]
    )


def start_orchestrator(arm_dir: Path) -> subprocess.Popen[bytes]:
    """Start orchestrate.py on the arm, detached, appending to its orchestrator.out."""
    with (arm_dir / "orchestrator.out").open("a") as out:
        return subprocess.Popen(
            [str(HERE / "orchestrate.py"), str(arm_dir)],
            cwd=HERE,
            stdout=out,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )


def run_arms(top: orch.Run) -> None:
    """Keep one orchestrator per unfinished arm alive until both arms are finished.

    Raises RuntimeError when an orchestrator started here exits with an error.
    """
    procs: dict[str, subprocess.Popen[bytes]] = {}
    while True:
        pending = [a for a in ARMS if not arm_finished(top.dir / a)]
        if not pending:
            orch.log(top, "both runs finished")
            return
        for arm in pending:
            proc = procs.get(arm)
            if proc is not None and proc.poll() is None:
                continue
            if proc is not None and proc.returncode != 0:
                raise RuntimeError(
                    f"orchestrator of {arm} exited with {proc.returncode}; "
                    f"see {top.dir / arm / 'orchestrator.out'}"
                )
            if orch.orchestrator_pid(top.dir / arm) is None:
                procs[arm] = start_orchestrator(top.dir / arm)
                orch.log(top, f"start orchestrator {arm} pid={procs[arm].pid}")
        time.sleep(orch.POLL_S)


def wait_for_usage(top: orch.Run) -> None:
    """Return once the 5-hour usage is below PAUSE_AT, polling every USAGE_POLL_S seconds."""
    while True:
        usage = orch.five_hour_usage(top)
        if usage is not None and usage[0] < orch.PAUSE_AT:
            return
        if usage is not None:
            orch.log(top, f"usage {usage[0]}% >= {orch.PAUSE_AT}%, waiting")
        time.sleep(orch.USAGE_POLL_S)


def run_comparison(top: orch.Run) -> None:
    """Run the comparison agent until it writes COMPARISON.md and ends without an API error.

    Raises RuntimeError after MAX_LAUNCHES launches without that.
    """
    ag = orch.Agent(
        name=COMPARISON,
        cwd=top.dir,
        prompt=top.dir / "comparison_prompt.md",
        log=top.dir / "comparison.log.jsonl",
        report=top.dir / "COMPARISON.md",
        host=None,
        jgu_root=None,
        settings=None,
    )
    ag.prompt.write_text(
        COMPARISON_PROMPT.format(
            dataset=top.dataset, log_note=orch.SUITE_LOG_NOTES[top.backend]
        )
    )
    for launch in range(1, orch.MAX_LAUNCHES + 1):
        if ag.report.exists() and orch.last_result_ok(ag):
            orch.log(top, f"comparison done: {ag.report}")
            return
        wait_for_usage(top)
        sid = orch.session_id(ag)
        orch.log(top, f"launch comparison resume={bool(sid)} launch#{launch}")
        with ag.log.open("a") as out:
            subprocess.run(
                orch.build_cmd(top, ag, sid, None),
                cwd=ag.cwd,
                stdout=out,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=orch.agent_env(top, ag),
                check=False,
            )
    if not (ag.report.exists() and orch.last_result_ok(ag)):
        raise RuntimeError(
            f"comparison agent failed after {orch.MAX_LAUNCHES} launches"
        )
    orch.log(top, f"comparison done: {ag.report}")


def parse_args() -> argparse.Namespace:
    """Command-line arguments: run_dir, --from, --hosts and --prepare-only."""
    parser = argparse.ArgumentParser(
        description="Run Claude with and without the harness, then write COMPARISON.md."
    )
    parser.add_argument("run_dir", type=Path, help="comparison run directory")
    parser.add_argument(
        "--from",
        dest="prev",
        type=Path,
        help="previous run whose run.json gives the tasks and baselines",
    )
    parser.add_argument("--hosts", nargs="+", help="replace the previous run's hosts")
    parser.add_argument(
        "--prepare-only", action="store_true", help="build both runs' tasks/ and exit"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    run_dir: Path = args.run_dir.resolve()
    written = [a for a in ARMS if (run_dir / a / "run.json").exists()]
    if args.prev and written:
        raise FileExistsError(
            f"{run_dir} already has run.json for {written}; drop --from"
        )
    if args.hosts and not args.prev:
        raise ValueError("--hosts needs --from; edit the run.json files instead")
    if not args.prev and len(written) < len(ARMS):
        raise ValueError(f"{run_dir} has no run.json for every arm; pass --from")
    if args.prev:
        write_arms(run_dir, args.prev.resolve(), args.hosts)

    runs = {arm: orch.load_run(run_dir / arm) for arm in ARMS}
    if args.prepare_only:
        for run in runs.values():
            for task in run.tasks.values():
                orch.prepare_task(run, task)
        print(f"prepared {', '.join(ARMS)} in {run_dir}")
        return

    top = replace(runs["harness"], dir=run_dir)
    orch.log(top, f"compare up {orch.provenance()} arms={list(ARMS)}")
    run_arms(top)
    run_comparison(top)


if __name__ == "__main__":
    main()
