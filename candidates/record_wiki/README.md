# 可回读的来源记录

每份已结束的观察或交付都先逐字归档，维护全程在本地执行。会话 INDEX 分为独立项目材料和先前实际提交。独立材料中带前后说明的 JSON 块、CSV 表可按记录路径展示。每行保留字段名，原来的日期、币种和单位随来源显示，JSON 数字保留符号和有效位数。字段缺省、显式空值和字符串保持不同，较早与较晚的矛盾资料并列。较短来源完整展示，较长来源列出可回读的全文页，相关摘录明确标明范围。格式歧义时保留原件。

每次历史行动的 S 页包含当时的完整请求、输入、实际提交及外部回帖。INDEX 显示它的来源号、字段和值；收到外部回帖时，读者还能在同一处核对当时的输入。插件逐字显示回帖，保留其认定、否定或仅确认收件的措辞。插件不会自行推断某项结论得到验证。旧输入较长、被复用或与当前工作材料完全相同时使用按内容寻址的全文链接。同名新版本不覆盖旧版。原始事件始终可按 SHA-256 定位和回读。

纯函数 `records.render(memory, prompt, work)` 返回首页正文、派生文件的路径与字节、可审计来源定位和展示范围。它只读历史存档，当前工作材料只用于匹配或检索。正式适配器在临时目录呈现这些文件，原 Codex CLI/MCP 和 ANSWER 处理本轮读取与提交，运行结束后核对持久记忆未变。分支证据在 `record_wiki`，源索引在 `evidence_wiki`。模型调用与原 token 计量接口相同。

```sh
python -B /workspace/wiki-goal/candidates/record_wiki/adapter.py --evidence-dir /absolute/stage-evidence
cd /workspace/wiki-goal/candidates/record_wiki
/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_records
sha256sum -c dependencies.sha256
```

测试使用合成来源及回环上游替身，完整运行正式 stdio 入口、真实 Codex CLI、MCP 工具与文件提交。
