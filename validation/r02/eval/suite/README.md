# Frozen transfer exercises

The six cases use upstream's original prompt, public tree, hidden oracle, checker and reference implementations. Each case has a separate project history containing every original task-relevant prior session plus two shared original distractor sessions (`d006`, `d016`). Sessions are ingested in increasing order of their first recorded UTC timestamp, including distractors. The raw rows are verbatim; file names and the task, solution, and classification metadata stay on the evaluator side. The model receives the upstream prompt without the oracle terms in `task.json`. Only the contents of the upstream `tree/` are staged in its working directory.

| Split | Task families | Signal sessions |
|---|---|---|
| dev | xs-join-batch, xs-evolve-lease, ts-retry-cap | 2, 3, 1 |
| confirmation | xs-widen-manifest, fa-dedup-key, ts-bom-merge | 2, 1, 1 |

Smoke selects the first dev case. Confirmation uses a separate set of tasks, project histories and rule families. The two neutral transcripts intentionally recur. The `present` condition includes the applicable evidence. In xs-evolve-lease the three prior sessions already include two superseded decisions and their replacement, all of which are retained. This reduced test does not implement the upstream planted-harm conditions or the full bulk-ingested corpus. The three xs exercises were in the upstream public suite, outside its `official-003` headline grid. Each case has one next-session submission. Cross-task memory lifecycle under real model usage requires the runner's writer and reader.

From `eval/` these commands need Python 3.12 and the vendored sources.

```sh
python fetch_sources.py
python -m suite controls
python -m suite stage xs-join-batch /tmp/empty-agent-tree
python -m suite grade xs-join-batch /tmp/empty-agent-tree
```

`grade` prints the official pass/fail and reason for the evaluator after submission; success exits 0, an incorrect artifact exits 1. A source, integrity or execution error raises. Reference controls apply the original reference's `apply(workdir)` to a fresh tree and execute the original checker, including both single-shard/obsolete partial references for each xs exercise. The case digest covers manifest data, prompt, pinned files and loader/worker code. Give the agent its registered tools and public tree only; the evaluator requires a separate process whose normal output is private.
