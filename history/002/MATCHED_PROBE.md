# 固定首单反馈的开发探针

该探针只使用第一轮封存的开发集项目 `feedback/wiki`。两个写入条件读取相同的 pos1 记忆快照和 pos2 公开回帖原字节。程序核实回帖中的首单提交、供应商回执、题面和输入与原首单相符。开发集 pos3 的 `transfer` 题面、原工作文件与原评分器保持一致。原 pos3 答案不进入任何新的会话。

在 `/workspace/wiki-auto-research` 执行以下命令。输出路径应由本轮正式启动者选择。

```sh
/workspace/memory-experiment-20261119/venv/bin/python -B matched_probe.py --prepare --out /workspace/wiki-auto-research/runs/002-matched
/workspace/memory-experiment-20261119/venv/bin/python -B matched_probe.py --out /workspace/wiki-auto-research/runs/002-matched
```

`--prepare` 只检验历史来源、冻结依赖、运行 V1 的本地归档，并逐项对照 pos2 已封存的文件名、目录和字节。程序不会为它建立收费连接。正式运行才会启动 V2 的一次反馈整理和 V1/V2 各两次独立答题，顺序为 V1、V2、V2、V1。两类答题者各自读取固定的写后快照。每次启动都重新核对输入指纹。中断后在同一输出目录追加 `--resume`，逐阶段验收已提交产物，遇到未确认请求或已有错误记录则保留现场。

每个槽位的 `receipts.sqlite3` 和 `stage-evidence/` 供逐请求核验。答卷封存在各自的 `ledger.sqlite3`，通过模型身份、计费收据与共享账本校验后才进入原评分器。全部执行完毕后，`matched.json` 给出各次提交与评分，以及按条件和阶段汇总的输入输出 token、非空读取次数、模型会话数、实际请求数和费用上界。单一开发案例的两个配对重复可用来追踪模型如何使用同一回执，仅覆盖这段历史。

离线回归命令为 `/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_matched_probe`。它使用真实 Codex CLI、临时工作目录和本地替身上游。替身答卷与费用字段仅用于验证收据和评分链路。
