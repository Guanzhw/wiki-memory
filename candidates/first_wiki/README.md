# 冷启动时直接呈现完整、短小的一手来源

这个候选只改变 R03 的首次资料呈现。只有项目尚无代理自己的交付、全部独立历史来源连同标题与导航可在已有 3,000 字符首页内完整展示、没有来源与当前工作文件逐字重复，并且父版本首屏确实缺少整份原文时，才按原来的接收顺序展示全文。每份历史的条件、行列、数字和标点都保持原样，提供已有原件链接和 SHA-256。只要一份不满足条件，就由原 R03 完整处理。

命中只替换本次会话的根 INDEX。工作资料、项目镜像 INDEX、归档原件、其他页面、工具及系统提示沿用父实现；仍可使用原链接核对每份资料。提交后错误仍保留真实工件和错误状态。未命中的普通和共享大附件会话直接进入 R03，证据记录也沿用父实现。零调用入库不变。是否减少读取与总 token 需以正式记录判断。

产品纯函数 `first.project(memory, work, incumbent)` 接受已归档资料、工作目录与父版本的首页文本。命中返回 `(首页文本, 对应来源定位)`，否则返回 `None`。宿主验证实际父首页与输入相同后才使用新文本。命中证据为 `first_wiki`，保留的父证据在 `adaptive_wiki`，实际展示的正文、来源和哈希在 `evidence_wiki`。

```sh
python -B /workspace/wiki-goal/candidates/first_wiki/adapter.py --evidence-dir /absolute/stage-evidence
cd /workspace/wiki-goal/candidates/first_wiki
/workspace/memory-experiment-20261119/venv/bin/python -B -m unittest -v test_first
sha256sum -c dependencies.sha256
```

合成测试对比独立入库的 R03，覆盖命中时只有一份根 INDEX 不同、未命中普通与共享大附件两条路径的文件和证据、完整材料的原字节与顺序、预算边界及回读。另通过正式 stdio、真实 Codex CLI/MCP 与本机上游替身完成交卷和回执核验。
