# Pi coding agent

这个包给 Pi 提供 wiki-memory 的五个原生工具，并在模型处理项目任务前加入当前索引。安装和读取依赖本地 Python 和完整的 wiki-memory 仓库。已使用 Pi 1.7.0、Node 24 和 Python 3.12 在 Linux 上验证。

## 安装

在想使用记忆的项目中运行以下命令。把路径换成 wiki-memory 仓库在本机的绝对路径，安装后保留这个目录。Pi 直接从仓库加载扩展。

```bash
pi install --local "/absolute/path/to/wiki-memory/integrations/pi"
pi list
```

重新打开 Pi，或在现有会话运行 `/reload`。Pi 会在受信任的项目里加载项目级配置。希望所有项目都能使用时，运行 `pi install "/absolute/path/to/wiki-memory/integrations/pi"`。个人安装仍按工作项目分别保存记忆。只试用一次也可以运行 `pi -e "/absolute/path/to/wiki-memory/integrations/pi/index.js"`。[Pi 官方包管理说明](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/packages.md) · [扩展说明](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md)

扩展会调用 `python3`，在 Windows 上尝试 `python` 或 `py -3`。需要指定解释器时，设置 `WIKI_MEMORY_PYTHON` 为可执行文件路径。Python 桥接和冻结引擎只使用标准库，扩展使用 Node 内置模块。

## 验证

1. 在项目的第一个 Pi 会话里说「请调用 wiki_ingest 记住：测试集群使用端口 8317。」确认工具返回来源引用。
2. 在同一项目里新建会话，问「测试集群使用什么端口？请用 wiki_read 核对出处。」索引会含上一会话保存的观察或通往原件的链接。
3. 其他会话写入新资料后，当前会话可调用 `wiki_prepare` 刷新，也可以等下一条用户任务。压缩后首次继续执行时会自动刷新。

| 工具 | 参数 | 作用 |
|---|---|---|
| `wiki_ingest` | `source` | 保存 agent 明确选中的观察原文并返回来源引用 |
| `wiki_prepare` | 可选 `prompt` | 刷新当前会话的索引，返回新正文 |
| `wiki_search` | `query` | 在当前会话的固定视图中搜索字面文本 |
| `wiki_read` | `ref` | 打开逻辑链接或相对页名，核对原文 |
| `wiki_list` | 无 | 列出当前视图可打开的文件 |

Pi 提供当前目录和会话 ID，Python 桥接确定项目。每次新任务使用其提示生成索引，当前任务的工具调用共享这份视图。扩展在 Pi 的 `context` 钩子中向请求临时加入一份索引，原始会话记录保持原样。收到 `session_compact` 时，下一次模型请求或读取会重新准备索引。只有 agent 调用 `wiki_ingest` 的内容会进入长期记忆。

## 离线宿主回归

在仓库根目录运行下列命令。第一行安装固定版本的测试宿主，第二行在临时目录测试真实的 Pi CLI 和 SDK。

```bash
npm install --prefix /tmp/wiki-pi-sdk @earendil-works/pi-coding-agent@1.7.0
node integrations/pi/test-pi.mjs /tmp/wiki-pi-sdk
```

回归覆盖个人安装、受信项目的本地安装、注册的五种工具、独立会话之间的读写、实际传给模型的消息转换、独立仓库隔离、压缩后索引刷新。测试由 SDK 写入合成压缩摘要并触发真实的压缩完成事件，使用临时记忆库，全程无模型推理。
