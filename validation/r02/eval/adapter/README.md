# 在独立容器里运行 agent

`oci_agent.py` 接收父目录 `run_eval.py` 的 `wiki-memory-eval/1` 请求。每次 ingest 或 solve 都启动一个新的 OCI 容器。默认驱动调用真实的 `codex exec --ephemeral`。替换为提供同一 stdio 协议的宿主时，题目、提交物和官方 checker 可以继续共用。

## 先做离线自检

在项目根目录执行以下命令。需要可用的本地 Docker daemon、Linux 的 `/usr/bin/python3` 和 `ldd`。

```sh
python3 eval/adapter/test_oci.py -v
```

自检从系统 Python 和一个本地假 agent 创建临时镜像，测试结束后删除。若本机 PATH 中有独立的 Codex ELF 可执行文件，它先通过真实 Codex tool shell 在隔离容器里执行一次离线文件操作。随后经过 Codex 参数路径和自定义宿主路径，验证独立会话、只读挂载、输入可见性、不同记忆臂、原型 CLI 写入与回读、磁盘交卷和指标解析。最后从 `run_eval.py` 的 smoke 入口给三个臂各提交一份刻意错误的文件，要求原 checker 三次判错。自检网络关闭，假 agent 产生的 token 数字只是测试数据。

## 实验里各臂能看到什么

| 阶段 | 带进模型上下文的内容 | 容器内的文件 |
|---|---|---|
| wiki ingest | 中性维护任务、当次原始历史、当时的项目 INDEX | `session.txt` 只读，空 `work/` 只读，`memory/` 可写 |
| none solve | 当前任务 | 可写的公开 `work/`，空的只读 `memory/` |
| raw solve | 当前任务、仅列历史文件名的 INDEX | 可写的公开 `work/`，只读的完整原始历史。agent 可自行检索和回读 |
| wiki solve | 当前任务、此前实际形成的项目 INDEX | 可写的公开 `work/`，只读的本臂 `memory/`。agent 可自行检索和回读 |

raw 的归档动作由 runner 原文复制完成。wiki 的知识选择留给 writer。默认 wiki 臂使用普通 Markdown 文件；加上 `--wiki-prototype /absolute/path/to/wiki.py` 后，wiki 臂持有项目现有的本地 CLI，并收到其真实 `project/note/capture/read/search` 操作说明。ingest 成功后会将原型生成的项目 INDEX 原文镜像到 runner 的入口。此配置测的是现有 CLI 可用的条件，宿主仍具备文件工具。它不代表 v0.1 五工具实现、压缩后再次注入，或已证实模型实际使用某个工具。

## 接入获准的模型

准备一份**本地已经存在**的干净运行时镜像，带 Python 3、shell、任务所用依赖与 Codex 的运行依赖。镜像只装宿主、工具与依赖。它应当独立于 benchmark 的源码、答案、其他工作目录和个人配置。用镜像 ID 或 digest 固定版本。`--codex-binary` 可只读挂载与容器同架构的独立 CLI 可执行文件；镜像已装合适版本时可省略。当前环境验证的 CLI 帮助为 `codex-cli 0.159.0-alpha.3`，支持本驱动使用的 `exec` 选项。

先用实际计划采用的镜像和 CLI 做免费预检。它使用普通 OCI 权限、强制断网，且不转发推理凭据。

```sh
python3 eval/adapter/oci_agent.py --image "$EVAL_IMAGE" --codex-binary "$EVAL_CODEX_BIN" --preflight
```

下面是正式入口的模板。先将 `EVAL_IMAGE`、`EVAL_MODEL`、`EVAL_NETWORK`、`EVAL_CODEX_BIN` 设为操作方实际固定的镜像 ID、模型 ID、只允许访问已获准推理网关的容器网络和本机独立 CLI 路径。网关在容器外管理供应商凭据；`OPENAI_BASE_URL` 指向网关，若 CLI 需要 token 则使用本次网关专用的受限 token。此命令一旦执行，就会真实调用模型。授权付费与用量由操作方决定。

