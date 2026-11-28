# 开发期实测证据

**回执对照。** 第一次措辞要求在没有厂商校准表时保证两份证明均达标，一位试读者返回空订单，理由是无法核实预设。该次开发尝试不计入正式结果。冻结题明确允许订购探索性样张。新的工作会话提交了 pilot.json；评分方以相同试印单产生两种校准下的实测回执。随后由两个新工作会话仅根据本臂的公开历史摘要和相同的复印订单返还 order-a.json、order-b.json。两次最初的文件路径转交均未获得有效答卷，改为在会话内转述公开材料；计分使用实际提交的两份 JSON。技术上两种环境都由同一确定性模拟器运行，没有声称实物印刷或真实供应商回复。

运行 `python3 -B evidence/v2/verify.py` 可重算结果。要自行制作精确的无摘要数据包，可分别用 `episodes/receipt_probe.py pilot`、`episodes/receipt_probe.py branch original evidence/v2/pilot.json` 和 `branch alternate`。读者只见它所在的一个分支。独立工作会话没有返回模型 ID 和 token 收据，不据此做模型间比较。

**同一读者的交错更新。** A 的实际 JSON 操作经本地 stdio 中转到正式调度，保持同一聊天上下文，B 是脚本维护者。A 收到初次任务和 INDEX 后请求 routing，第一份派工单提交后由 B 变更。第二份任务只附变更的引用与版本。A 再次读取了正文，随后交付。reader-exchange.json 保存四个请求中完整的宿主消息和交回的操作；聊天中只增量转交 A 此前未见的消息。events.jsonl 与 result.json 记录首次实测。复验程序逐请求比对最终版发给 A 的消息、重放 A 已提交的操作，再核对交付与通知评分。用时包含协调排队时间。

[回执对照结果](receipt-result.json) · [交错更新结果](interleave/result.json) · [交错事件](interleave/events.jsonl) · [实际读者的四次操作](interleave/reader-exchange.json)
