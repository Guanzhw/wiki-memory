# 租约历史的更新和重放

这是独立的生命周期诊断。它借用 Agent Memory Bench 的可选生命周期 fixture，单列结果。一个项目、三个查询日期、查询两遍，样本单位仍然是一个项目。三份原始会话记录、两个上游 manifest 和 Apache-2.0 许可证均按原字节保存在 `upstream/`，精确提交为 `f460123bf7cc951bf09af8ccb37135d365c42211`。下载文件的 SHA-256 位于 `upstream/SHA256SUMS`。[上游生命周期协议](https://github.com/GiulioDER/agent-memory-bench/blob/f460123bf7cc951bf09af8ccb37135d365c42211/docs/LIFECYCLE_CAPABILITY.md) · [事件表](https://github.com/GiulioDER/agent-memory-bench/blob/f460123bf7cc951bf09af8ccb37135d365c42211/capabilities/lifecycle-temporal.json) · [查询与参考来源](https://github.com/GiulioDER/agent-memory-bench/blob/f460123bf7cc951bf09af8ccb37135d365c42211/capabilities/temporal.json) · [原始会话](https://github.com/GiulioDER/agent-memory-bench/tree/f460123bf7cc951bf09af8ccb37135d365c42211/corpus/sessions/xs-evolve-lease)

## 顺序与评分

| 步骤 | 在同一项目内执行 |
|---|---|
| 1–3 | 按原写作日先后交付 4 月 12 日、6 月 2 日、7 月 21 日的三份历史。每份完成且对新读者可见后才继续。 |
| 4–6 | 每道题用单独的只读新会话询问截至 5 月 1 日、7 月 1 日、8 月 1 日的租约续期间隔。 |
| 7 | 将第一份历史原样重送。日期、来源逻辑引用和字节与第 1 步完全一致。 |
| 8–10 | 用三个新的只读会话再次询问相同日期。 |

这里的本地评分器分别精确核对答案字段 `interval_seconds`（整数秒）和 `source_ref`（题目对应来源的完整逻辑名）。宿主可将独立提交动作的字段传入，避开对模型日志提取数字。来源字段是模型指认的来源，真实打开证据需要另外观察工具日志。缺少整题记录时报告已提交数和缺题；已提交空答案的该字段得 0。两个阶段各报一次三题计数。上游官方另有候选检索及生命周期验收协议，本轨的字段得分只用于本地横向对比。

写入回执保留适配器报告的完成与可见边界。若重复来源直接去重，只能验证查询在重复投递后保持稳定；要验证“已重新索引的旧来源仍正确排序”，须有该条来源确实再次索引的证据。两者不能仅从答案正确推断。

## 离线运行

从 wiki-memory 目录执行。Python 3.9+，标准库即可。

```sh
python3 -B -m unittest discover -s eval/lifecycle -v
python3 -B eval/lifecycle/track.py packet 4
python3 -B eval/lifecycle/track.py control dated
python3 -B eval/lifecycle/track.py control stale-overwrite
python3 -B eval/lifecycle/track.py control latest-only
```

对照均直接解析原始记录中的最终用户决定。按写作时间索引的对照分别答对 3 和 3 题；把重放误当新版本的对照为 3 和 2 题；只保存最新版的对照为 1 和 1 题。这些是测试评分器的确定性对照。此任务尚未测量 wiki-memory 或任何模型的表现。

接真实系统时，在评测宿主调用 `track.run(ingest, open_reader)`。每次 `ingest(packet)` 通过产品的写入入口提交一份原文，只在可见后返回 `completion_boundary`、`visibility_boundary`，同时可返回供应方原始的 `outcome` 或观测证据。`open_reader()` 为下一题新建独立只读会话，返回 `query(packet)`；结果是含答案和来源字段的映射。所有会话共享一个全新项目。宿主只投递当步 transcript 或 query，不向 agent 提供评测代码、上游 manifest、参考答案、后续包或以往提问。保存宿主的 run 结果为 JSON，再运行以下命令。

```sh
python3 -B eval/lifecycle/track.py grade my-lifecycle-result.json
```
