# Optional early Luna reconciliation

This guard reprices the 756 settled physical responses in the original Factory Luna comparison. The old timing ledger carried their full $0.687497000 upper bound forward once under the existing $12.40 authorization. Two later corrections have already covered 917 and 531 different physical responses. This candidate adjustment also leaves R05, R06, Terra and Sol outside its scope.

| Early Luna category | Tokens | USD / million tokens | Amount |
|---|---:|---:|---:|
| Ordinary input | 121,997 | 0.10 | $0.012199700 |
| Cache reads | 3,659,941 | 0.01 | $0.036599410 |
| 30-minute cache writes | 1,132,178 | 0.125 | $0.141522250 |
| 12-hour cache writes | 0 | 0.25 | $0.000000000 |
| Output, including reasoning | 146,465 | 0.50 | $0.073232500 |
| **Total** | **5,060,581** | | **$0.263553860** |

Verified reduction in the recorded upper bound is **$0.423943140**. The result uses the default processing tier and all verified requests were short-context. The account may have other activity. These amounts come from per-request token accounting rather than an account balance query. [Luna model rates](https://developers.openai.com/api/docs/models/gpt-6-luna) and [provider cache accounting](https://developers.openai.com/api/docs/guides/prompt-caching).

## Provenance and disjointness

The original transport recorded unique provider response IDs and total input/output, but omitted the cache detail. The original Factory HTTP hook also stored each provider response's usage object in that same stage's journaled result. Stage identity, order, exact model, input count, output count and the time interval between a billing record and the next physical send give a complete one-to-one join. The largest observed hook delay was 0.063 seconds. Every cache-write subtotal agrees with its two TTL buckets, and input plus output equals the provider's total. All 756 original reserve-and-settle pairs reconcile to the old carried amount. The 125 original stages and the historical ledger each remain untouched.

The script pins the entire original comparison database, its recorded run manifest and the five original code file hashes. The original manifest was separately reproduced from the seed, official sources and code digests during the audit. Only billing and usage fields are selected for the join. It verifies the old carry-forward amount is recorded once, then excludes all response IDs present in the historical timing ledger's own sends, either other historical model, or the current fast ledger. It requires both preceding adjustments to be active and reverified. The four earlier unknown dispatches remain separate and retain their $0.256548875 reserve.

## Commands

Use the original live Python environment from the repository root. Verify and test without network access:

```sh
python -B research/cache_luna_prior.py verify
python -B -m unittest discover -s research -p 'test_cache*.py' -v
```

Only on a separate decision to activate:

```sh
pin=cce91c08fea4a4f9b3919b158fa4fdc1c87514cf873c2a2e2048d0232ddd0b38
python -B research/cache_luna_prior.py apply --expect-cohort "$pin"
python -B research/cache_luna_prior.py verify
```

For a fresh wave, use `python -B research/cache_luna_prior.py wave run` plus the usual arguments. It freezes all three guard scripts as dependencies. A previously frozen run cannot resume under the new dependency manifest. The launch process validates the pinned old and current data; inference model, route and forward upper prices are unchanged. It reserves the full potential output and discounts no future cache hits in advance. Each new receipt continues to store all measured tokens.

The application records one audit event and 756 unique provider IDs in a single transaction. Reapplying the adjustment is rejected. For a withdrawal after closing the new guards, use `python -B research/cache_luna_prior.py revoke --expect-cohort "$pin"`. Withdrawal is allowed while the prior two-cohort upper bound still covers all actual charges and outstanding reservations. Prior or new receipt rows are never edited or deleted. Losing either prerequisite makes the new guard ineligible.

The proposed implementation was verified against read-only production data and temporary synthetic databases. No production adjustment was activated as part of this work.
