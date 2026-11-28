# Frozen round execution

The runner accepts an independent evaluation root with a sibling `freeze.json`. All listed files, the original v2.1 execution/scoring runner and the selected project fingerprints must verify before inference. Each wave starts in a fresh directory and obtains a separate receipt journal while sharing the established global prepaid budget. The candidate adapter must support the Codex stdio contract and produce the expected stage evidence. A purely local archival write retains its source hash, counts as one archival stage and uses zero model calls.

Run the new validation project with the original Wiki and then run all projects with the frozen candidate. The following examples are for a caller that already has authorization to incur the inference costs.

```sh
python=/workspace/memory-experiment-20261119/venv/bin/python
entry=/workspace/wiki-goal/run_wave.py
form=/workspace/wiki-goal/validation/r01/eval

"$python" -B "$entry" run --eval-root "$form" --scenario feedback --jobs 1 --out /path/to/fresh-baseline
"$python" -B "$entry" run --eval-root "$form" --scenario all --jobs 3 --adapter /path/to/frozen-candidate/adapter.py --out /path/to/fresh-candidate
"$python" -B "$entry" reference --eval-root "$form" --fresh-wave /path/to/fresh-baseline --out /path/to/composite-reference
```

Append `--resume` to repeat a `run` command against its original directory. A sealed, unchanged result is re-audited without another inference. An unresolved or failed stage retains its original checkpoint. `--dependency PATH` declares any additional candidate dependency outside its implementation directory. The independent evaluator package and phase-specific tool permissions stay unchanged.

`reference` uses the freshly executed feedback trajectory. It obtains the other two trajectories from the supplied `--reuse-from` directory, which defaults to the previously sealed same-model, original-Wiki confirmation run. It rechecks signatures of the model, executable and complete underlying host implementation, scoring and stage runner, task module, serialized event sequence and additional task inputs. The continuous benchmark also checks its two exact source transcript hashes. The travel benchmark binds its trip and catalog through its upstream additional fingerprints. Every returned record names its source and seal.

Read `effective-summary.json` for the resulting grades. It reports both the original per-action grade and the final grade. For the feedback diagnosis, the final check runs on the four actually submitted same-arm answers only after this trajectory is sealed, and verifies the recorded first-order public feedback against the actual first submission. The provisional v2.1 report remains in `timing.json`. `reference.json` is the equivalent composite record. Per-project and per-action records include phase, local archives, model sessions, requests, tokens, receipt IDs, model IDs, active time and cost upper bounds. The composite distinguishes the full comparable cost from spending in the fresh run and previously incurred expense.

Offline tests use the old public development fixtures and a synthetic post-seal grader. In `/workspace/wiki-goal` run `/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_wave`.
