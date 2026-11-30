Compare three ways of proving the asserts of the tasks in <Dataset name>:

1. Plain Jasper: the previous baseline results.
2. Claude with the harness: the accelerate-sva-proofs skill and `harness/jasper-utils/`, prompt template `experiments/prompts/harness.md`.
3. Claude without the harness: prompt template `experiments/prompts/plain.md`.

Arms 2 and 3 call claude opus 5.5 (thinking high) using my claude code cli for each of the tasks, with a 900 second time limit for each engine run.

- !!! Don't read or let the subagents read, the runs of any other agent or any benchmark results !!!
- If several tasks are the same but with different sizes of the same module, merge them into a single experiment with a sweep over the required parameters.
- The subagents shouldn't benchmark the baselines, use previous baseline results for comparison if available.

Run it with `experiments/compare.py` (see its docstring), which does the rest: both arms concurrently, the usage-limit pauses, the jasper-utils copies, the isolation rules, a report per arm and the final comparison in `COMPARISON.md`.

1. Pick a previous run of <Dataset name> whose `run.json` already has the merged sweeps and the baselines. If there is none, write one as the `experiments/orchestrate.py` docstring describes; its `context` must not mention the skill or jasper-utils.
2. From `experiments/`: `mkdir -p ../results/<run> && nohup ./compare.py ../results/<run> --from ../results/<previous run> > ../results/<run>/compare.out 2>&1 &`, with `<run>` named `<date>-claude-opus55-<dataset>-compare`.
3. When it exits, summarize `results/<run>/COMPARISON.md`.
