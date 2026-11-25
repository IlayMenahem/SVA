Call claude opus 5.5 (thinking high) using my claude code cli for each of the tasks in <Dataset name>.
with the following prompt template:

```
Use @accelerate-sva-proofs/SKILL.md to accelerate the proof of the assert in <Task name> from <Dataset name>, you can use any engine in jasper and only jasper; to connect to jasper use "ssh vlsi".

Have a 900 second time limit for each engine run.
```

At the end of the run write a report summarizing the reports of the subagents.
Record the agent total cpu time, agent api cost, wall time, and tokens used.

- !!! Don't read or let the subagents read, the runs of any other agent or any benchmark results !!!
- If several tasks are the same but with different sizes of the same module, merge them into a single experiment with a sweep over the required parameters.
- Monitor Claude's /status and if the 5 hour usage limit reaches 75% stop the agent and resume it when the limit resets; do this loop until all your subagents finish.
- Copy `jasper-utils/` into each subagent's task directory and tell the subagent to use it (see "For orchestrators" in jasper-utils/README.md).
- The subagents shouldn't benchmark the baselines, and use previous baseline results for comparison if available.
- Run the subagents with `experiments/orchestrate.py <run dir>` (see its docstring): write `<run dir>/run.json` with the dataset, the tasks (sweeps merged), hosts, remote root and any previous baselines, and set its `prompt` to the template above with `ssh vlsi` written as `ssh <Host>`. The script does the usage-limit pauses, the jasper-utils copies, the isolation rules and the final report.
