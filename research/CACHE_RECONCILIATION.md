# Optional reconciliation of 917 Luna receipts

The repository includes a read-only verifier and an optional, separately invoked prepaid budget guard. All amounts are integers in nanodollars (1 USD = 1,000,000,000 nanodollars). The original USD 12.40 authorization, its expiration, and every original settled or unresolved dispatch continue to govern this workspace.

## Evidence

The fixed cohort contains 7,079,229 input tokens, including 5,595,406 provider-reported cache reads, and 251,885 output tokens. All 7,331,114 tokens still count toward research metrics. The verifier matches 917 unique provider response IDs to distinct physical sends in two records each. It hashes the original response ID, physical ID, model, input/cached/output quantities, request SHA256 and original upper cost. Each matching transport row must have a nonempty provider request ID. The original wire verifier required the official default-tier Responses route and the exact Luna model. The local cohort pin is:

```text
787d5cad166679b4e346c863937707b5f957b1d7cbdc4a1fe72a910a5f55c8ba
```

| Component | Tokens | USD per million | Conservative cost, USD |
|---|---:|---:|---:|
| Confirmed cache reads | 5,595,406 | 0.01 | 0.055954060 |
| Other input, all charged at highest 12h write rate | 1,483,823 | 0.25 | 0.370955750 |
| Output including reasoning | 251,885 | 0.50 | 0.125942500 |
| **Total** | **7,331,114** | | **0.552852310** |

The original 917 settled entries totaled USD 1.010846125 under the forward reservation price. The supported retrospective reduction is **USD 0.457993815**. The transport journal lacks distinct 30-minute and 12-hour cache-write counts, so all non-hit inputs receive the higher 12-hour write price. The model's published long-context price threshold is 272,000 input tokens per request. All pinned calls qualify for the ordinary tier. These are local cost bounds. An independently obtained provider invoice or credit balance is a different account record. [OpenAI Luna model rates](https://developers.openai.com/api/docs/models/gpt-6-luna) and [OpenAI cache-read and cache-write accounting](https://developers.openai.com/api/docs/guides/prompt-caching).

The source file fixes exact counts for the original proxy and nine other local journals. No chat transcripts or test questions are required. The original four unknown legacy outcomes remain reserved at USD 0.256548875. The verifier checks the existing historical proof, including the pin for those holds. New receipts cannot join the cohort by increasing its count or moving its timestamp.

## Verify and test

Run these from the repository root with the original lab workspace mounted in its existing locations. The test suite uses only temporary synthetic records, the frozen guard implementation and local files.

```sh
python -B research/cache_reconcile.py verify
python -B -m unittest discover -s research -p test_cache_reconcile.py -v
```

The production verification opens databases read-only and performs no application, reservation or inference. The status can be `unapplied`, `active` or `revoked`. The reported `original_upper_with_holds_nanos` covers all actual fast ledger entries at the read snapshot and can change as other studies run.

## Optional application and launch

Only when choosing to use the reconciliation, run the following in the original prepaid workspace. The offered commands have not been applied to the production database during implementation.

```sh
pin=787d5cad166679b4e346c863937707b5f957b1d7cbdc4a1fe72a910a5f55c8ba
python -B research/cache_reconcile.py apply --expect-cohort "$pin"
python -B research/cache_reconcile.py verify
```

For a **new** wave, replace the initial `python -B run_wave.py run` of the existing command with `python -B research/cache_reconcile.py wave run` and retain its normal arguments. Use the same Python environment as the regular live wave, including the existing proxy dependencies. The wrapper appends its own SHA to the wave's frozen dependencies. A wave previously frozen without it has a different dependency manifest; retain the old entry point and run directory for those historical results.

The standard guard has no adjustment hook. Calibration alone does not affect existing workers or ordinary launches. The optional launcher constructs a process-local subclass after the historical guard validates the real ledger. It offsets only the fixed, settled cohort's overestimate in the reservation calculation; the database's legacy history, charges, usage, unresolved holds and the four original dispatches remain intact. Parallel workers use the original shared SQLite transactions and the same budget ceiling. Ordinary workers continue to use their higher ledger bound. New requests still reserve using the original uncached rate and full maximum output. The live wrapper checks for explicitly selected premium cache lifetimes before token counting, since the original forward rate covers the default cache-write lifetime. Existing answer-input strings and tool arguments stay untouched. Every new settlement records the same full token counts and dollar upper bound as the original guard.

## Atomicity and withdrawal

Application inserts one audit event under a SQLite write transaction. It creates only the `wiki_cache917_audit` table and a sibling advisory lock. The event binds the fixed count, token quantities, cohort digest, price formula, guard digest and timestamp. The events are one-time and ordered. Every calibrated proxy holds a shared adjustment lock while running. Application or revocation needs the exclusive lock; an occupied lock causes the command to stop. The original ledger remains authoritative for live reserves, unknown responses and the prepaid expiration.

After all calibrated workers close, the following command appends a revocation event if the original, higher bound can still cover every existing charge and hold:

```sh
python -B research/cache_reconcile.py revoke --expect-cohort "$pin"
```

An application cannot be repeated after revocation. If later spending already consumed the adjusted headroom, revocation that would under-cover existing charges is refused. In that case ordinary, more conservative launches remain available, subject to their original funds check. Receipt records and audit history must be retained. A rollback must never remove new completed or unresolved requests by restoring a stale SQLite copy.
