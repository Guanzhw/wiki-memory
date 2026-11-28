# 外部迁移复核 · CL-Bench Codebase Adaptation

这份冻结清单用于开发候选收敛后的一次外部确认。保留公开基准中 `jazzband/tablib` 的整个仓库块，共九道真实 PR 修复题，官方顺序为 534、540、547、579、584、594、595、596、613。默认全基准还有十道 Tenacity 题。此处是一个完整仓库变体，结果单列，与内部开发分数及内部 holdout 分开。

上游提交为 `5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26`。[任务说明](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/codebase_adaptation/README.md) · [官方变体](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/codebase_adaptation/variants/tablib.json) · [任务实现](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/codebase_adaptation/task.py) · [评测容器与测试](https://github.com/pgasawa/continual-learning-bench/blob/5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26/src/tasks/codebase_adaptation/generic_runtime.py)

## 冻结内容与复核

`manifest.json` 记录基准和依赖锁文件的哈希、题序、每题的基础提交、问题文本、参考补丁、测试补丁和目标测试列表的 SHA-256，以及测试数量、命令和超时设置。字符串按原始 UTF-8 计算，结构化 JSON 按排序键与紧凑分隔符编码。参考补丁、测试源码和未来题目正文均未复制到本目录。

在本目录开始，用一个独立的上游检出目录复核。检出以后，`verify.py` 仅访问本地文件和 Git，不需要 Docker、模型或凭据。

```bash
transfer_dir="$PWD"
git clone https://github.com/pgasawa/continual-learning-bench.git /tmp/clbench-tablib-confirmation
cd /tmp/clbench-tablib-confirmation
git checkout --detach 5f8c50eb1e84b2eda2ef4faff757dfc812a0ea26
python3 "$transfer_dir/verify.py" "$PWD"
```

上游 CLI 要求命名 schedule（`src/cli.py`），任务构造器也会拒绝同时传入 `schedule` 和 `variant`。我们的 `wiki_tablib_holdout.json` 只保留官方 default 的 Tablib 阶段；验证器比较整个 stage 和每个实例 ID。把它安装到这份专用检出目录即可使用官方 CLI。此处默认冻结一轮原序复核，属于本评测选择。

## 准备好的机器上运行

需要 Python 3.13+、uv、Docker、已授权的目标模型和相应的官方 system 配置。在专用 runner 上固定镜像后再跑。下列命令使用数据集声明的同名本地标签，并将实际内容锁到已核对的 Linux amd64 镜像 manifest。

```bash
cp "$transfer_dir/wiki_tablib_holdout.json" src/tasks/codebase_adaptation/schedules/
uv sync --locked --extra codebase_adaptation
tablib_image=pgasawa2/continual-learning-bench
tablib_digest=sha256:52937bd3f190685801b4dac31bd0fb64bb7afcb6cbbd3d9f95470fd39be70ab2
docker pull --platform linux/amd64 "$tablib_image@$tablib_digest"
docker tag "$tablib_image@$tablib_digest" "$tablib_image:tablib"
.venv/bin/clbench run codebase_adaptation --schedule wiki_tablib_holdout \
  --system icl --system.model "${AUTHORIZED_MODEL_ID:?set an authorized model ID}" \
  --runs 1 --max-workers 1 --run-mode replicate --no-live-dashboard --dry-run
```

正式运行时去掉末尾的 `--dry-run`。以上命令演示上游内置的 `icl` 历史基线。该系统支持上游额外的 baseline phase，费用和耗时需把它算入。项目当前的 wiki-memory 尚未注册成 CL-Bench system。比较 wiki 前，须将相同的宿主、模型、温度、问题/动作通道和单题上下文边界接好，隔离各臂持久状态，仅向系统交付当期 Query、工具结果和该系统可读的历史。分别记录答题与记忆维护开销。上游原版 ICL 跨题携带历史，另做逐题新会话比较时应说明适配。

## 评分与结果解读

- 官方运行器在每个题目对应的基础提交上准备工作容器。实现会把官方测试补丁应用到这个容器，agent 可以通过正常仓库操作看到相应测试。提交后，评分器在新容器上去除模型对官方测试所占路径的修改，重新应用官方测试，并执行已指定的目标。模型看到提交结果和上游提供的反馈。宿主不把数据集、标准修复、评分轨迹或未来题目挂载给 agent。
- 同一仓库镜像支持多个历史提交。冻结公开镜像摘要只确认运行物的身份；本次没有审计镜像中的 Git 对象能否暴露后来修复。正式复核需标记借助未来提交或直接取回标准修复的轨迹，单独报告其对迁移结论的影响。
- 每题记录 `success`、`steps` 和官方四位小数 reward。步数上限参数为 40，固定版实现先递增有效非空命令的序号，第 40 次在执行前结束本题。成功时得分为 `round(1 - (steps - 1) / 40, 4)`，未成功为 0。另报基础设施/系统错误、已完成题数与实际成本，区分官方记零和未取得记录。
- 保留每题与同轮基线的配对差异。这里九题来自同一仓库，仅用于考察对这组软件维护任务的迁移。该数据集公开，模型预训练污染无法从此设计中排除。候选冻结之前不把这些实例、外部复核诊断或标准解交给优化器；若据此调参，再次复用这组题应标为开发复测。
- 已执行离线文件验证，另实测了上游 schedule 解析、九题顺序载入及 CLI 参数翻译，核对了公开 OCI 清单元数据。尚未安装完整的 CL-Bench 依赖执行上述 CLI dry-run，也未执行推理、镜像内容下载或完整 Docker 轨迹。运行时长、候选得分与运行环境兼容性仍待实测。
