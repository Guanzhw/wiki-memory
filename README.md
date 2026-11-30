# wiki-memory

让在同一项目工作的 OpenCode、Codex CLI 和 Pi 共享本地长期记忆。一个 agent 可以保存带出处的观察，另一个 agent 在新会话收到项目索引，并可沿链接阅读完整原件。三个宿主使用同一个 R07 引擎。记忆写入由 agent 显式调用。

## 安装

准备 Git、Python 3.11 或更高版本，以及你要使用的宿主。先克隆本仓库到一个会长期保留的位置。下面的命令都在**希望使用记忆的目标项目根目录**执行。三个宿主中只需安装你使用的那几行。

**Windows PowerShell**

```powershell
$Wiki = Join-Path $HOME "wiki-memory"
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
WIKI="$HOME/wiki-memory"
git clone https://github.com/Guanzhw/wiki-memory.git "$WIKI"

# OpenCode
python3 "$WIKI/integrations/opencode/install.py" --project .
# Codex CLI
python3 "$WIKI/integrations/codex/install.py" --project .
# Pi
pi install --local "$WIKI/integrations/pi"
```

安装后，在目标目录重新打开宿主，并按宿主提示信任你要启用扩展的项目。Codex 首次还需打开 `/hooks`，核对并信任新增的 wiki-memory 钩子，再开启新会话让它注入索引。已经克隆过仓库时，可以在原位置更新到包含 `integrations/` 的 `main`。历史评测标签 `release/wiki-memory-r07` 固定在适配器发布之前。安装指向克隆的源码目录，移动该目录后需更新宿主配置。

## 验证跨会话记忆

1. 在目标项目中任选一个已接入的宿主，让它“使用 wiki 记忆工具保存这条项目事实：预发布环境端口是 8317”。确认写入工具返回了来源引用。
2. 关闭会话。在同一项目中用同一宿主或另一个已接入的宿主新开会话，问“预发布环境用哪个端口？读一下记忆原件再回答”。
3. 检查答案是否为 **8317**，并查看读取工具返回的来源。换一个独立项目打开时，这条项目记忆应当不可见。

项目内子目录和同一 Git 仓库的 worktree 默认共享记忆，独立克隆各自保存。非 Git 项目按宿主绑定的项目目录区分。要让多个克隆有意共享记忆，可以为它们设置相同的 `WIKI_MEMORY_PROJECT`。设置 `WIKI_MEMORY_STORE` 为同一个绝对目录可指定本地存储位置。如果已用 Python 示例写过记忆，把这两个变量分别设为当时的 `--project` 值和 `--store` 路径即可读回。默认使用当前用户的数据目录，不需要另行启动服务或为记忆引擎配置模型。

宿主具体版本、索引何时重新注入、安装验证与卸载方式见 [OpenCode](integrations/opencode/README.md)、[Codex CLI](integrations/codex/README.md)、[Pi](integrations/pi/README.md)。引擎接口见 [Python 与 JSONL](plugin/README.md)，评测依据见 [七轮实验结果](RESULTS.md)。

使用 `wiki_delete(ref)` 可以删除写入回执或索引链接指向的原始条目。当前项目和新准备的索引会移除它；已固定的旧会话快照保留当时的记录，刷新后生效。这是逻辑删除，历史文件仍保留。读写逻辑引用可以使用反斜杠以及库内的 `.`、`..`。
