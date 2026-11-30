# Independent acceptance of the frozen R07 memory engine

Freeze the original Wiki at `2e1d81ca287c3c4c410095f73bc89f7da8fb20a3` and R07 at `e4eeff0d5bd6c5a2da56404695450f593eb0401a`. Use the historical Codex CLI host, the original prepaid accounting and gpt-6-luna for both arms. Include all physical input and output tokens in answering and maintenance. Evaluate perfect primary accuracy first, then a strictly below 30% total token ratio. Report all 13 outcomes including the pilot, paired transitions by project and actual counts even if the gates fail.

A separate custodian authors and retains the private v2.1 form and scorer on a machine/account outside development access. Withhold whole projects. Use three fresh projects and the original 4/4/5 action structure. Use one familiar task mechanism with changed facts, exceptions and correct answers, and two structurally new histories (e.g. same-name entities across scopes and a superseded conclusion). Specify which project is in which class before inference. Keep questions, references, seeded instances, results and checkpoints private until both arms finish. Certify provenance and manually check semantic novelty; a different file hash alone cannot establish novelty.

Use the existing evaluator format and original scoring runner. The feedback scenario retains the four deliveries, pilot, after-submission feedback and same-arm final documentary check. Freeze the complete form tree with its actual event fingerprints and publish only the manifest digest before model calls. For each answer verify that it is determined by visible historical evidence. Qualify the grader offline with a correct witness and a plausible stale/incorrect witness.

In the established evaluation runtime the custodian runs:

```sh
python -B research/holdout/pair.py /private/form/eval "$FORM_SHA256"
python -B research/holdout/pair.py /private/form/eval "$FORM_SHA256" --out /private/result
```

The first command verifies inputs without inference. The second runs fresh original and R07 trajectories and releases the paired summary only after both seal. Supply `--resume` only for the same interrupted output. The two effective-summary.json files retain per-action and per-project evidence. No hidden test inputs or grades are distributed in this repository.
