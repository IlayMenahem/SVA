#!/usr/bin/env python3.12
"""Run one headless agent (Claude Code or agy) per task of a run, then one agent that writes the suite report.

A comparison of Claude with and without the harness runs two of these at once; see compare.py.

Usage, from experiments/ after writing ../results/<run>/run.json:

    nohup ./orchestrate.py ../results/<run> > ../results/<run>/orchestrator.out 2>&1 &
    ./orchestrate.py ../results/<run> --prepare-only   # build tasks/ only, launch nothing
    ./orchestrate.py ../results/<run> buffer ex1       # only tasks whose names start with these

run.json (the # notes are explanation, not JSON; only dataset, prompt, remote_root and tasks
are required):

    {
      "dataset": "Large Lemma Miners (hard subset)",   # fills <Dataset name>
      "prompt": "... in <Task name> from <Dataset name> ... use \\"ssh <Host>\\" ...",  # prompts/*.md
      "backend": "claude",                              # "claude" (default) or "agy"
      "model": "claude-opus-5-5",                       # default per backend
      "effort": "high",                                 # default per backend
      "harness": true,                                  # default; false: no skill, no jasper-utils,
                                                        # and no context may mention them
      "hosts": ["vlsi", "vlsi-72"],                     # default ["vlsi"]; tasks go round-robin
      "max_per_host": 3,                                # default; the other tasks queue
      "remote_root": "~/llm_hard_1101",                 # task t works in <remote_root>/t
      "remote_sources": ["~/src/ibex (lowRISC/ibex @4dd3932a)"],  # read-only shared inputs
      "baseline_source": "Who measured the baselines, on what machine, unit and time limit.",
      "context": "Markdown appended to every CONTEXT.md.",
      "tasks": {
        "buffer": {
          "title": "buffer",                            # fills <Task name>; default: the key
          "variants": ["buffer_32", "buffer_64"],       # sizes merged into one sweep; default [key]
          "files": ["data/raw/.../buffer_32.sv"],   # repo-relative files or dirs copied to bench/
          "baselines": {"buffer_32": "12.1 s"},         # previous results; agents never re-run them
          "host": "vlsi",                               # default: round-robin over hosts
          "context": "Markdown appended to this task's CONTEXT.md."
        }
      }
    }

Each task directory results/<run>/tasks/<task>/ gets bench/, prompt.md (the run prompt with its
placeholders filled, plus the isolation and reporting rules), CONTEXT.md and, when harness is
true, copies of harness/accelerate-sva-proofs/ and harness/jasper-utils/. The agent writes log.jsonl (its
transcript) and REPORT.md there.

Scheduling: at most max_per_host agents run per host, and resumed agents go before fresh ones.
The 5-hour usage is fetched every USAGE_POLL_S seconds, because the endpoint answers 429 at 60 s.
At PAUSE_AT percent every agent is stopped, and each is resumed by session id after the window
resets. Nothing launches while the usage fetch has failed for USAGE_STALE_S, since the network is
then likely down. A host whose ssh port stays closed for HOST_DOWN_PAUSE_S has its agents paused;
they are resumed with an outage note once the port opens. An agent is done when REPORT.md exists
and its last result is not an API error. Otherwise it is resumed, up to MAX_LAUNCHES launches
in all. When every task of run.json is finished, a suite agent reads the run directory and writes
SUITE_REPORT.md. The orchestrator then exits.

The run directory also holds state.json (adopted on restart), events.log, orchestrator.pid
(a second orchestrator on the same run exits while this pid lives), .bin/python3 (a python3.12
shim that jasper-utils needs), reporting.md (the suite report's format), suite_prompt.md and
suite.log.jsonl.

Errors: ValueError for a malformed run.json, RuntimeError when another orchestrator runs on
the run, FileNotFoundError for a missing design file or a
missing python3.12, and subprocess.CalledProcessError when git or the keychain lookup fails.
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import time
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO: Path = Path(__file__).resolve().parents[1]
PAUSE_AT: float = 75.0
POLL_S: int = 60
USAGE_POLL_S: int = 180
USAGE_STALE_S: int = 900
MAX_LAUNCHES: int = 30
HOST_DOWN_PAUSE_S: int = 600
SUITE: str = "_suite"
BACKENDS: tuple[str, ...] = ("claude", "agy")
DEFAULT_BACKEND: str = "claude"
BACKEND_DEFAULTS: Mapping[str, tuple[str, str]] = {
    "claude": ("claude-opus-5-5", "high"),
    "agy": ("gemini-4-neon-xhigh", "xhigh"),
}
FINISHED: tuple[str, ...] = ("done", "failed")
RESUMABLE: tuple[str, ...] = ("pending", "paused", "exited")
REQUIRED_RUN_KEYS: tuple[str, ...] = ("dataset", "prompt", "remote_root", "tasks")
REPORT_FORMAT: str = "harness/accelerate-sva-proofs/references/reporting.md"
HARNESS_FOLDERS: tuple[str, ...] = ("accelerate-sva-proofs", "jasper-utils")
RUN_KEYS: frozenset[str] = frozenset(
    {
        *REQUIRED_RUN_KEYS,
        "backend",
        "model",
        "effort",
        "harness",
        "hosts",
        "max_per_host",
        "remote_sources",
        "baseline_source",
        "context",
    }
)
TASK_KEYS: frozenset[str] = frozenset(
    {"title", "variants", "files", "baselines", "host", "context"}
)
PROVENANCE_PATHS: tuple[str, ...] = (
    "experiments/orchestrate.py",
    "harness",
)
COPY_IGNORE = shutil.ignore_patterns("__pycache__", ".DS_Store", ".git")

Records = dict[str, dict[str, Any]]

RESUME_NOTE: str = (
    "You were paused or stopped. Continue the task from where you left off; "
    "finish with REPORT.md when done."
)

PROMPT_RULES: str = """
Context (read CONTEXT.md in this directory for details):
- {sweep_note}
{bench}- Work only inside this local directory and your own fresh remote directory {remote} on {host}.
- Do not read the runs of any other agent or any benchmark results, locally or on any vlsi host.
- Do not benchmark the baseline; compare against the reference baseline in CONTEXT.md if it gives one.
{harness}- Write your final report to REPORT.md in this directory.
"""

CONTEXT_TEMPLATE: str = """# Task context: {name}

