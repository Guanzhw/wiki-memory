# Direct shared INDEX versus project navigation

Public, synthetic engineering smoke test. Three fresh paired tasks on a shared invoice contract, a local exception and a local-only fact. Both arms have the same six callable memory tools and project contents. Only the peer index mode changes. Real Codex CLI, gpt-6-luna, isolated per-task stores and fresh sessions. The driver injects the project index returned by the production bridge at startup; the separate Codex host regression exercises actual startup and compression hooks. Model order alternates by task. Scoring is exact final-text match after trimming.

See public-pairs.jsonl for answers, per-stage usage totals and the replay labels. Both arms scored 3/3. Navigation used 31,414 input plus output tokens; index injection used 32,446. The 12 successful model receipts together had a governor cost upper bound of $0.008146375. This sample measures product behavior only; all tasks are public and no case establishes out-of-sample R07 performance.

In the historical Agent Factory workspace run `/workspace/memory-experiment-20261119/venv/bin/python -B research/shared_index_pair.py /path/to/fresh-output` to repeat. It uses the original prepaid model governor, and writes a local physical receipt journal.
