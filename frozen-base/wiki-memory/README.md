# wiki-memory

wiki-memory 为 agent 提供跨会话项目记忆。首版设计使用共享本地文件库，宿主自动注入当前项目 INDEX，agent 通过统一工具操作主题页和原始资料。操作语义、并发行为和验收见 [v0.1 产品与接口规格](wiki-memory-spec.md)。

## 当前 CLI 原型（Python 3.9+）

以下命令用于验证已有的本地文件原型。示例中的 vault 参数属于原型配置。v0.1 的 agent 接口使用逻辑引用。

下面的命令演示从采集到交接。示例从空目录开始。

```sh
wiki() { python3 wiki.py --vault ./demo-vault "$@"; }
wiki project 搜索服务
source_link=$(printf '%s\n' '11 月 28 日实测：关闭分词缓存后，旧词条仍然出现。' | wiki capture 搜索服务 排查记录)
printf '%s\n' '关闭分词缓存后仍可复现旧词条。下一步检查索引刷新。' | wiki note 搜索服务 旧词条 --source "$source_link"
wiki home
wiki read '[[10-Projects/搜索服务/INDEX]]'
wiki read '[[10-Projects/搜索服务/topics/旧词条]]'
wiki read "$source_link"
wiki search 索引刷新
```

原型中的 capture 每次新增一份材料。同项目同标题的 note 会用提交的完整正文和来源替换旧主题页。原型最初的接口设想保存在[早期架构稿](ARCHITECTURE.md)。

## Auto-research 评测

[v2 连续项目评测与可运行命令](eval/V2.md) · [v1 快速交接评测](eval/README.md)
