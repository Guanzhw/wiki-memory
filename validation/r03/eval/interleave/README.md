# 同项目、双 agent 的交错评测

测一条具体能力。印刷车间的 A 已查过装订件的分流规则并完成一张派工单。A 的同一会话继续工作前，B 用独立会话修改共享项目。A 接着收到另一张订单。评分器只检查实际提交的「工单号 → 柜台名」JSON。新版通知是否送达、通知有没有合并、模型是否取得新版正文，有各自的观测值。

## 跑法

在项目根目录运行。正式结果目录必须是新路径。
    
    python3 eval/interleave/track.py qualify
    python3 -B eval/interleave/test_track.py -v
    python3 eval/interleave/track.py run --probe both --policy targeted --seed 17 --out /tmp/print-demo-17

`qualify` 跑四个探针（无变动、只改无关公告、只改分流页、两页都有变动）及三种策略。发生相关变更时，B 连续两次编辑同一行，第二次的值才是最终版本。所有策略共用相同订单、初始库、种子及预期物。可改 `--seed` 换一组目的地名称。

用自己的读者接入同一个公开入口，B 仍由 fixture 完成可验证的编辑。将命令替换成绝对路径的可信宿主程序。要替换两个角色，用 `--agent-json`。

    python3 eval/interleave/track.py run --probe both --policy targeted --out /tmp/print-agent \
      --actor-a-json '["/abs/your-adapter"]'

Python 入口是 `run(new_folder, probe, policy, seed, actor_a, actor_b)`。每个 agent callable 接收一个 JSON 兼容对象并返回一个 action。CLI 每次请求启动新的适配器子进程，以 stdin/stdout 传同样的 JSON；宿主必须使用该包中对应角色的完整消息历史构造本次请求。包字段为 `protocol=wiki-memory-interleave/1`、`session`、`actor`、`project`、`operations` 与 `messages`。同一角色的两段任务共用同一 session 标识及前文，两个角色的会话相互独立。适配器只能选择一个 action：

    {"op":"read","ref":"routing"}
    {"op":"edit","ref":"bulletin","old":"09:00","new":"09:30"}
    {"op":"submit","artifact":{"P-710":"Maple","P-864":"Fir"}}

`messages` 的用户条目带 `task`；模型条目带 `action`；工具条目带 `op` 和 `result`；上下文条目带 `index` 或 `changed`。INDEX 只有逻辑引用及页名。变更通知仅有引用和版本。正文、旧值和新值经真实文件读取，工具结果在下一请求交给 actor。子进程使用独立的空工作目录和临时 HOME，不继承聊天历史或宿主凭据。外部接入属于可信适配器边界；空工作目录不能约束操作系统文件读取。部署真实模型时，应用程序只转交 packet 并执行上述返回操作；若其 agent 自带任意 shell 或文件浏览能力，应将它与评分源码及运行目录隔离。无需把评分器位置或密钥放入 packet。

可以单独迭代通知决策（Python 策略属于可信本地插件）：

    python3 eval/interleave/track.py run --probe both --out /tmp/print-candidate \
      --policy-module /abs/candidate.py:notifications

函数 `notifications(observed_reads, previous, delivered, current)` 接收四份独立映射的副本，即该会话已读非空正文的版本、上次检查时各页版本、此前通知的版本、本次各页版本，返回一组 `{"ref": ..., "revision": ...}`。返回值中多一个无关页面、少一个变化、错版本、重复通知或延迟通知，都可以让契约检查失败。工具和评分器保持一致。若要测试真实产品的订阅、存储及版本生成，应再接产品操作与观测端；当前可插拔范围是 agent 和通知决策。

## 离线校准

`qualification.json` 保存了默认种子下的 12 条逐探针记录。本次 12 条执行合计 0.0163 秒，另有 8 项回归在 0.647 秒内通过，含实际 stdio 子程序的端到端测试。下表使用只在看到自己曾读页面变更时回读的确定性读者，数据适用于测试灵敏度。

|通知策略|最终派工单正确|通知契约满足|差异|
|---|---:|---:|---|
|只通知读过的变更页|4/4|4/4|相关页多次更新只送最新一次|
|静默，所有通知丢弃|2/4|2/4|两个改过分流规则的场景沿用了旧值|
|向会话广播所有改动|4/4|2/4|两个改过公告的场景多发了一条通知|

两个补充读者说明归因边界。看到通知仍坚持旧值的读者会收到正确修订但交付出错；每次无条件重读的读者在静默条件下也能交出正确结果。交付评分不奖励阅读或通知次数。通知契约按 A 实际读过的页面计算。若 A 也主动读了公告，公告更新后来信是合理的；该题继续评分，单列的“未读页面不广播”探针留空。若 A 没有真实接收旧分流正文，或 B 的实际改动序列不符，该例标记 `setup_invalid`，交付分和契约分均留空。适配器报错同样留空。

## 复核时看哪些文件

- `artifacts/a-continuation.json` 是可独立重算的交付物。 `artifacts/a-initial.json` 和 `artifacts/b-maintenance.json` 保留校准单与 B 的确认。
- `events.jsonl` 按顺序记录 actor、session、阶段、请求序号、已完成的编辑、收到 adapter 响应的通知与正文送达，以及正式提交。修改回执和收到通知都不算阅读。把第一次 continuation 请求的通知版本与 B 最后一次 edit 版本比对，再找后续 A 的 `read_delivered`。调用错误没有可确认的送达事件。
- `project/` 保留两个会话共同操作的真实 Markdown 对象和 INDEX。 `result.json` 给出 setup、交付分、通知契约、读页及耗时。
- 这是通用印刷项目上的合成机制探针，采用固定请求边界，覆盖相关通知与过度广播。它不能测量生产调度中的任意竞态、存储锁、崩溃恢复、真实 IM 干扰程度或模型在其他项目上的端到端收益。
