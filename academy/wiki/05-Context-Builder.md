# 第 5 课：让下一轮有依据地使用历史

[课程地图](Course-Map.md) · [上一课：会话不等于记忆](04-Session-not-Memory.md) · [下一课：运营工作台](06-Operations-Workspace.md) · [回到首页](Home.md)

> 本课依据 M4.2 实现提交 [`6c5a8cc`](https://github.com/toupil111/ForgeAgent/commit/6c5a8cc)。第 00–04 课的实验使用 `codex/course-wiki-v1` 分支的 M4.1 版本；本课实验使用 `codex/m4-workspace-completion` 分支的上述提交。前一课里 `那昨天呢？` 调用 `echo`，本课在满足条件时会查询前一天，这是两个版本的真实差异。

## 学完要能回答

1. 历史保存在数据库后，还要经过哪些步骤才能成为本轮模型输入？
2. 为什么只取同会话、当前轮次之前且已完成的 Run？
3. 4 轮、1600 字符的预算如何选择整轮历史？怎样知道本轮用了哪些来源？
4. `make eval` 的 5 个新样本能证明什么，不能证明什么？

前置条件：完成[第 4 课](04-Session-not-Memory.md)，认识 Session、Run 和 Step；本地可运行 Docker、Python 3.11+、Node.js 20.19+ 与 npm。

## 先预测现象

在**新会话**里先发送 `生产日报 2026-12-01 A`，等它完成，再发送 `那昨天呢？`。第二轮会调用 `echo`，还是查询 `2026-11-30` 的 A 产线？如果换一个新会话，只发送追问，又会怎样？先记下预测，再做实验。

同样的页面和会话数据结构，在 M4.1 与 M4.2 会出现不同结果。关键问题是：Worker 有没有把经过筛选的历史交给 Model 端口。

## 从源码追一条数据流

```mermaid
flowchart LR
    DB[(PostgreSQL runs)] --> Query[只查同会话较早的已完成轮次]
    Query --> Builder[Context Builder：4 轮 / 1600 字符]
    Builder --> Context[ConversationContext：内容与来源]
    Context --> Loop[Harness Agent Loop]
    Prompt[本轮 prompt] --> Loop
    Loop --> Model[规则演示 Model]
    Model --> Tool[Registry 中的只读 Tool]
    Loop --> Steps[(Run Step：来源元数据)]
```

| 位置 | 负责什么 | 查看证据 |
| --- | --- | --- |
| PostgreSQL 查询 | 按 `session_id`、较早的 `turn_index`、`completed` 和非 `NULL` 结果取用户输入与最终回答；不取 Tool Step | [`load_completed_turns`](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/packages/platform_services/conversations/context.py) |
| Harness Context Builder | 再核对会话与状态，从最近历史中选择最多 4 个完整轮次、合计最多 1600 个 Python 字符，按时间正序输出 | [`ContextBuilder`](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/packages/harness_core/runtime/context.py) |
| Model 端口与 Agent Loop | 将当前输入、工具观察值和可选的 `ConversationContext` 分开传递；在 Step 中保存来源 Run ID、轮次、字数和省略数 | [`ports.py`](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/packages/harness_core/application/ports.py) · [`agent_loop.py`](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/packages/harness_core/runtime/agent_loop.py) |
| Worker 与演示模型 | Worker 在执行前构建上下文；规则模型只处理固定命令后的特定追问，日期计算后仍走原有只读 Tool | [`main.py`](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/apps/worker/forgeagent_worker/main.py) · [`manufacturing_demo.py`](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/apps/worker/forgeagent_worker/manufacturing_demo.py) |

构建器还会排除空回答，并从最近的已完成轮次往前取。如果一轮的输入加回答会超过剩余预算，就**停止**，不会截掉半轮或越过它挑更旧的一轮。失败或拒绝的轮次被过滤，较早的已完成轮次仍可能进入候选。独立 Run 没有 `session_id`，Worker 会传空上下文。Step 中只复制来源和预算元数据，不再复制历史正文。

`ManufacturingDemoModel` 仅在本轮输入为 `那昨天呢？`（代码也接受半角 `?`）、最近选中的已完成轮次是完整的 `生产日报 YYYY-MM-DD [产线]` 或 `生产分析 YYYY-MM-DD [产线]` 命令时，沿用命令类型和产线，日期减一天。其他自由文本走 `echo`。这里是可检查的规则演示，不是任意自然语言理解。

## 动手一：用两轮 Run 找到上下文来源

在前几课使用的仓库根目录，先保存自己的未提交修改，再切到本课的固定实现提交；如果尚未克隆仓库，先按[课程地图](Course-Map.md)取得代码。该提交早于本课文档，实验期间继续在 GitHub 的课程分支阅读课文。沿用同一个目录也会沿用 Docker Compose 项目，重建后端和前端时不会与前一课的容器争用端口。

```bash
git fetch origin codex/m4-workspace-completion
git switch --detach 6c5a8cc
test -f .env || cp .env.example .env
make install
make compose-up
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

最后一条命令应返回含 `"status":"ready"` 的 JSON。打开 `http://127.0.0.1:18080`，新建会话，依次执行开头预测的两条输入，等待各轮显示完成。选中第二轮，展开第一个“工具调用”步骤，再展开“模型回答”步骤；页面底部的 `SELECTED RUN ID` 可用来记录两轮 Run ID。

预期：第一轮的 A 产线日报包含计划 180、实际 170、一次合格 161、停机 30 分钟；第二轮调用 `production_daily_kpis`，参数为 `{"production_date":"2026-11-30","line_id":"A"}`，回答包含该日 A 产线计划 100、实际 96、一次合格 93、停机 5 分钟。第二轮 Step 的 `context.source_run_ids` 包含第一轮 Run ID，`source_turn_indexes` 为 `[1]`；历史正文没有重复出现在 `context` 元数据中。

再建一个新会话，只发送 `那昨天呢？`。它应调用 `echo`。这说明上下文按会话隔离，也说明规则不能在没有可用历史时猜测日期。

如果要直接核对服务端记录，从页面底部复制第二轮完整 Run ID，在同一终端运行：

```bash
COURSE_RUN_ID=替换为第二轮完整RunID
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}" | python3 -m json.tool
```

在响应的 `steps` 中检查工具名、参数及 `payload.context`。`used_chars` 是被选中历史输入与回答的字符数；`omitted_turns` 是未选中的已完成历史轮次数。在刚创建的两轮会话中，后者应为 `0`。

## 动手二：用自动检查找边界

回到本课仓库根目录执行：

```bash
make eval
```

预期先显示 M3 固定命令评估 `4/4 passed`，再显示 M4.2 上下文评估 `5/5 passed`。打开[五个样本](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/evals/datasets/m4_context_demo.json)逐条解释：日报追问、分析追问、其他会话、失败轮次，以及中间插入普通 `echo` 轮次。最后一个样本说明：**即使历史中还有日报命令，也只看最近选中的轮次**。

预算和顺序另由[Context Builder 单元测试](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/tests/unit/test_context_builder.py)检查。你可以从仓库根目录运行：

```bash
(cd backend && ../.venv/bin/pytest tests/unit/test_context_builder.py -q)
```

预期 4 项通过。重点看“最近一轮过长”的用例：构建器会返回空历史并记录 2 轮省略，而不会跳过过长的近轮去取旧轮。真实 PostgreSQL 的过滤和 Worker 两轮执行由[集成测试](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/tests/integration/test_sessions_store.py)覆盖；`make eval` 自身只调用规则模型和固定数据集，不会调用真实 LLM。

## 自检与答案

1. **历史 Run 为什么不能直接全部拼到本轮输入？** 需要限制长度、核对会话和状态，并留下来源；Tool Step、失败结果和待审批草稿不应混成已完成对话。
2. **第 2 轮的 Tool Step 能证明什么？** 工具参数和 `context.source_run_ids` 能证明这次规则模型依据了哪一轮；它不能证明模型具备通用语义记忆。
3. **第 2 轮输入是 `那昨天呢？`，前一轮为已完成的普通问候，会跳过问候去找更早的日报吗？** 不会。规则只查看最近选中的已完成轮次；评估样本 `intervening_echo_not_skipped` 期望调用 `echo`。
4. **1600 字符能当作模型 Token 上限吗？** 不能。这里按 Python 字符数做确定性选择，尚未接入模型 tokenizer、输出预留或供应商上下文窗口。
5. **历史来自同一会话是否等于已有企业权限隔离？** 不等于。当前本地演示没有正式身份和租户隔离，历史输入不能充当授权依据。

## 证据与下一步

[M4.2 任务与开发报告](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/tasks/M4_CONTEXT_BUILDER.md)记录了实际单元、PostgreSQL 集成、确定性评估和容器两轮验收；整体质量检查结果见[M4 收尾报告](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/tasks/M4_COMPLETION.md)。本课的实验命令基于该提交核对，运行输出仍以你自己机器的结果为准。

在笔记里画出“数据库查询 → Context Builder → Model 端口 → Tool → Step 证据”的路径，再写一个想支持的追问及失败条件。接真实模型之前，还需要单独设计身份授权、历史数据处理、Token 预算和真实模型评估；当前的 `make eval` 只验证确定性规则。
