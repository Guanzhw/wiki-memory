# Confirmation R06 · trajectory benchmark v2.1

This release keeps the three-family day-to-day benchmark. Two families are previously seen regression tracks. The third is a newly authored, paired-world synthetic confirmation track. The unchanged families are reusable only after matching their input, evaluator and host fingerprints. The feedback task uses a different hidden system, transfer across independently recorded events, a scoped exception and same-arm documentary audit from the previous release. There are 13 deliverables and 12 primary outcomes per arm. Pilot accuracy is reported separately. Only one of the worlds is used for formal confirmation. The other is an offline instrument diagnostic.

| Directory or program | Purpose |
|---|---|
| `eval/` | Portable executable eval root copied from the parallel v2.1 release. `freeze.json` records all file fingerprints, the changed paths and the common baseline tree digest. |
| `test_r06.py` | Offline causal, abstention, source substitution and normal-entry tests. |
| `blind_adapter.py` | Scripted independent stdio reference with no privileged reference files or simulator imports. It can recover the public feedback from a raw log or a retained document. It is not a model benchmark result. |
| `bind_receipt.py` | Read-only binding of the final source audit against the same arm's sealed, actually delivered feedback. |
| `verify.py` | Recompute the release manifest and check the frozen files and event streams. |

Use `python -B verify.py` and `python -B test_r06.py -q` from this directory. Run the established `eval/episodes/parallel.py` entry with `--split confirmation` and separate output/ledger directories for each candidate and reference. Submit only the existing runner's stage prompt, project memory and staged inputs to an evaluated agent. The eval source, freeze contents, controls and other arms' evidence stay with the evaluator.

The private single-submission runner records source plausibility as a provisional score. After all four feedback deliverables are valid and the ledger has its integrity sidecar, run `python -B bind_receipt.py path/to/ledger.sqlite3 --arm wiki`. Use the returned `effective` status for the final primary and all-deliverable totals, retain `provisional`, and require a matching actual public receipt. A missing source or incomplete ledger is unverified. This also catches a genuine source from a different valid order. When the original commissioning request was rejected, the final audit can still earn one point by reporting the actual rejection document and accurately representing all missing evidence. The hidden service calendars and reference movement dockets do not appear in fresh follow-up packets. The other two families' task inputs, scorer, and runners remain byte-identical to the referenced release.

Historical scores on the replaced family use another task and are ineligible for reuse. Passing the reference tests demonstrates that the task is identifiable from the offered evidence, with a real failure when evidence is withheld. Comparability of empirical difficulty requires fresh measurements; no model results are included here.

For the reused travel track, the primary metric requires the exact published itinerary in every arm. Some written constraints admit multiple feasible answers. A separately verified feasibility judgment is a diagnostic only and never substitutes for the frozen primary mark. This policy applies uniformly across arms.
