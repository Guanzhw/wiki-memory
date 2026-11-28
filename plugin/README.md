# wiki-memory 本地插件 · r01 实验入口

宿主绑定本地存储目录和项目键。把一份已经结束的观察以 UTF-8 原始字节交给 `ingest`，在下一个任务开始前用 `prepare` 取得该任务的项目索引，再把返回的 `index` 注入会话。模型可以按需搜索和打开完整来源。一个常驻进程或多个独立进程均可使用同一项目；无需 Codex、Agent Factory、网络、SDK、密钥或第三方 Python 包。此入口供评估 r01；默认产品版本仍由研究验收决定。

### Python

在包含 `plugin/` 的项目根目录运行，或将该目录加入宿主的模块路径。

```python
from plugin import WikiMemory

wiki = WikiMemory("/tmp/wiki-demo", "workshop")
receipt = wiki.ingest("交接记录\r\n旧铜合金在 83 °C 完成测量。\r\n".encode("utf-8"))
view = wiki.prepare("agent-a/task-2", "铜合金的实测温度是多少？",
                    {"public/job.txt": "请用该车间已经取得的证据。"})
# 宿主将 view["index"] 送进模型上下文；锚点列出原件引用、段落位置和摘录哈希。
hits = wiki.search("铜合金", session="agent-a/task-2")
full_source = wiki.read(receipt["source_path"], session="agent-a/task-2")
```

`public_inputs` 是本任务明确可见的「相对逻辑名 → UTF-8 文本或字节」映射。名称和可解码文本参与检索，当前工作文件不会被归档。把与冻结宿主完全相同的 prompt 与公开文件交给 `prepare` 才能逐字对照检索结果。仓库、评分器和宿主工作目录不需要提供给插件。

### 标准输入输出

`python3 -B plugin/wiki_memory.py --store /tmp/wiki-demo --project workshop` 接受每行一个 JSON 对象，逐行返回 `{"ok":true,"result":...}` 或错误。可在同一个进程完成多次交互，也可以每次重启。绑定的物理路径由宿主设置，不出现在注入索引或模型工具返回的逻辑引用里。

```jsonl
{"op":"ingest","source":"一份已结束的公开观察。"}
{"op":"prepare","session":"agent-b/task-3","prompt":"查找公开观察","public_inputs":{"brief.txt":"观察"}}
{"op":"list","session":"agent-b/task-3"}
{"op":"read","ref":"[[source-archive/catalog|来源目录]]","session":"agent-b/task-3"}
{"op":"search","query":"观察","session":"agent-b/task-3"}
```

`source` 或输入文件值也可采用 `{"base64":"..."}` 传递确切字节，便于保留换行。原文归档适用于 UTF-8；检索会跳过工作输入里无法解码为 UTF-8 的内容。`list`、`read`、`search` 省略 session 时读取当下持久项目，指定 session 时读取上次为该任务固定的视图。新任务重新 `prepare`，复用同一个 session 键会替换该键的视图。返回的搜索命中依次包含逻辑文件名、从 1 开始的行号及命中行文本。

### 持久化及可复核范围

- 归档和视图排序直接加载仓库中的 `candidates/source_wiki/source_wiki.py` 与 `candidates/evidence_wiki/evidence.py`，启动时核对两者的 SHA-256。依据为候选提交 `055ffe8e02099ad8f0cfd43c73fde6290ec01115`。独立分发时保留目录相对位置，运行时只需 `plugin/__init__.py`、`plugin/wiki_memory.py` 和这两个冻结文件，使用 Python 3.9+ 与标准库 SQLite。
- 原件、目录和持久索引均为普通 Markdown。每次新原件提交生成独立的项目快照；支持硬链接时重用未改文件，否则复制。项目局部 SQLite 记录已发布快照、会话视图，并串行化同一项目的写入。重复原字节沿用之前的快照。运行中断在发布前产生的临时/未引用快照不会成为当前项目；本实验入口不自动回收历史版本。
- 每个会话基于自己的已发布快照。注入、读根 `INDEX.md` 以及搜索该文件都会看到同一个临时视图，持久项目索引与旧版项目索引别名保持其原正文。新来源不会在进行中会话的读写之间突然出现。显式读原件返回参考宿主的 UTF-8 文本视图；归档字节是否逐字一致可核对 ingest 回执的 SHA-256。
- 这些接口覆盖 r01 实测的归档和上下文呈现。其组成不包含全套产品操作、实时广播、多模态理解或自动选定生产版本。模型调用、提示注入时机与实际阅读选择由宿主负责。

在完整仓库运行 `python3 -B plugin/test_wiki_memory.py -v`。测试用合成事务调用冻结的参考答题适配器，拿本地函数替代模型，对照索引全文、每个锚点、逐文件读取、搜索顺序与所有来源回执；另验证跨项目/会话、独立进程重启、并发去重和搬迁后的 CLI。
