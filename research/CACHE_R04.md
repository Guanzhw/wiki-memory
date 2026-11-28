# Optional R01–R04 cache reconciliation

The second cohort covers all 531 physical sends in 11 completed R01–R04 wave journals. Every response joins to the shared prepaid ledger on physical ID, provider response ID, model, token totals, original upper cost and request hash. Every matched transport row has a provider request ID. The 917-response cohort and its existing active audit are reverified separately. The second interval starts strictly after the end of the first and has independently pinned membership. Its 531 input/output receipts are settled, with no unconfirmed member.

| Cohort | Input tokens | Included cache reads | Output tokens | Old upper bound | Revised upper bound | Reduction |
|---|---:|---:|---:|---:|---:|---:|
| Original | 7,079,229 | 5,595,406 | 251,885 | $1.010846125 | $0.552852310 | $0.457993815 |
| R01–R04 only | 3,670,014 | 2,812,089 | 133,380 | $0.525441750 | $0.309292140 | **$0.216149610** |

Both reductions total $0.674143425 against the original prepaid USD 12.40. Four legacy unknown outcomes retain their original combined reserve of $0.256548875. These are local upper bounds; actual account balances may also reflect other usage. Existing reserves, all tokens including cache hits and reasoning, and all original charge records remain intact. Both cohorts value documented cache hits at $0.01 per million tokens; all other inputs are charged at the highest $0.25 per million write price. Default-tier short-context Luna output is $0.50 per million. [Luna rates](https://developers.openai.com/api/docs/models/gpt-6-luna) and [cache billing](https://developers.openai.com/api/docs/guides/prompt-caching).

## Read-only verification

From the repository root, using the original live Python environment:

```sh
python -B research/cache_r04.py verify
python -B -m unittest discover -s research -p 'test_cache*.py' -v
```

The two free-balance fields are computed at a consistent local database snapshot. The combined value is hypothetical until the second application is active. Verification reads only the two reproducible cohort selections, their journals and run provenance. It performs no model calls.

## Optional use on a fresh candidate wave

```sh
pin=98c67b875fc26182d91ca1ff9214ba070426d28d6010796fcd7b6183ff597b77
python -B research/cache_r04.py apply --expect-cohort "$pin"
python -B research/cache_r04.py verify
```

Use the ordinary R01 incumbent control entry point for R05 to keep its original frozen dependencies and funding behavior. For a **fresh candidate** wave only, use `python -B research/cache_r04.py wave run` followed by the same arguments as the original wave. Both the original and extension launcher are pinned in its wave fingerprint. Existing waves keep their original launcher; the new launcher cannot resume an old fingerprint. This changes budget verification in the host process; prompts, model, CLI, scoring, reservations, token counts and settlement prices still use the established path. Every new physical request is reserved at the full conservative forward rate, with no predicted cache discount.

Activation adds `wiki_r04_cache_adjustment` events and `wiki_r04_cache_members` with unique physical and provider IDs in one SQLite write transaction. A second activation cannot duplicate the credit. Each combined guard holds shared leases on the original calibration and its extension while running; the original guard can continue using its original, smaller headroom. Both variants use the same SQLite transaction for each physical reservation. No new funds, balance additions, API settings or expiry overrides are involved.

```sh
python -B research/cache_r04.py revoke --expect-cohort "$pin"
```

Revocation appends an event only after all combined workers have closed and the one-cohort upper bound can cover all charges and reserves. It keeps all original charges, pinned member IDs and the first adjustment intact. Revoking the first also makes the extension ineligible. Neither cohort can be applied twice. Extended launchers require the old and new receipt journals to remain independently readable.

The implementation delivered here performed read-only production verification and synthetic temporary-database tests only.
