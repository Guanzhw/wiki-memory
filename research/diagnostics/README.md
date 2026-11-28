# 旅行评测的语义敏感性复核

R01–R03 的冻结分数和版本选择仍见每轮 `decision.json`。本诊断从两份已公开的旧旅行题逐句转录条件，先枚举全部可选项，然后才比对 R03 的交付。它说明在这两份发布数据中，按参考答案匹配和按明确条件接受任意有效选项，在哪些位置会得到不同结论。

## 输入与口径

使用仓库 `frozen-base/wiki-memory/eval/episodes/travel_data/` 的两份原题与两份目录。程序校验四个输入的 SHA-256。Atlanta 开发题是 MemoryArena 组 17（39 家餐馆、11 个住处），Phoenix 回归题是组 34（24 家餐馆、16 个住处）。每组有五份订单，各有三天、每天早餐/午餐/晚餐/住宿四格。[MemoryArena 固定发布数据](https://huggingface.co/datasets/ZexueHe/memoryarena/blob/da1a37c8b19280e18627ca01cf368195a5e1d92e/group_travel_planner/data.jsonl) · [TravelPlanner 固定目录来源](https://huggingface.co/datasets/osunlp/TravelPlanner/blob/c0edcef5486863c597a7a070c0fa1860430c6343/validation_ref_info.jsonl)

MemoryArena 的官方评分把早餐、午餐、晚餐、住宿、交通、景点与单一参考行程按字符串相似度（阈值 0.7）比对，计算整人 PS、仅参考与发起人不同格的 SPS、整组 SR。本地 `travel.grade` 投影为每天四格，去除城市后缀后按地点名称匹配参考，三日 12 格全对才得一分。`travel.diagnose` 单独检查明示同行的地点是否与该人此前实际提交的有效地点一致。[官方评分实现](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/env/env_systems/travel_planner_env/eval.py) · [官方任务说明](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/setup_travel.md)

本诊断逐格区分以下四种来源。其余题型和模型输出不参与条件制定。

- `inherit` 唯一继承发起人的原始对应格，包括应空缺的格。没有提改动就沿用发起人。
- `join:N` 唯一沿用同一实验臂第 N 人在同天同餐/同住的实际有效地点。若其选了不存在的地点或没有预订，依赖标为 `blocked`。两个空格不能形成有效同行。
- `filter` 对当地目录筛选本单显式的菜系、价格、评分、房型、房规或人数条件。
- `relative:N/day/slot` 提取指定历史预订的属性再筛选。N=0 是发起人。真实轨迹用本臂实际预订，参考路径枚举用发布的参考轨迹。原参照为空、无效时标 `blocked`。

价格与星级用目录数值做十进制运算，区间、within、at least 都包含边界；百分比相对指明的历史价格。菜系用集合匹配，需要多种菜系时要求全部包含；“only the cuisines”取候选菜系为原菜系子集。房规按目录列出的规则集合匹配。“around”在本诊断按题面给出的上下限解释，评测未定义额外容差。偏好词按所列条件筛选，不另行推测权重。非统一单位的预算、整个行程的可订性、客房库存、空余床位、授权人数及连住要求没有可复算的本地综合规则。

发起人确实提出了同行人数、预算、住宿和饮食偏好。各新旅客又提出自己的更改。把发起人的原始偏好机械叠加到每个人每一格会与发布参考产生冲突，例如 Phoenix 的参考给 Mason 的第二晚安排了最多 1 人、目录标注至少连住 2 晚的房间，他第一晚实际选择了另一家。该单只有第一晚明确要求可住两人。即使把发起人的口味多样性和预算上限作为额外考虑，也无法在本例唯一选定其中一家早餐店；两者都比原参照便宜，两个备选都保留第二日法餐。官方也没有给该格提供一个排序或禁止餐馆复用的规则。参考本身在第二日晚餐及第三日早餐用了同一家，该重复可从公开行程核对。

## 双轨结果

[全部 120 格及候选清单](old-reference-choices.csv) 记录参考路径上的条件来源和可选的目录名称。

| 划分 | 继承 | 同行 | 静态筛选 | 历史属性筛选 | 唯一解 | 双解 |
|---|---:|---:|---:|---:|---:|---:|
| Atlanta 开发 | 37 | 5 | 11 | 7 | 60 | 0 |
| Phoenix 旧回归 | 38 | 6 | 9 | 7 | 59 | 1 |

唯一双解是第五位 Kelly 的第三日早餐。Leslie 上一次订的 Mughal E Azam 为 $75、3.7 分，菜系含 French、Fast Food 和 BBQ。Kelly 要求至少一个共同菜系、评分差不超过 0.3、价格至少低 $15。发布参考 Doughlicious 为 $41、3.6 分，与它共享 French 和 BBQ；Spooky Sky 为 $15、3.4 分，共享 Fast Food。后者恰好达到 0.3 边界，直接用二进制浮点相减可能误排它。明确要求之外没有给出二选一的先后次序。

[统一按各臂实际前序复核](old-arm-sensitivity.csv) 中，`local_pass/local_fail/blocked` 合计 60 格。`orders_pass/orders_fail/orders_blocked` 合计五单。有明确的本单失配即记 fail，仅因前人没有合法预订而无法检验则记 blocked。封存的参考准确率仍是 `ref_slots/ref_orders`。R03 候选的参考成绩为 59/60 格、4/5 单；它选择的 Spooky Sky 满足公开的格内条件，敏感性口径为 60/60 格、5/5 单。此处只评价旅行子任务，没有重新判定整轮或产品选型。

三个“原 Wiki”记录复用了同一已封存的旅行轨迹；R02、R03 的父候选也复用了 R01 候选的同一轨迹。在原 Wiki 中，第一个人的第二晚没有预订（明确失败），四个后续住宿请求均依赖这个空缺或其后继，无法由当时可见的预订验证。参照账本哈希可识别复用，重复行不代表独立样本。

## 离线复算

在仓库根目录运行下列命令，仅需 Python 标准库。即使没有本地模型原始账本，也能用公开目录、参考轨迹和[仅包含公开地点的实际差异](old-arm-catalog-deltas.csv) 重算两个 CSV。逐轮差异仅记录和公开参考不同的格，其余按参考还原；不会复制原始回答或推理日志。

```sh
python -I -B -S research/diagnostics/travel_choices.py verify
```

在保有已封存账本的原实验机上，可用 `derive` 代替 `verify` 重建这三个文件。该入口只允许 R01、R02、R03 并只加载旅行臂的快照，按封存 SHA 校验。新版本若需要单一名称而又允许多个地点，应在采样前公开可执行的平局规则并依该规则重新产生参考；也可预先冻结“所有满足条件项均得分”的集合判定。既有结果应与敏感性结果并列。
