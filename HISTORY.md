# Wiki-memory 实验版本沿革

这里保存从已有源码、已封存结果补录的实验祖先。名为 `retro/` 的附注标签标识补录节点。每个提交使用实际补录时间，原实验的时间与来源证据分别记录。Git 父子只表示代码派生关系；查询是否入选须看相应结果的原决定。

|分支|用途|
|---|---|
|`history/baseline`|冻结原 Wiki 原型、v2.1 公开评测及其并行 Codex 宿主的源码基线|
|`history/source-wiki`|001，原文归档和选择性维护候选|
|`history/feedback-probe`|002，从 001 派生的同反馈回执开发探针|
|`research/target30`|从 001 派生的新研究目标；在此逐轮提交后续目标、候选和验收结果|

`provenance/*.json` 列出已复制文件的 SHA-256、原有来源记录的哈希，以及汇总数值的来源。公开基准中与题目一同发布的合成数据和上游公开 session 属于固定评测输入。账户记录、私有请求和新运行目录保存在仓库外。历史宿主是当时的文件布局；部分复跑入口依赖原机的目录与获准模型服务。

复核分支结构使用 `git log --graph --decorate --oneline --all`。在对应历史 tag 的工作树可用 `sha256sum -c provenance/baseline.sha256`（001 和 002 的增量另有自己的 .sha256 清单）。原 v2.1 公开核心的上游清单保存在 `frozen-base/SHA256SUMS`。
