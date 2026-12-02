# wiki-notes

wiki-notes 是供 agent 跨会话、跨宿主共同维护的项目笔记库。OpenCode、Codex CLI 和 Pi 可以打开同一页笔记、核对资料，并在项目事实变化时直接更新原页。

wiki-notes 不提供审计或操作日志。过时的知识可以直接修订或删除，无需为留痕保留旧规则。

agent 只保存能帮助后续任务的知识、决定和依据。不要按会话或日期追加操作流水和工作总结；已有结论变了就直接改原条目，使它描述当前事实，无需另写一条“从什么改成什么”。失效条目可以删除，没有值得复用的信息就不写。

原名 `wiki-memory`。已有安装可在原目录更新，原有笔记、项目绑定和 `wiki_*` 工具继续使用。兼容配置仍使用 `WIKI_MEMORY_*` 和 `.wiki-memory.json`。

## 安装

准备 Git、Python 3.11 或更高版本，以及你要使用的宿主。先克隆本仓库到一个会长期保留的位置。下面的命令都在**希望使用记忆的目标项目根目录**执行。三个宿主中只需安装你使用的那几行。

**Windows PowerShell**

```powershell
$Wiki = Join-Path $HOME "wiki-notes"
git clone https://github.com/Guanzhw/wiki-memory.git "$Wiki"

# OpenCode
py -3 "$Wiki/integrations/opencode/install.py" --project .
# Codex CLI
py -3 "$Wiki/integrations/codex/install.py" --project .
# Pi
pi install --local "$Wiki/integrations/pi"
```

**macOS / Linux**

```sh
WIKI="$HOME/wiki-notes"
git clone https://github.com/Guanzhw/wiki-memory.git "$WIKI"

# OpenCode
python3 "$WIKI/integrations/opencode/install.py" --project .
# Codex CLI
python3 "$WIKI/integrations/codex/install.py" --project .
# Pi
pi install --local "$WIKI/integrations/pi"
```

安装后，在目标目录重新打开宿主，并按宿主提示信任你要启用扩展的项目。Codex 首次还需打开 `/hooks`，核对并信任新增的 wiki-notes 钩子，再开启新会话让它注入索引。已经克隆过仓库时，可以在原位置更新到包含 `integrations/` 的 `main`。历史评测标签 `release/wiki-memory-r07` 固定在适配器发布之前。安装指向克隆的源码目录，移动该目录后需更新宿主配置。

## 验证跨会话记忆

1. 在目标项目中任选一个已接入的宿主，让它“使用 wiki 记忆工具保存这条项目事实：预发布环境端口是 8317”。确认写入工具返回了来源引用。
2. 关闭会话。在同一项目中用同一宿主或另一个已接入的宿主新开会话，问“预发布环境用哪个端口？读一下记忆原件再回答”。
3. 检查答案是否为 **8317**，并查看读取工具返回的来源。换一个独立项目打开时，这条项目记忆应当不可见。

项目内子目录和同一 Git 仓库的 worktree 默认共享记忆，独立克隆各自保存。非 Git 项目按宿主绑定的项目目录区分。要让多个克隆有意共享记忆，可以为它们设置相同的 `WIKI_MEMORY_PROJECT`。设置 `WIKI_MEMORY_STORE` 为同一个绝对目录可指定本地存储位置。如果已用 Python 示例写过记忆，把这两个变量分别设为当时的 `--project` 值和 `--store` 路径即可读回。默认使用当前用户的数据目录，不需要另行启动服务或为记忆引擎配置模型。

宿主具体版本、索引何时重新注入、安装验证与卸载方式见 [OpenCode](integrations/opencode/README.md)、[Codex CLI](integrations/codex/README.md)、[Pi](integrations/pi/README.md)。引擎接口见 [Python 与 JSONL](plugin/README.md)，评测依据见 [七轮实验结果](RESULTS.md)。

对新旧接口归档的文本，使用 `wiki_delete(ref)` 可以删除写入回执或索引链接指向的原始条目。当前项目和新准备的索引会移除它；已固定的旧会话快照保留当时的记录，刷新后生效。这是逻辑删除，历史文件仍保留。读写逻辑引用可以使用反斜杠以及库内的 `.`、`..`。

### Agent 工具

三个宿主都提供 `wiki_list`、`wiki_search`、`wiki_read`、`wiki_create`、`wiki_edit` 和 `wiki_delete`。宿主在会话启动及压缩后自动准备 INDEX，并在后续请求中提供已变更的可编辑 INDEX。

用 `wiki_create(text=...)` 建立可持续修订的知识页，用 `wiki_create(kind="source", text=...)` 原样归档依据。文本原件复用旧归档的索引、去重与读取路径，旧链接继续有效。归档返回的 `ref` 可以直接读取或删除。附件仍通过同一个创建工具保存。

