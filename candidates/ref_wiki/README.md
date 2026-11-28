# 重复历史输入的逐字引用

该候选保留 R01 原本的归档、INDEX、资料排序、定位及工具。只有当一次过去的行动包含与另一份历史来源或当前工作文件字节完全相同的长输入字符串时，才会在本次会话用引用代替该字符串。长输入沿用既有 INDEX 展示长度 3,000 字符的判断；只在一条历史内重复、或仅内容相似均不算匹配。普通小输入、独立观察、原请求、实际提交和反馈保持原来的字节和顺序。含歧义重复键的输入对象直接沿用原视图。

R01 始终从未经更改的完整归档生成首屏。命中后，临时视图里该来源的旧路径读出带有 “Reading view” 标记的 JSON。标记清楚说明已将这一个历史输入替换为可展开的引用，附两个普通文件链接。借助 `source-archive/inputs/<SHA>.txt` 可读同一份历史输入；`source-archive/verbatim/<SHA>.json` 保留这次历史记录的全部原始字节。两个 SHA 分别校验解码后的输入与完整历史事件。记录传输沿用原宿主 UTF-8 文本工具的换行显示行为；整份旧记录中的 JSON 字符串还保留输入里的换行与转义。原持久库中 SHA 命名的归档文件不会改写。模型可以自由展开资料，实际节省量取决于后续工具使用。

纯函数 `refs.project(memory,work) -> (overlays, proof)` 只读，返回相对路径与字节映射，以及每次替换原本的精确字节区间、对应 JSON 值摘要、替换文字和可回读的路径。正式入口按相同 R01 规则生成并注入 INDEX 后才应用读取视图，不从已投影视图重新做检索。未触发的会话直接调用 R01。两条路径均沿用原始 Codex CLI 与 MCP ANSWER，后端取证在 `ref_wiki` 下，初始检索证据在 `evidence_wiki` 下。

```sh
python -B /workspace/wiki-goal/candidates/ref_wiki/adapter.py --evidence-dir /absolute/stage-evidence
cd /workspace/wiki-goal/candidates/ref_wiki
/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_refs
sha256sum -c dependencies.sha256
```

离线合成测试对照独立运行的 R01、核查字节区间与完整工件，并通过正式 stdio、真实 Codex CLI/MCP 和本地上游替身执行资料展开和交卷。
