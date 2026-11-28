# 导出可恢复的研究进化树

一个交付包保存所有本地分支和标签，包括未入选的候选。正式结果由复核者指定为一个已经提交的汇总文件。在其提交所在分支执行以下命令，把文件名换成本轮真实汇总路径。打包程序只读取 Git 可达对象，工作树中的未提交结果不会被带入。

```sh
python3 research/package_evolution.py inventory --out /tmp/wiki-export-review.json
# 复核清单中的路径与内容 SHA-256，尤其核对新增结果文件、历史版本和文本摘录。
python3 research/package_evolution.py pack \
  --allow /tmp/wiki-export-review.json --result-ref HEAD \
  --result-file research/round-003/aggregate.json \
  --out /workspace/wiki-delivery-round-003
```

`--result-file` 是仓库内的相对路径，执行者负责确认其中是希望交付的正式结果，含未完成轮次的报告应标清证据状态。工具记录该文件 SHA-256 及 commit。输出目录必须是新目录；重做清单时指向新的文件名。旧清单出现任何新版本时，核对差异并重新导出。

**为什么审核全部历史。** Git bundle 会保存分支和标签能到达的所有祖先。在后来的提交删除一份日志，不会把它从早先的提交剔除。工具逐提交枚举文件，锁定已核验的三个历史 commit；新验证包中的公开评测镜像仅在相对文件名和 Git blob 与已核验基线均相同时自动放行。其他新增或改过的文件逐版本列入白名单。新加入的数据库、原始运行目录、常见凭据路径、未知二进制、符号链接等会使导出停止，提交与 tag 文本也会检查常见凭据格式。敏感信息可能以普通文字出现，因此仍需阅读新增材料；清单生成不代表内容已获准分享。

**交付与恢复。** 输出目录含独立 `wiki-goal.bundle` 及 `wiki-goal-evolution.zip`。ZIP 里只放 bundle、可直接阅读的 `EVOLUTION.txt`、记录所有引用和结果指纹的 `REFS.json`、`RESTORE.md` 及 `SHA256SUMS`。封包前执行两个本地克隆：镜像克隆逐项比较所有分支/标签并执行严格对象校验，普通克隆检查指定分支的 HEAD 和工作树。还会重新打开 ZIP 校验成员与字节。接收者解包后运行：

```sh
sha256sum -c SHA256SUMS
git clone --mirror ./wiki-goal.bundle wiki-goal.git
git -C wiki-goal.git fsck --full --strict
git clone ./wiki-goal.bundle wiki-goal
git -C wiki-goal log --all --graph --oneline --decorate
```

这可以恢复提交、实验源码及已提交的聚合证据。重跑真实模型还需匹配原来的 Codex CLI、模型、可用额度以及原部署的回执核验环境。冻结的旧宿主引用原工作区的绝对路径；账本、鉴权信息、模型响应和未提交的运行现场不随包携带。

**当前会话的私有交付方式。** 已验证 ChatGPT Library 的只读访问，当前也提供面向本人 Library 的本地文件创建入口。需要交付 ZIP 时，由获得授权的协调者通过该入口保存后核对返回的文件 ID、文件名和大小。打包工具本身不联网；本页编写时未执行上传、分享或写入测试。仅有本地工作区路径不能证明用户已收到可下载附件。
