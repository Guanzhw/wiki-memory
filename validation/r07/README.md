# Confirmation R07 · trajectory benchmark v2.1

This release keeps the three-family day-to-day benchmark. Two families are previously seen regression tracks. The third is a newly authored, paired-world synthetic confirmation track. The unchanged families are reusable only after matching their input, evaluator and host fingerprints. The feedback task uses a different hidden system, transfer across independently recorded events, a scoped exception and same-arm documentary audit from the previous release. There are 13 deliverables and 12 primary outcomes per arm. Pilot accuracy is reported separately. Only one of the worlds is used for formal confirmation. The other is an offline instrument diagnostic.

| Directory or program | Purpose |
|---|---|
| `eval/` | Portable executable eval root copied from the parallel v2.1 release. `freeze.json` records all file fingerprints, the changed paths and the common baseline tree digest. |
| `test_r07.py` | Offline causal, abstention, source substitution and normal-entry tests. |
| `blind_adapter.py` | Scripted independent stdio reference with no privileged reference files or simulator imports. It recovers both issued documents from the raw history or two separately retained records. It is not a model benchmark result. |
| `bind_receipt.py` | Read-only binding of both source orders and both delivered posts against the sealed same-arm ledger. |
| `verify.py` | Recompute the release manifest and check the frozen files and event streams. |

Use `python -B verify.py` and `python -B test_r07.py -q` from this directory. Run the established `eval/episodes/parallel.py` entry with `--split confirmation` and separate output/ledger directories for each candidate and reference. Submit only the existing runner's stage prompt, project memory and staged inputs to an evaluated agent. The eval source, freeze contents, controls and other arms' evidence stay with the evaluator.

The pilot and the plain-work transfer both generate a separate public response after the matching answer is committed. Two independent hidden factors can be varied in four counterfactual worlds without changing any current question. Exactly one world is scored. A correct transfer uses evidence from the first response; the subsequent exceptional order requires both. The final documentary check needs both original responses, including any rejection notices. The authored stdio control demonstrates these dependencies offline.

After a wave seals, the provisional last-action status must be reconciled with the same arm's actual two sources. Every scored R07 arm additionally requires a successful `bind_receipt.py` check. It binds both source work archives and exact posts to the ledger, checks that grading preceded each post, and checks that the corresponding ingestion happened before the next solve. It reports separate digests and the effective source-audit outcome. The existing wave summary's first-post verification alone is insufficient for R07. An unavailable or altered post makes the wave ineligible pending recovery of its original seal. The checks establish input availability at the stage boundary; they do not establish that a model used a particular source in its reasoning.

From the research root run all three independent commands against their respective fresh R07 origins:

```sh
python -B validation/r07/bind_receipt.py runs/r07-candidate/confirmation/ledger.sqlite3 --arm wiki
python -B validation/r07/bind_receipt.py runs/r07-original-feedback/confirmation/ledger.sqlite3 --arm wiki
python -B validation/r07/bind_receipt.py runs/r07-incumbent-feedback/confirmation/ledger.sqlite3 --arm wiki
```

Historical scores on the replaced family use another task and are ineligible for reuse. Passing the reference tests demonstrates that the task is identifiable from the offered evidence, with a real failure when evidence is withheld. Comparability of empirical difficulty requires fresh measurements; no model results are included here.

For the reused travel track, the primary metric requires the exact published itinerary in every arm. Some written constraints admit multiple feasible answers. A separately verified feasibility judgment is a diagnostic only and never substitutes for the frozen primary mark. This policy applies uniformly across arms.
