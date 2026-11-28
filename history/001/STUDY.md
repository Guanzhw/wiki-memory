# Reproduce one wiki-memory study wave

Use Python from the original governed evaluation. This example makes a fresh, three-project Wiki development run. Each output directory represents one wave and one frozen candidate.

```sh
/workspace/memory-experiment-20261119/venv/bin/python -B /workspace/wiki-auto-research/study.py \
  --adapter /workspace/wiki-auto-research/candidates/source_wiki/adapter.py \
  --baseline /workspace/wiki-eval-fast/codex-luna-dev-01 \
  --baseline-host-id codex-cli/gpt-6-luna/v2.1 \
  --scenario all --split dev --arms wiki --jobs 3 \
  --out /workspace/wiki-auto-research/runs/dev-source-wiki
```

Supply `--resume` with the same arguments to verify existing checkpoints, keep completed stages and continue from a valid prefix. A completed wave is rechecked without starting a provider. The inherited runner preserves earlier in-flight and error rows to avoid repeating unknown or billable sends. Such a shard can remain incomplete until the outcome is reconciled. The original parallel runner and each study wave use independent file locks. Different output paths may run concurrently using the same global prepaid budget.

The runner accepts `continuous`, `feedback`, `travel` or `all`, and `none`, `raw`, and `wiki` arms. The `source_wiki` candidate defaults to recording its stage evidence under its wave root. Extra candidate entry-point arguments can be repeated with `--adapter-arg=VALUE`. Declare extra imported code or product resources outside the candidate directory via `--dependency PATH`. For a confirmation run, prepare and freeze the candidate in development, then specify `--split confirmation` and a new `--out`. Comparing across partitions requires independent runs on matching cases.

The original service key is consumed by the original governed Responses client in the wave host. Children receive a loopback endpoint and one stage credential. Every provider call remains associated with its wave's own `receipts.sqlite3` through a stage UUID bound to that credential. The shared production budget remains `/workspace/wiki-eval-fast/budget.sqlite3`. These accounting paths do not depend on estimating which concurrent wave generated a request from its time.

* `freeze.json` binds the exact model, host, adapter arguments, code and benchmark fingerprints, baseline seal, split and arms.
* `<split>/summary.json` and the sealed `<split>/ledger.sqlite3` are the standard v2.1 deliverables and grades.
* `timing.json` holds actual settled request counts, tokens, conservative cost upper bounds in nanodollars, elapsed time and active stage time, scores, and completed candidate/donor pairs when partitions match. Local source archives are counted separately. Incomplete and unresolved calls retain their journal rows.
* `receipts.sqlite3` contains the per-stage invocations, stage mapping, and original proxy receipts. `stage-evidence/` holds the Codex stage and source proofs. A paid stage must reconcile with both the proof and the shared budget, and a fully local archive must prove the stored source bytes.
* `attempts.json` records fresh and resumed attempts. Stage wall times can overlap; elapsed wall time is not the sum of stage times. Interrupted attempts without a recorded end are omitted from the sum.

Run offline tests with `/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_study` in this directory. The tests use the real CLI and stage runner with a loopback-only fake upstream. They measure neither model accuracy nor paid usage.