### 维护页面和媒体

模型可以把经常变化的项目约定写成页面，再把入口写入 INDEX。比如在 OpenCode、Codex 或 Pi 中依次调用：

1. `wiki_create(title="退款约定", text="重试复用幂等键。")` 返回稳定的 `ref`。
2. `wiki_edit(ref=ref, before="复用幂等键", after="复用首次请求的幂等键")` 修改唯一匹配的文字。传 `field="title"` 可改名，已有链接仍有效。并发修改碰到同一处时，工具返回当前内容，供 agent 重读并决定如何合并。
3. 对注入的 `Editable INDEX` 引用调用同一个编辑工具，把页面链接写进导航。初始空 INDEX 使用 `before=""`。会话再次组装上下文时更新本项目的可编辑 INDEX，读过的本项目对象有新版本或被删除时给出提示。
4. `wiki_create(attachment_path="docs/退款时序.png", description="客户端与网关的重试顺序")` 将原始文件存入本地库。另一个会话可用 `wiki_search(media_type="image/*", query="网关")` 找到引用，然后用 `wiki_read(ref=ref)` 取回。检索匹配标题、文件名、说明和文本正文。
5. `wiki_read(ref=ref+"#xywh=0,0,100,80")` 返回原图与区域坐标。音视频可用 `#t=1,3`，文档可用 `#page=2`。插件保留原件及定位，不执行裁剪、转录或 OCR。文本引用支持 `#L2-L4` 行范围。

通用 MCP 可传图片、音频及二进制资源。当前 Codex CLI 安装器与 Pi 返回原图，其他媒体返回说明。已有 Codex 安装需重新运行安装器更新配置。OpenCode 2 交付文件块，非图片回执标明已交宿主；实测 OpenAI-compatible 路径对 WAV 与 MP4 只送达文本。OpenCode 1 返回说明。模型能否理解某种媒体取决于宿主及所选模型。可编辑对象按引用读取当前版本，删除后现有会话也无法通过工具再读取该对象。

### 一次修改同一页的多处文字

`wiki_edit` 的 `edits` 参数可以把相关修改一次提交。下面的调用同时更新正文和示例：

```json
{"ref":"wiki://payments/objects/example","edits":[
  {"before":"服务端口：8317","after":"服务端口：8420"},
  {"before":"localhost:8317/health","after":"localhost:8420/health"}
]}
```

每个旧片段都在当前同一字段的原文中匹配。片段唯一且互不重叠时一起更新，内容改变才增加一次版本。冲突时返回当前内容、原因和从 0 开始的 `edit_index`，整批不写入。单处替换仍可直接传 `before` 和 `after`。

### 子项目与共享记忆

在需要参与协作的仓库根目录放置 `.wiki-memory.json`。例如在 api 和 web 仓库各放一份：

```json
{"shared_projects":{"payments":"支付协议、退款语义和跨服务约定","observability":"跨服务追踪字段"}}
```

三个宿主在会话开始和压缩后的索引里注入项目名和用途。当前项目的来源仍留在原库；共享项目的正文按需读取。多个仓库需使用同一个本地 wiki-notes 存储。导航可以列多个项目，也可手动指定其他已知项目。

- `wiki_create(text="本地复现先启动 mock 网关")` 写入当前项目。
- `wiki_create(project="payments", text="退款重试复用同一个幂等键")` 写入共享库，回执的 `ref` 可直接保存或转发。
- 在 web 中调用 `wiki_search(project="payments", query="幂等键")`，再把结果的 `wiki://…` 引用传给 `wiki_read(ref=...)`。删除同样支持完整引用。
- 六个工具都接受可选的 `project`。显式选择项目的 list、search 返回带项目的引用；原有相对路径仍可在来源项目内使用。宿主在注入共享索引时自动固定相应视图。直接跨项目读取默认打开最新版本。

`WIKI_MEMORY_PROJECT` 仍可设置当前项目的名字。默认按仓库定位的项目使用 `repo-` 加 64 位十六进制摘要作为可转发的逻辑地址；该格式保留给仓库地址。

若希望 agent 开始任务时直接看到共享 INDEX，可由接收方逐项配置：

```json
{"shared_projects":{"payments":{"description":"支付协议、退款约定","mode":"index"},"observability":"跨服务追踪字段"}}
```

字符串和 `mode: "link"` 保留导航。设为 `index` 后，首次注入及压缩后刷新会附上 payments 自己的任务索引，链接指向当次共享视图。双方分别配置即可互相注入，仅展开直接配置的一层。默认写入仍归当前项目。
