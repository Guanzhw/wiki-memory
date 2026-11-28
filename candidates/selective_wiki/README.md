# 按重复附件选择既有 Wiki 视图

写入完全沿用 R01，本地逐字归档，每次写入均报告零模型调用。每个新会话按历史原件的内容选择视图。默认走 R01 证据索引。若超过 R01 原有首屏空间（3,000 字符）的历史附件，在另一份历史来源或当前获授权的工作材料中按 SHA-256 完全相同，则走 R02。匹配沿用 R03 的冻结检测器；同一次过去行动内的两个副本不算两个来源。

命中时，在独立的临时副本上调用 R02 原来的历史页生成与完整求解入口。因此首页、正文、表格、目录及逐字原件与独立 R02 在相同历史上的内容一致。未命中时直接调用 R01。项目名称、领域、题号和评分均不参与选择。两条路径都经相同 Codex CLI、MCP 工具和 ANSWER。当前工作文件仍由模型自行读取。正式交付沿用原生 ANSWER 文件的字节和 inode，外层保留前后项目哈希与分支证据 `selective_wiki`。提交后错误仍保留工件和错误状态。

合成差分测试分别对候选和参考实现独立入库，然后比较完整首屏、工作及记忆文件的列表和逐文件正文、原始字节、搜索结果和模型工具声明。进程级测试通过正式 stdio 入口、真实 Codex CLI/MCP 与本机模拟上游完成收据和交付验证。

```sh
python -B /workspace/wiki-goal/candidates/selective_wiki/adapter.py --evidence-dir /absolute/stage-evidence
cd /workspace/wiki-goal/candidates/selective_wiki
/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_selective
sha256sum -c dependencies.sha256
```

指纹清单包括实际复用的候选实现、冻结宿主、共享代理和 CLI。