```sh
adapter_argv="$(python3 - <<'PY'
import json, os, sys
from pathlib import Path
env = os.environ
print(json.dumps([
    sys.executable, str(Path("eval/adapter/oci_agent.py").resolve()),
    "--image", env["EVAL_IMAGE"], "--model", env["EVAL_MODEL"],
    "--codex-binary", env["EVAL_CODEX_BIN"], "--network", env["EVAL_NETWORK"],
    "--wiki-prototype", str(Path("wiki.py").resolve()), "--pass-env", "OPENAI_BASE_URL",
    "--pass-env", "CODEX_API_KEY"
]))
PY
)"
python3 eval/run_eval.py --split smoke --arms none raw wiki \
  --adapter-json "$adapter_argv" --adapter-id "$EVAL_IMAGE/$EVAL_MODEL/stock-wiki" \
  --pass-env OPENAI_BASE_URL --pass-env CODEX_API_KEY --out /tmp/wiki-memory-smoke-run
```

模板中的 `CODEX_API_KEY` 是变量名示例。选用自定义推理服务时，先验证所选 CLI 的鉴权与路由配置，必要时使用下述宿主实现。runner 的 `--pass-env NAME` 将指定的宿主环境变量传给适配器，适配器的同名选项只向容器传递显式列出的变量。不要把凭据值写进 argv、adapter ID、镜像或结果目录。默认容器网络是 `none`，镜像拉取策略是 `never`。Docker 或 Podman 的 bind mount 需要 daemon 能按相同路径读到运行阶段目录。

## 接入其他 harness

将 Codex 专用的 `--model`、`--codex-binary` 换成 `--host-json '["/usr/local/bin/my-agent"]'`。宿主在容器的 `/episode` 中启动，每次只运行一个全新会话，不复用远端线程。stdin 是一个 JSON 对象，保留 runner 的公开阶段字段，并提供 `session_prompt`（含自动注入的 INDEX 和本阶段任务）及 `injected_index`。宿主可把 `session_prompt` 作为模型输入，使用自身工具完成读写。无需把整个 JSON 再次注入模型。

宿主将正式提交物写入 `work/`，或在 wiki ingest 时将选择保留的记忆写入 `memory/`。成功退出时 stdout 只输出一个对象，例如 `{"status":"ok","metrics":{"input_tokens":120,"output_tokens":42}}`。指标可选，缺失表示未知。Codex 驱动从真实 `turn.completed` 事件中提取完整覆盖的输入／输出 token 数。原生 shell 能以多种方式读文件，驱动不从命令字符串猜测非空记忆读取数，也不把 INDEX 自动注入计为主动回读。自定义宿主可以上报实际观测到的工具和非空读取，runner 会报告覆盖数。

## 隔离和证据边界

只挂载当前阶段指定的输入树，外加显式选择的 CLI 单文件。HOME、CODEX_HOME、临时文件和进程都随容器销毁。写入者看不到下一阶段题目和官方判定器，答题者看不到隐藏测试和其他臂的快照。适配器对输入与输出树中的符号链接和特殊文件报错。原始 agent 输出、命令、stderr 和凭据不会写入适配器回执。

这个 Codex 版本为已经在外部隔离环境中运行提供了 `--sandbox danger-full-access` 模式。驱动仅在一次性 OCI 容器里选择这一模式，工具执行受**外层容器**的只读根、分阶段 rw/ro 挂载、调用方 UID/GID、默认 seccomp、丢弃全部 Linux capabilities、no-new-privileges 和隔离网络控制。在本机默认 Docker 设置下，内层 workspace-write 需要的 bubblewrap 命名空间被内核拒绝。实际 tool-shell 预检验证了外层约束有效。运行时不需要 privileged、宿主 Docker socket 或额外内核能力。

线上运行时，CLI 和它启动的工具共用容器网络。Codex 配置关闭内置 web search 和 shell 环境继承，但容器内进程不能作为彼此的凭据隔离边界；请使用部署侧实际限制到推理网关的出口，并将长期可计费凭据留在网关。适配器不能仅凭网络名称验证出口 ACL。镜像自带的其他 SDK / agent 由相应宿主维护内部工具策略。

此适配器隔离 writer 与 solver。正式评分使用父目录的官方 checker 路径；部署时应在单独的评测机或隔离的 grading worker 中执行真实候选代码。离线自检确认容器及协议行为；模型供应商实际返回的模型 ID、账单以及真实 agent 答题表现需在得到授权的模型运行中另外核验。
