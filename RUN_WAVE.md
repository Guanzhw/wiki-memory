# Frozen round execution

## Public offline checks

From a checkout on Linux or macOS with Python 3.11+, verify the manifest (including 183 eval files and 5 sibling files in R07, each checked against its listed SHA-256), exercise the scoring code, or qualify a set of travel answers. These commands use the standard library and make no model requests.

```sh
python3 -B run_wave.py verify --eval-root validation/r07/eval
python3 -B -m unittest -v test_wave test_travel_constraints
python3 -B research/export_evidence.py verify results/r07
python3 -B run_wave.py grade-travel --split confirmation --submissions /path/to/guest-answers.json
```

The travel input is a JSON object keyed by `guest-01` through `guest-05`. Supply each actual submission as its original object with a `days` list. The separate `travel-constraints/1` output grades both public forms using the catalog, stated predicates, organizer defaults and earlier **submitted** bookings; a missing guest is marked missing. For example, Kelly can book Doughlicious or Spooky Sky for her day-three breakfast when preceding guests submitted the reference bookings. The deduction in the original R03 decision remains intact. The revised checker is for future public-form comparisons, and must be frozen before use with a new task form.

## Historical inference and receipt replay

The independent study runtime, account-specific prepaid accounting database, calibration, original sealed donor ledger and full raw runs are external inputs. Git includes the public forms, source snapshots and anonymized summaries. To use the historical `run` and `reference` commands restore the original workspace layout expected by the frozen scripts: `/workspace/wiki-auto-research` (including `study.py`, candidate adapters and `runs`), `/workspace/wiki-eval-fast` (including the release, calibration, `codex-luna-dev-01` and accounting data), the recorded Python environment `/workspace/memory-experiment-20261119/venv` and the matching Codex binary at `/opt/codex/bin/codex`. The governor also refers to its original timing ledger at `/workspace/wiki-eval-timing/usage.sqlite3`. The runner discovers the original sibling checkout automatically. Set `WIKI_EVAL_RUNTIME=/workspace` to select the restored runtime explicitly. The historical full loopback integration test needs this same runtime; clean-checkout tests report it as skipped. The bundled historical governor records a December 2026 credit expiry and cannot authorize new spend after it.


The runner accepts an independent evaluation root with a sibling `freeze.json`. All listed files, the original v2.1 execution/scoring runner and the selected project fingerprints must verify before inference. Each wave starts in a fresh directory and obtains a separate receipt journal while sharing the established global prepaid budget. The candidate adapter must support the Codex stdio contract and produce the expected stage evidence. A purely local archival write retains its source hash, counts as one archival stage and uses zero model calls.

Run the new validation project with the original Wiki and then run all projects with the frozen candidate. The following examples are for a caller that already has authorization to incur the inference costs.

```sh
export WIKI_EVAL_RUNTIME=/workspace
python=/workspace/memory-experiment-20261119/venv/bin/python
entry=/workspace/wiki-goal/run_wave.py
form=/workspace/wiki-goal/validation/r01/eval

"$python" -B "$entry" run --eval-root "$form" --scenario feedback --jobs 1 --out /path/to/fresh-baseline
"$python" -B "$entry" run --eval-root "$form" --scenario all --jobs 3 --adapter /path/to/frozen-candidate/adapter.py --out /path/to/fresh-candidate
"$python" -B "$entry" reference --eval-root "$form" --fresh-wave /path/to/fresh-baseline --out /path/to/composite-reference
```

For a run started by this version, append `--resume` using the same runner and output directory. A pre-existing legacy checkpoint includes the path and digest of the **original run_wave.py** in its frozen dependency map. Restore that exact runner from the commit used for the wave at its original absolute path (and the same runtime and candidate files) before resuming it. This updated runner has a different digest. A relocated or changed runner must not resume or rewrite that checkpoint. A sealed, unchanged result is re-audited without another inference. An unresolved or failed stage retains its original checkpoint. `--dependency PATH` declares any additional candidate dependency outside its implementation directory. The independent evaluator package and phase-specific tool permissions stay unchanged.

`reference` uses the freshly executed feedback trajectory. It obtains the other two trajectories from the supplied `--reuse-from` directory, which defaults to the previously sealed same-model, original-Wiki confirmation run. It rechecks signatures of the model, executable and complete underlying host implementation, scoring and stage runner, task module, serialized event sequence and additional task inputs. The continuous benchmark also checks its two exact source transcript hashes. The travel benchmark binds its trip and catalog through its upstream additional fingerprints. Every returned record names its source and seal.

Read `effective-summary.json` for the resulting grades. It reports both the original per-action grade and the final grade. For the feedback diagnosis, the final check runs on the four actually submitted same-arm answers only after this trajectory is sealed, and verifies the recorded first-order public feedback against the actual first submission. The provisional v2.1 report remains in `timing.json`. `reference.json` is the equivalent composite record. Per-project and per-action records include phase, local archives, model sessions, requests, tokens, receipt IDs, model IDs, active time and cost upper bounds. The composite distinguishes the full comparable cost from spending in the fresh run and previously incurred expense.

Offline tests use the old public development fixtures and a synthetic post-seal grader. In `/workspace/wiki-goal` run `/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_wave`.