Dataset: {dataset}. {sweep_note}
{design}
## Remote
- Host: `{host}` (ssh alias). User fv17, login shell is csh: wrap commands as `ssh {host} "sh -c '...'"`. The home directory is NFS, shared by all vlsi hosts.
- Your working directory: `{remote}` (create it; it starts empty).
{shared}- Read nothing else in the home directory on any host: it holds other agents' runs and benchmark results.
- Resources: other agents share this host. Use at most 2 concurrent Jasper sessions and 5 concurrent engine jobs. Hosts have 20 cores and ~50 jasper_fao licenses shared. Never kill processes you did not start.

## Local
- Never read outside this directory: the rest of the repository holds other agents' runs and benchmark results.
{jgu}
## Reference baseline (do not re-run)
{baselines}

## Rules
- Jasper only.
- Do not benchmark the baseline: no long unaccelerated runs of the original design. {short_run} short (about 60 s) triviality/diagnostic run is allowed.
- You may be stopped and resumed (usage-limit pauses, host outages); keep notes in this directory so you can continue.
"""

HARNESS_RULE: Mapping[bool, str] = {
    True: (
        "- Reusable Jasper utilities are in `jasper-utils/` (read its README.md); "
        "prefer them over writing your own runners and parsers.\n"
    ),
    False: (
        "- Your report must give, for every instance: the final status of the target, the "
        "commands that replay the proof, the Jasper CPU time of that replay, and the total "
        "Jasper CPU time you used.\n"
    ),
}

JGU_CONTEXT: str = """
## jasper-utils
- Already set in your environment: `JGU_HOST={host}`, `JGU_ROOT={jgu_root}` (relative to the host's $HOME), `JGU_SSH_MUX=0` (keep it: several agents share each host alias).
- `python3` on your PATH is 3.12 (jgu needs it); run `jasper-utils/bin/jgu ...`. Report effective_cpu_s.
"""

SUITE_HARNESS_NOTES: Mapping[bool, str] = {
    True: (
        "The agents worked with the harness: the accelerate-sva-proofs skill and jasper-utils, "
        "copied into each tasks/<experiment>/."
    ),
    False: (
        "The agents worked without the harness (no skill, no jasper-utils), so there are no "
        "proof ledgers: rebuild each DAG and take each number from REPORT.md and the "
        "experiment's scripts and logs, and name what the format asks for that an experiment lacks."
    ),
}

SUITE_LOG_NOTES: Mapping[str, str] = {
    "claude": (
        'Each launch appends a "result" line with total_cost_usd and duration_ms; '
        "check whether a resumed launch reports cumulative values before summing them."
    ),
    "agy": (
        'Each launch appends a "result" line ({"event":"result","result":{...}}) with '
        "status, duration_seconds, num_turns, and usage (input_tokens, output_tokens, "
        "thinking_tokens, cache_read_tokens, total_tokens); resumed launches report "
        "cumulative values, so take the final result line per task rather than summing "
        "launches (report token usage and note where billed USD cost is unavailable)."
    ),
}

SUITE_PROMPT: str = """At the end of the run write a report summarizing the reports of the subagents.

This directory holds one finished run on {dataset}: experiments/orchestrate.py launched one headless {backend} agent ({model}, effort {effort}) per experiment from run.json, with the per-task prompt in tasks/<experiment>/prompt.md and CONTEXT.md.
- tasks/<experiment>/REPORT.md is each agent's final report; the rest of tasks/<experiment>/ holds its ledgers, scripts and fetched Jasper runs.
- tasks/<experiment>/log.jsonl is its transcript. {log_note}
- events.log records the orchestrator's starts (with the repository commit), launches, resumes, usage pauses and host outages; state.json has each experiment's status, launches and agent_wall_s.
- {harness_note}

Write SUITE_REPORT.md in this directory in the report format of reporting.md in this directory, including its DAGs section with the proof DAG of every experiment. The report must also give, in the format's Notes where no other section fits:
- the setup: dates, backend, model and effort, prompt, with or without the harness, repository commit, hosts, and how the benchmarks were merged into experiments;
- a summary of the results, then one table row per experiment (targets and their final status, method, Jasper CPU, agent time, cost, comparison with the reference baseline when CONTEXT.md gives one) and the suite totals;
- pauses, outages, failed experiments, and any claim in a report that its own evidence does not support.
Take every number from the reports, logs and ledgers, and say where a report lacks one. Read only files inside this directory.
"""


@dataclass(frozen=True)
class Task:
    """One agent's experiment, parsed from a run.json task entry.

    name: directory and state key; title: fills <Task name>; variants: benchmark names merged
    into one sweep; files: repo-relative design files copied to bench/; baselines: variant ->
    previous result; host: ssh alias the agent uses; context: Markdown appended to CONTEXT.md.
    """

    name: str
    title: str
    variants: tuple[str, ...]
    files: tuple[str, ...]
    baselines: Mapping[str, str]
    host: str
    context: str


@dataclass(frozen=True)
class Run:
    """A parsed run.json; dir is the absolute run directory and tasks keeps run.json's order."""

    dir: Path
    dataset: str
    prompt: str
    backend: str
    model: str
    effort: str
    harness: bool
    hosts: tuple[str, ...]
    max_per_host: int
    remote_root: str
    remote_sources: tuple[str, ...]
    baseline_source: str
    context: str
    tasks: Mapping[str, Task]


@dataclass(frozen=True)
class Agent:
    """Where one agent runs and what it writes.

    cwd: its working directory; prompt: its first prompt; log: its stream-json transcript;
    report: the file whose existence marks it done; host and jgu_root: its vlsi host and
    jasper-utils root, both None for the suite agent.
    """

    name: str
    cwd: Path
    prompt: Path
    log: Path
    report: Path
    host: str | None
    jgu_root: str | None


@dataclass(frozen=True)
class UsageGate:
    """The usage-limit decision carried between polls.

    paused_until: when a usage pause may end, None when not paused; last_ok: time of the last
    successful usage fetch; next_poll: earliest time of the next fetch.
    """

    paused_until: datetime | None
    last_ok: float
    next_poll: float


def parse_task(
    name: str, spec: Mapping[str, Any], default_host: str, run_raw: Mapping[str, Any]
) -> Task:
    """Build a Task from its run.json entry.

    default_host is the round-robin host used when spec has no "host"; run_raw is the whole
    run.json, used to check the host and baseline_source. Raises ValueError for unknown keys,
    a bad name, an unknown host, or baselines for variants the task lacks or without a
    baseline_source, and FileNotFoundError for a missing design file.
    """
    unknown = spec.keys() - TASK_KEYS
    if unknown:
        raise ValueError(f"task {name}: unknown keys {sorted(unknown)}")
    if name.startswith("_") or "/" in name:
        raise ValueError(f"task name {name!r} must not start with _ or contain /")

    task = Task(
        name=name,
        title=spec.get("title", name),
        variants=tuple(spec.get("variants", [name])),
        files=tuple(spec.get("files", [])),
        baselines=dict(spec.get("baselines", {})),
        host=spec.get("host", default_host),
        context=spec.get("context", ""),
    )

    if task.host not in run_raw.get("hosts", ["vlsi"]):
        raise ValueError(f"task {name}: host {task.host} is not in hosts")
    stray = task.baselines.keys() - set(task.variants)
    if stray:
        raise ValueError(f"task {name}: baselines for unknown variants {sorted(stray)}")
    if task.baselines and not run_raw.get("baseline_source"):
        raise ValueError(f"task {name}: baselines need a run-level baseline_source")
    missing = [f for f in task.files if not (REPO / f).exists()]
    if missing:
        raise FileNotFoundError(f"task {name}: missing design files {missing}")
    return task


def load_run(run_dir: Path) -> Run:
    """Parse and check <run_dir>/run.json (schema in the module docstring).

    Raises ValueError for unknown or missing keys, an unknown backend, a non-boolean harness,
    a run without the harness whose context mentions it, a prompt without <Task name>, or
    several hosts with a prompt without <Host>, plus the errors of parse_task.
    """
    raw: dict[str, Any] = json.loads((run_dir / "run.json").read_text())
    unknown = raw.keys() - RUN_KEYS
    missing = [k for k in REQUIRED_RUN_KEYS if not raw.get(k)]
    if unknown or missing:
        raise ValueError(
            f"run.json: unknown keys {sorted(unknown)}, missing keys {missing}"
        )

    backend = raw.get("backend", DEFAULT_BACKEND)
    if backend not in BACKENDS:
        raise ValueError(
            f"run.json: unknown backend {backend!r}, expected one of {BACKENDS}"
        )
    default_model, default_effort = BACKEND_DEFAULTS[backend]
    harness = raw.get("harness", True)
    if harness not in (True, False):
        raise ValueError(f"run.json: harness must be true or false, got {harness!r}")

    hosts = tuple(raw.get("hosts", ["vlsi"]))
    if "<Task name>" not in raw["prompt"]:
        raise ValueError("run.json: prompt has no <Task name>")
    if len(hosts) > 1 and "<Host>" not in raw["prompt"]:
        raise ValueError("run.json: prompt needs <Host> when there are several hosts")

    tasks = {
        name: parse_task(name, spec, hosts[i % len(hosts)], raw)
        for i, (name, spec) in enumerate(raw["tasks"].items())
    }
    if not harness:
        contexts = [raw.get("context", ""), *(t.context for t in tasks.values())]
        named = sorted({f for c in contexts for f in HARNESS_FOLDERS if f in c})
        if named:
            raise ValueError(
                f"run.json: harness is false but a context mentions {named}; "
                "state what the agents need directly"
            )
    return Run(
        dir=run_dir.resolve(),
        dataset=raw["dataset"],
        prompt=raw["prompt"],
        backend=backend,
        model=raw.get("model", default_model),
        effort=raw.get("effort", default_effort),
        harness=harness,
        hosts=hosts,
        max_per_host=raw.get("max_per_host", 3),
        remote_root=raw["remote_root"],
        remote_sources=tuple(raw.get("remote_sources", [])),
        baseline_source=raw.get("baseline_source", ""),
        context=raw.get("context", ""),
        tasks=tasks,
    )


def remote_dir(run: Run, task: Task) -> str:
    """The task's remote working directory, e.g. "~/llm_hard_1101/buffer"."""
    return f"{run.remote_root}/{task.name}"


def sweep_note(task: Task) -> str:
    """One sentence telling the agent whether its variants form a sweep."""
    if len(task.variants) == 1:
        return "Single benchmark (no sweep)."
    return (
        f"These are the same module at different sizes/parameters ({', '.join(task.variants)}); "
        "treat them as a single experiment with a sweep over them."
    )


def render_prompt(run: Run, task: Task) -> str:
    """The agent's first prompt: run.json's prompt with its placeholders filled, then the rules."""
    filled = (
        run.prompt.replace("<Task name>", task.title)
        .replace("<Dataset name>", run.dataset)
        .replace("<Host>", task.host)
    )
    rules = PROMPT_RULES.format(
        sweep_note=sweep_note(task),
        bench="- The design file(s) are in ./bench/ in this directory.\n"
        if task.files
        else "",
        remote=remote_dir(run, task),
        host=task.host,
        harness=HARNESS_RULE[run.harness],
    )
    return f"{filled.rstrip()}\n{rules}"


def render_baselines(run: Run, task: Task) -> str:
    """The CONTEXT.md baseline section body: the source and one line per variant, or a note."""
    if not task.baselines:
        return (
            "No previous baseline result is available. Do not run one; "
            "report your own times without a baseline comparison."
        )
    lines = "\n".join(
        f"- {variant}: {result}" for variant, result in task.baselines.items()
    )
    return f"{run.baseline_source}\n{lines}"


def render_context(run: Run, task: Task) -> str:
    """The task's CONTEXT.md: remote, isolation, jasper-utils (with the harness), baselines, rules, extra context."""
    files = ", ".join(Path(f).name for f in task.files)
    sources = "".join(f"\n  - {source}" for source in run.remote_sources)
    extras = "\n\n".join(c for c in (run.context, task.context) if c)
    body = CONTEXT_TEMPLATE.format(
        name=task.name,
        dataset=run.dataset,
        sweep_note=sweep_note(task),
        design=f"Design file(s), copied to `./bench/`: {files}\n" if task.files else "",
        host=task.host,
        remote=remote_dir(run, task),
        shared=(
            f"- Read-only shared sources (do not modify; copy what you need):{sources}\n"
            if run.remote_sources
            else ""
        ),
        jgu=JGU_CONTEXT.format(
            host=task.host, jgu_root=remote_dir(run, task).removeprefix("~/")
        )
        if run.harness
        else "",
        short_run="The skill's" if run.harness else "A",
        baselines=render_baselines(run, task),
    )
    return f"{body}\n{extras}\n" if extras else body


def render_suite_prompt(run: Run) -> str:
    """The suite agent's prompt."""
    return SUITE_PROMPT.format(
        dataset=run.dataset,
        backend=run.backend,
        model=run.model,
        effort=run.effort,
        log_note=SUITE_LOG_NOTES[run.backend],
        harness_note=SUITE_HARNESS_NOTES[run.harness],
    )


def agent(run: Run, name: str) -> Agent:
    """The Agent for a task name, or for the suite agent when name is SUITE."""
    if name == SUITE:
        return Agent(
            name=SUITE,
            cwd=run.dir,
            prompt=run.dir / "suite_prompt.md",
            log=run.dir / "suite.log.jsonl",
            report=run.dir / "SUITE_REPORT.md",
            host=None,
            jgu_root=None,
        )
    task = run.tasks[name]
    d = run.dir / "tasks" / name
    return Agent(
        name=name,
        cwd=d,
        prompt=d / "prompt.md",
        log=d / "log.jsonl",
        report=d / "REPORT.md",
        host=task.host,
        jgu_root=remote_dir(run, task).removeprefix("~/"),
    )


def log(run: Run, msg: str) -> None:
    """Print msg with a timestamp and append it to events.log."""
    line = f"{datetime.now().isoformat(timespec='seconds')} {msg}"
    print(line, flush=True)
    with (run.dir / "events.log").open("a") as f:
        f.write(line + "\n")


def load_state(run: Run) -> dict[str, Any]:
    """state.json as {"agents": Records, "down_since": {host: epoch s}}, empty on a fresh run."""
    path = run.dir / "state.json"
    return json.loads(path.read_text()) if path.exists() else {}


def save_state(run: Run, state: dict[str, Any]) -> None:
    """Write state.json."""
    (run.dir / "state.json").write_text(json.dumps(state, indent=2))


def prepare_task(run: Run, task: Task) -> None:
    """Create tasks/<task>/ with bench/, prompt.md, CONTEXT.md and, with the harness, the skill and jasper-utils.

    An existing task directory is kept as is, so a restart never overwrites an agent's work.
    """
    d = agent(run, task.name).cwd
    if d.exists():
        return

    d.mkdir(parents=True)
    if task.files:
        (d / "bench").mkdir()
    for f in task.files:
        src = REPO / f
        dst = d / "bench" / src.name
        if src.is_dir():
            shutil.copytree(src, dst, ignore=COPY_IGNORE)
        else:
            shutil.copy2(src, dst)
    if run.harness:
        for folder in HARNESS_FOLDERS:
            shutil.copytree(REPO / "harness" / folder, d / folder, ignore=COPY_IGNORE)

    (d / "prompt.md").write_text(render_prompt(run, task))
    (d / "CONTEXT.md").write_text(render_context(run, task))


def ensure_python_shim(run: Run) -> Path:
    """Create .bin/python3 -> python3.12 in the run directory and return .bin.

    Raises FileNotFoundError when python3.12 is not on PATH.
    """
    shim = run.dir / ".bin" / "python3"
    if not shim.is_symlink():
        target = shutil.which("python3.12")
        if target is None:
            raise FileNotFoundError("python3.12 is not on PATH; jasper-utils needs it")
        shim.parent.mkdir(exist_ok=True)
        shim.symlink_to(target)
    return shim.parent


def git(*args: str) -> str:
    """Stdout of a git command run in the repository; raises CalledProcessError on failure."""
    return subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def provenance() -> str:
    """The repository commit and which of PROVENANCE_PATHS have uncommitted changes."""
    dirty = [p for p in PROVENANCE_PATHS if git("status", "--porcelain", "--", p)]
    return (
        f"repo={git('rev-parse', '--short', 'HEAD')} dirty={','.join(dirty) or 'none'}"
    )


def oauth_token() -> str:
    """The Claude Code OAuth access token from the macOS keychain."""
    raw = subprocess.run(
        ["security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(raw)["claudeAiOauth"]["accessToken"]


def five_hour_usage(run: Run) -> tuple[float, datetime | None] | None:
    """The 5-hour window's utilization percent and reset time (None at a window's start).

    Returns None, after logging the error, when the fetch fails.
    """
    try:
        req = urllib.request.Request(
            "https://api.anthropic.com/api/oauth/usage",
            headers={
                "Authorization": f"Bearer {oauth_token()}",
                "anthropic-beta": "oauth-2025-04-20",
            },
        )
        data = json.load(urllib.request.urlopen(req, timeout=30))["five_hour"]
        resets_at = data.get("resets_at")
        return float(data["utilization"]), datetime.fromisoformat(
            resets_at
        ) if resets_at else None
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        log(run, f"usage fetch failed: {e!r}")
        return None


def event_session_id(event: Mapping[str, Any]) -> str | None:
    """Extract a Claude session_id or agy conversation_id from one transcript event."""
    sid = event.get("session_id") or event.get("conversation_id")
    if isinstance(sid, str) and sid:
        return sid

    result = event.get("result")
    if isinstance(result, Mapping):
        nested = result.get("conversation_id")
        if isinstance(nested, str) and nested:
            return nested

    return None


def is_init_event(event: Mapping[str, Any]) -> bool:
    """True when event marks the start of a new Claude or agy launch."""
    return event.get("event") == "init" or (
        event.get("type") == "system" and event.get("subtype") == "init"
    )


def result_event_ok(event: Mapping[str, Any]) -> bool | None:
    """Return True/False for a Claude or agy result event, or None for other events."""
    if event.get("type") == "result":
        return not event.get("is_error")

    if event.get("event") == "result":
        res = event.get("result")
        return (
            isinstance(res, Mapping)
            and res.get("status") == "SUCCESS"
            and not res.get("error")
        )

    return None


def session_id(ag: Agent) -> str | None:
    """The first session or conversation id in the agent's transcript, or None before launch."""
    if not ag.log.exists():
        return None

    for line in ag.log.open():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, Mapping):
            sid = event_session_id(event)
            if sid:
                return sid

    return None


def last_result_ok(ag: Agent) -> bool:
    """False when the agent's latest launch has no result event or ended in an error."""
    if not ag.log.exists():
        return False

    last_ok: bool | None = None
    for line in ag.log.open():
        if "result" not in line and "init" not in line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, Mapping):
            continue
        if is_init_event(event):
            last_ok = None
            continue
        ok = result_event_ok(event)
        if ok is not None:
            last_ok = ok

    return bool(last_ok)


def agent_env(run: Run, ag: Agent) -> dict[str, str]:
    """The agent's environment: the python3.12 shim first on PATH and its jgu defaults."""
    env = dict(os.environ)
    env["PATH"] = f"{run.dir / '.bin'}:{env.get('PATH', '')}"
    if run.backend == "claude":
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    if run.harness and ag.host and ag.jgu_root:
        env.update(JGU_HOST=ag.host, JGU_ROOT=ag.jgu_root, JGU_SSH_MUX="0")

    return env


def build_cmd(
    run: Run, ag: Agent, sid: str | None, resume_note: str | None
) -> list[str]:
    """Build the CLI invocation for run.backend, resuming sid when present."""
    if run.backend == "agy":
        base = [
            "agy",
            "--model",
            run.model,
            "--effort",
            run.effort,
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
        ]
    else:
        base = [
            "claude",
            "--model",
            run.model,
            "--effort",
            run.effort,
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
            "--verbose",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--settings",
            '{"disableAllHooks":true}',
        ]

    if sid:
        return [*base, "--resume", sid, "-p", resume_note or RESUME_NOTE]

    return [*base, "-p", ag.prompt.read_text()]


def launch(run: Run, ag: Agent, rec: dict[str, Any]) -> None:
    """Start the agent, resuming its session when it has one, and mark rec running."""
    sid = rec.get("session_id") or session_id(ag)
    cmd = build_cmd(run, ag, sid, rec.pop("resume_note", None))

    with ag.log.open("a") as out:
        proc = subprocess.Popen(
            cmd,
            cwd=ag.cwd,
            stdout=out,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=agent_env(run, ag),
            start_new_session=True,
        )
    rec.update(
        pid=proc.pid,
        status="running",
        session_id=sid,
        launches=rec.get("launches", 0) + 1,
        started=time.time(),
    )
    log(
        run,
        f"launch {ag.name} backend={run.backend} host={ag.host} pid={proc.pid} "
        f"resume={bool(sid)} launch#{rec['launches']}",
    )


def orchestrator_pid(run_dir: Path) -> int | None:
    """The pid in <run_dir>/orchestrator.pid when it is a live orchestrate.py process, else None."""
    path = run_dir / "orchestrator.pid"
    if not path.exists():
        return None
    pid = int(path.read_text().strip() or 0)
    command = subprocess.run(
        ["ps", "-o", "command=", "-p", str(pid)],
        check=False,
        capture_output=True,
        text=True,
    ).stdout
    return pid if alive(pid) and "orchestrate.py" in command else None


def alive(pid: int | None) -> bool:
    """True when pid is a live, non-zombie process."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        check=False,
        capture_output=True,
        text=True,
    ).stdout
    return stat.strip()[:1] not in ("Z", "")


def account_runtime(rec: dict[str, Any]) -> None:
    """Add the time since the last launch to rec's agent_wall_s."""
    started = rec.pop("started", None)
    if started:
        rec["agent_wall_s"] = rec.get("agent_wall_s", 0.0) + time.time() - started


def stop(run: Run, ag: Agent, rec: dict[str, Any]) -> None:
    """Terminate the agent's process group and mark rec paused."""
    if alive(rec.get("pid")):
        os.killpg(rec["pid"], signal.SIGTERM)
    account_runtime(rec)
    rec.update(
        status="paused", pid=None, session_id=rec.get("session_id") or session_id(ag)
    )
    log(run, f"pause {ag.name}")


def reap(run: Run, ag: Agent, rec: dict[str, Any]) -> None:
    """Record an exited agent as done, failed (out of launches) or exited (to be resumed)."""
    account_runtime(rec)
    rec.update(pid=None, session_id=rec.get("session_id") or session_id(ag))
    if ag.report.exists() and last_result_ok(ag):
        rec["status"] = "done"
    elif rec["launches"] >= MAX_LAUNCHES:
        rec["status"] = "failed"
    else:
        rec["status"] = "exited"
    log(run, f"exit {ag.name} -> {rec['status']}")


def host_up(host: str) -> bool:
    """TCP check of the host's ssh port; no login, so it adds little to any rate limit."""
    try:
        config = subprocess.run(
            ["ssh", "-G", host], check=False, capture_output=True, text=True, timeout=10
        ).stdout
        name = next(
            line.split()[1]
            for line in config.splitlines()
            if line.startswith("hostname ")
        )
        probe = subprocess.run(
            ["nc", "-z", "-G", "5", name, "22"],
            check=False,
            capture_output=True,
            timeout=20,
        )
    except (subprocess.SubprocessError, OSError, StopIteration):
        return False
    return probe.returncode == 0


def host_down_note(host: str, since: float) -> str:
    """The resume prompt for an agent paused while its host refused ssh from since (epoch s)."""
    return (
        f"The vlsi host {host} refused ssh from about "
        f"{datetime.fromtimestamp(since).strftime('%Y-%m-%d %H:%M')} until "
        f"{datetime.now().strftime('%H:%M')}; you were paused meanwhile. It is reachable again. "
        "Continue the task from where you left off: fetch any remote runs that finished meanwhile, "
        "finish the work, and update REPORT.md with the final results. In the agent time, report "
        "active time separately from the time lost to outages."
    )


def adopt(
    run: Run, names: list[str], records: Records, saved_down: Mapping[str, float]
) -> None:
    """Bring records from a previous orchestrator up to date.

    Agents that died meanwhile are reaped; host_down agents become paused with an outage note,
    since host tracking restarts with this process. saved_down maps host -> down since (epoch s).
    """
    for name in names:
        rec = records.setdefault(name, {"status": "pending", "launches": 0})
        ag = agent(run, name)
        if rec["status"] == "running" and not alive(rec.get("pid")):
            reap(run, ag, rec)
        if rec["status"] == "host_down" and ag.host:
            since = saved_down.get(ag.host, time.time())
            rec.update(status="paused", resume_note=host_down_note(ag.host, since))


def activate(run: Run, names: list[str], records: Records) -> list[str]:
    """The selected task names, plus SUITE once every task of the run is finished.

    Adds a pending record for any of them that has none yet.
    """
    suite_due = all(records.get(t, {}).get("status") in FINISHED for t in run.tasks)
    active = [*names, SUITE] if suite_due else names
    for name in active:
        records.setdefault(name, {"status": "pending", "launches": 0})
    return active


def poll_usage(run: Run, gate: UsageGate, records: Records) -> UsageGate:
    """Fetch Claude usage when due, stop every agent at PAUSE_AT, and end a pause after reset.

    Non-Claude backends have no Claude OAuth usage endpoint and are treated as always open.
    """
    now = time.time()
    if run.backend != "claude":
        return replace(gate, last_ok=now, next_poll=now + USAGE_POLL_S)
    if now < gate.next_poll:
        return gate
    gate = replace(gate, next_poll=now + USAGE_POLL_S)
    usage = five_hour_usage(run)
    if usage is None:
        return gate

    pct, resets_at = usage
    gate = replace(gate, last_ok=now)
    if pct >= PAUSE_AT and gate.paused_until is None:
        until = resets_at or datetime.now(UTC)
        log(run, f"usage {pct}% >= {PAUSE_AT}%, pausing until {until.isoformat()}")
        for name, rec in records.items():
            if rec["status"] == "running":
                stop(run, agent(run, name), rec)
        return replace(gate, paused_until=until)
    if gate.paused_until and pct < PAUSE_AT and datetime.now(UTC) >= gate.paused_until:
        log(run, f"usage {pct}%, window reset; resuming")
        return replace(gate, paused_until=None)
    return gate


def track_hosts(
    run: Run, active: list[str], records: Records, down_since: Mapping[str, float]
) -> dict[str, float]:
    """Probe the hosts of unfinished agents and return the new host -> down-since map.

    Agents paused as host_down on a host that is back become paused with an outage note.
    """
    unfinished = [agent(run, n) for n in active if records[n]["status"] not in FINISHED]
    up = {ag.host: host_up(ag.host) for ag in unfinished if ag.host is not None}
    still_down = {h: down_since.get(h, time.time()) for h, ok in up.items() if not ok}

    for h in still_down.keys() - down_since.keys():
        log(run, f"host {h} unreachable")
    for h, since in down_since.items():
        if not up.get(h):
            continue
        log(run, f"host {h} reachable again")
        for n in active:
            if records[n]["status"] == "host_down" and agent(run, n).host == h:
                records[n].update(status="paused", resume_note=host_down_note(h, since))
    return still_down


def reap_exited(run: Run, active: list[str], records: Records) -> None:
    """Reap every running agent whose process has exited."""
    for n in active:
        if records[n]["status"] == "running" and not alive(records[n].get("pid")):
            reap(run, agent(run, n), records[n])


def pause_unreachable(
    run: Run, active: list[str], records: Records, down_since: Mapping[str, float]
) -> None:
    """Stop running agents whose host has been unreachable for HOST_DOWN_PAUSE_S."""
    now = time.time()
    for n in active:
        ag = agent(run, n)
        if ag.host is None or ag.host not in down_since:
            continue
        if (
            records[n]["status"] == "running"
            and now - down_since[ag.host] >= HOST_DOWN_PAUSE_S
        ):
            stop(run, ag, records[n])
            records[n]["status"] = "host_down"
            since = datetime.fromtimestamp(down_since[ag.host]).isoformat(
                timespec="seconds"
            )
            log(run, f"host_down {n}: {ag.host} unreachable since {since}")


def schedule(run: Run, active: list[str], records: Records, down: set[str]) -> None:
    """Launch resumable agents on reachable hosts below max_per_host, resumed ones first."""
    for n in sorted(active, key=lambda name: records[name]["status"] == "pending"):
        ag = agent(run, n)
        running_here = sum(
            1
            for m in active
            if records[m]["status"] == "running" and agent(run, m).host == ag.host
        )
        if (
            records[n]["status"] in RESUMABLE
            and ag.host not in down
            and (ag.host is None or running_here < run.max_per_host)
        ):
            launch(run, ag, records[n])


def parse_args() -> argparse.Namespace:
    """Command-line arguments: run_dir, optional task prefixes and --prepare-only."""
    parser = argparse.ArgumentParser(
        description="Run one headless agent per task of a run, then the suite report agent."
    )
    parser.add_argument("run_dir", type=Path, help="run directory holding run.json")
    parser.add_argument(
        "prefixes", nargs="*", help="only run tasks whose names start with these"
    )
    parser.add_argument(
        "--prepare-only", action="store_true", help="build tasks/ and exit"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    run = load_run(args.run_dir)
    names = [
        t
        for t in run.tasks
        if not args.prefixes or any(t.startswith(p) for p in args.prefixes)
    ]
    for name in names:
        prepare_task(run, run.tasks[name])
    if args.prepare_only:
        print(f"prepared {len(names)} task(s) in {run.dir / 'tasks'}")
        return

    other = orchestrator_pid(run.dir)
    if other is not None and other != os.getpid():
        raise RuntimeError(f"another orchestrator (pid {other}) runs on {run.dir}")
    (run.dir / "orchestrator.pid").write_text(f"{os.getpid()}\n")

    ensure_python_shim(run)
    shutil.copy2(REPO / REPORT_FORMAT, run.dir / "reporting.md")
    (run.dir / "suite_prompt.md").write_text(render_suite_prompt(run))
    state = load_state(run)
    records: Records = state.setdefault("agents", {})
    adopt(
        run,
        [*names, *([SUITE] if SUITE in records else [])],
        records,
        state.get("down_since", {}),
    )
    log(
        run,
        f"orchestrator up pid={os.getpid()} {provenance()} harness={run.harness} tasks={names}",
    )

    gate = UsageGate(paused_until=None, last_ok=0.0, next_poll=0.0)
    down_since: dict[str, float] = {}
    while True:
        gate = poll_usage(run, gate, records)
        active = activate(run, names, records)
        down_since = track_hosts(run, active, records, down_since)
        reap_exited(run, active, records)
        pause_unreachable(run, active, records, down_since)

        active = activate(run, names, records)
        if gate.paused_until is None and time.time() - gate.last_ok < USAGE_STALE_S:
            schedule(run, active, records, set(down_since))

        state["down_since"] = down_since
        save_state(run, state)
        if all(records[n]["status"] in FINISHED for n in active):
            log(
                run,
                "all agents finished: "
                + ", ".join(f"{n}={records[n]['status']}" for n in active),
            )
            return
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
