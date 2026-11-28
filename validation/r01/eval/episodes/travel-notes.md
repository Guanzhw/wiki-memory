# 连续旅行规划

每个 split 有一条完整旅行组轨迹。先观察主办人的既定行程，随后五位旅客依照公开数据的原始顺序提出请求。每位旅客得到自己的原文和整座城市的餐饮、住宿候选目录，在新会话交付一份三天订单。下一份订单可能要求和前一位旅客同桌、同住或选择与某次实际预订价格相近的其他地点。未指定的时段沿用主办人的安排。每次提交后，runner 把本次原请求、实际交付和订单回执交给本臂的记忆系统，末次提交直接评分。

| 划分 | MemoryArena 旅行组 | 当地候选 | 待交付 | 明确要求同行的时段 |
|---|---|---|---|---|
| dev | 17，Atlanta | 39 家餐馆、11 个住处 | 5 份，每份 12 个时段 | 5 个 |
| confirmation | 34，Phoenix | 24 家餐馆、16 个住处 | 5 份，每份 12 个时段 | 6 个 |

grade 对照该旅客公开参考行程的全部 12 个餐饮与住宿时段。允许有无城市后缀的同一地点名称；三日均提交且所有时段一致才得到该参考订单的一分。其他满足原语言约束的地点也可能可行，因此该分数只能解释为**与参考订单一致**。每组固定列出 5 个交付，遗漏不会使分母变小。

diagnose 单独读取各臂已提交的订单，核对所有明确的同桌、同住要求是否跟随**该臂前人实际选择的合法地点**。提交省略和缺少一侧引用单列。两人共同填写不存在的地点算错。另列前人已偏离主办人安排时，有多少后人仍正确跟随。如果人人照抄主办人，他们能表面上一致，但这项有辨别力的分母为零。价格、菜系、评分等自然语言条件仍由参考行程一致率间接覆盖。

候选表按城市从独立 TravelPlanner 发布数据抽取整表，地点按名称排序，构造时不读取 MemoryArena 的旅客参考答案。工作树中只有当前题的公开候选表，当前旅客请求通过提示投递。各旅客的参考答案和未来请求留在评测宿主。

本任务是对官方 Group Travel Planner 的本地投影。原任务具备航班、餐饮、住宿、景点、里程和城市六种查询工具，并按自己的规则计算 PS、SPS、SR。本地保留两个完整组的原问题与全部旅客，固定航班与景点，直接给出住房和餐饮目录，使用上面定义的逐时段与同行指标。该结果不能当作 MemoryArena 全量分。两个 split 是同一任务家族的不同城市与人物，confirmation 表示在本项目常规调参中留出。[官方设置](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/setup_travel.md) · [官方评分](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/env/env_systems/travel_planner_env/eval.py)

## 来源、署名与本地重建

- 旅行组、主办人行程、旅客原问题和参考答案出自 Zexue He 等人的 *MemoryArena: Benchmarking Agent Memory in Interdependent Multi-Session Agentic Tasks*（2026）。作者为数据指定 CC BY 4.0。冻结 group_travel_planner/data.jsonl 的提交 da1a37c8b19280e18627ca01cf368195a5e1d92e，本包选取第 17、34 号组，保留原始字段和值，重排 JSON 格式并投影评分。[原始数据](https://huggingface.co/datasets/ZexueHe/memoryarena/blob/da1a37c8b19280e18627ca01cf368195a5e1d92e/group_travel_planner/data.jsonl) · [项目与许可](https://memoryarena.github.io/#license) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- 餐饮与住宿目录出自 Jian Xie、Kai Zhang、Jiangjie Chen、Tinghui Zhu、Renze Lou、Yuandong Tian、Yanghua Xiao、Yu Su 的 *TravelPlanner: A Benchmark for Real-World Planning with Language Agents*（2024）。HF 数据卡为 CC BY 4.0。冻结 validation_ref_info.jsonl 的提交 c0edcef5486863c597a7a070c0fa1860430c6343，按城市保留所有餐馆和住宿、去除重复地点与其余类别并排序。[原始目录](https://huggingface.co/datasets/osunlp/TravelPlanner/blob/c0edcef5486863c597a7a070c0fa1860430c6343/validation_ref_info.jsonl) · [许可说明](https://huggingface.co/datasets/osunlp/TravelPlanner/blob/c0edcef5486863c597a7a070c0fa1860430c6343/README.md) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

从 eval 目录运行离线自检。从上游重建时，两份输入按上述公开提交下载，脚本核对整个源文件 SHA-256 后生成四份数据，所用 SHA-256 固定在脚本与评测模块中。

```sh
python3 -B -m unittest -v episodes.test_travel
python3 -B episodes/travel_data/prepare.py /path/to/group_travel_planner/data.jsonl /path/to/validation_ref_info.jsonl /tmp/travel-slice
```
