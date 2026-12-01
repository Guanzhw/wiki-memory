# 新实例配对验收

冻结代码及题型后由运行器抽取种子。保存代码版本、种子和逐臂结果，指定同一 seed 可复跑。每题、每臂使用临时项目和独立 Codex 会话，判分逻辑和期望值留在外层。未交卷时停止，不计零。默认使用 Codex 已登录的 ChatGPT 账户，排除 OPENAI_API_KEY 和 OPENCODE_API_KEY。需要 Codex、Python、Pillow 和 DejaVuSans。

    python research/fresh_cases/run.py --check --out wiring.jsonl
    python research/fresh_cases/run.py --suite text --out text.jsonl
    python research/fresh_cases/run.py --suite media --out media.jsonl

文本有三组配对，分别考察局部例外、更新决策、同名对象范围。两臂预置相同记录。原 Wiki 通过冻结的 CLI 写入 Markdown，答题端从原 INDEX 及文件开始。产品臂通过公开 bridge 写入并提供产品 INDEX 和 MCP 工具。分数统计单值精确匹配；用量来自答题回合，不含模型维护成本。不可与历史 R07 的全周期 30% 门槛合并。

媒体有三组配对，给出相同的中性问句及记录标题。一个库里保留原图，另一个只保留说明，每对使用相同面板。题面没有提示搜索或读图。记录答卷、usage、成功的 wiki_read 和返回原图的次数。“UNKNOWN”是已回答但未命中；未交卷为 incomplete。

这是开发端已知题型上的新实例，只有数据抽样独立。无第三方持卷的情况下不能声称题型也独立。--check 仅检查真实写入与回读路径，绝不可报作模型成绩。
