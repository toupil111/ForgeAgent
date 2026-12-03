---
title: "知识点 01：为什么 Agent 需要 Harness——从模型决策到可控执行"
status: reviewed
related_commit: "74c8b39"
related_issue: "tasks/TECHNICAL_ARTICLE_01.md"
source_files:
  - backend/packages/harness_core/application/ports.py
  - backend/packages/harness_core/runtime/agent_loop.py
  - backend/packages/harness_core/tools/registry.py
  - backend/packages/harness_core/infrastructure/postgres_runs.py
  - backend/packages/harness_core/infrastructure/redis_queue.py
  - backend/packages/harness_core/workflows/approval.py
  - backend/apps/worker/forgeagent_worker/main.py
  - backend/apps/worker/forgeagent_worker/manufacturing_demo.py
  - backend/packages/domain_services/reporting/service.py
test_files:
  - backend/tests/unit/test_agent_loop.py
  - backend/tests/unit/test_manufacturing_demo.py
  - backend/tests/integration/test_run_store.py
---

# 知识点 01：为什么 Agent 需要 Harness——从模型决策到可控执行

用户输入精确命令 `生产日报 2026-12-01 A` 后，当前演示模型会提出调用 `production_daily_kpis`。但这只是一个**决策提议**。工具是否存在、参数是否合法、任务是否已经取消、结果保存在哪里，都不能由这句模型输出自行决定。ForgeAgent 把这些控制放进 Harness：模型负责提出下一步，运行时负责执行边界和记录，制造业务服务负责计算 KPI。

这篇文章讲的是 [生产级 Agent Harness 知识体系](../../docs/learning/production_agent_harness_mindmap_and_prompt.md)中的 **Agent Runtime / Loop**。它以实现提交 [`74c8b39`](https://github.com/toupil111/ForgeAgent/commit/74c8b39) 为源码基线；最初的模拟 Loop 来自 [`0495ac1`](https://github.com/toupil111/ForgeAgent/commit/0495ac1)。下文的“当前实现”均指这一基线。文中的模型是固定规则演示适配器，生产、质量和设备数据也是本地模拟数据。后续 M5.2 增加了[本地身份与租户边界](https://github.com/toupil111/ForgeAgent/commit/bb9fbe9)，M5.3 增加了[OpenTelemetry 运行链路](https://github.com/toupil111/ForgeAgent/commit/f61b204)；这两项不属于本文引用的 Loop 实现基线。

## 从架构看：Harness 放在什么位置

ForgeAgent 的平台内核要能接不同业务域，因此 [Agent Loop](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/runtime/agent_loop.py) 不导入制造模块，也不知道“达成率”怎么算。Worker 在进程入口装配模型、Registry、RunStore 和业务 Tool；Tool 再调用普通 Python 业务服务。未来若换成其他业务，主要替换适配器和服务，不应把制造规则写进 Loop。[ADR-001](https://github.com/toupil111/ForgeAgent/blob/74c8b39/docs/ADR.md) 记录了先用模块化单体和异步 Worker 的决定，[ADR-002](https://github.com/toupil111/ForgeAgent/blob/74c8b39/docs/ADR.md) 记录了自研 Harness Core 与 LangGraph 的分工。

```mermaid
flowchart LR
    UI[Vue 工作台] --> API[FastAPI]
    API --> RS[RunStore 端口 / PostgreSQL 适配器]
    API --> Q[Redis：Run ID 队列]
    Q --> W[Worker：领取与恢复]
    W --> RS
    W --> L[Harness Agent Loop]
    L --> M[Model 端口：提出下一步]
    M --> L
    L --> R[Tool Registry：注册、参数校验、等待超时]
    R --> L
    R --> T[制造只读 Tool]
    T --> S[生产 / 质量 / 设备 Python 服务]
    L --> RS
    RS --> DB[(PostgreSQL Run / Step / Event)]
    W --> G[LangGraph：显式审批流程]
    G --> DB
```

图以独立 Run 的创建路径为例；会话入口还会经过会话存储和轮次分配。这里有两条值得分清的边界。**Agent Loop 管一次执行中“模型 → 工具 → 模型”的循环**；有数据的分析结果需要人工决定时，Loop 先保存草稿 Model Step，Worker 再以 Run ID 启动 LangGraph 审批图。图保存 Run ID、中断位置以及恢复后的决定和分支结果，不复制分析草稿。中断持久化之后，Worker 才把草稿写入 Run 并设为 `waiting_approval`。另一条边界是 **Tool 只适配业务能力**：当前演示模型按固定规则提出工具名和参数，Registry 按该 Tool 的 Schema 检验日期等参数，KPI 公式由业务服务执行，模型下一轮收到的是 Tool Observation。当前 Model 端口没有注入工具 Schema；真实模型如何获得工具说明仍需设计。

## 知识点：决策是数据，执行是受控动作

[端口定义](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/application/ports.py)把模型返回值收敛为两种类型：`ToolCall(name, arguments)` 或 `FinalAnswer(text)`。`ToolObservation(name, result)` 把工具结果送回下一轮。`Model.decide(prompt, observations, context=...)` 只负责产生其中一种决策；它没有直接调用业务服务或写数据库的接口。

看一个实际路径：演示模型收到精确的 `生产日报 2026-12-01 A`，先返回 `ToolCall("production_daily_kpis", {"production_date": "2026-12-01", "line_id": "A"})`。Loop 将工具名交给 Registry，Registry 校验后调用只读 Tool，Tool 调用 `DailyReportService`。Loop 把结果保存为 Tool Step，并将它作为 Observation 传回模型；模型再返回文字答案，Loop 保存 Model Step 和终态。[演示路由源码](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/apps/worker/forgeagent_worker/manufacturing_demo.py)与[对应测试](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/tests/unit/test_manufacturing_demo.py)可以逐项核对这条路径。模型没有计算 94.44% 的达成率；这个值来自确定性的日报服务。

Loop 中最关键的执行顺序如下，节选自当前源码：

```python
decision = await self.model.decide(prompt, observations, context=context)
if await self.store.is_cancelled(run_id):
    return None
```

模型等待期间可能发生取消，所以拿到决策后还要重新读状态。若是 `ToolCall`，Loop 先写 `tool_started` 事件，再调用 Registry；调用返回后再次检查取消，之后才保存 Tool Step 并把结果交给下一轮。若是 `FinalAnswer`，Loop 保存模型步骤；普通 Run 随即结束，有数据的分析 Run 则由 `defer_completion` 留在运行态等待审批图。Loop 默认最多执行 4 个步骤；模型持续要求调用工具时以 `Step limit exceeded` 失败终止。[完整循环](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/runtime/agent_loop.py)比“调用模型一次”多出的正是这些控制点。

## Registry 解决的是工具入口问题

[Registry](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/tools/registry.py)只调用显式注册的名称，拒绝重名、未知工具和不合法参数。它在执行前用工具自己的 Pydantic `arguments_model` 验证参数，再用 `asyncio.wait_for` 限制本次等待时间。一个最小的边界是：

```python
tool = self.get(name)
if tool is None:
    raise ToolError("Tool is not registered")
```

因此，模型返回 `ToolCall("delete_all_records", ...)` 不会让系统凭空获得删除能力。当前 Worker 只注册 `echo`、`production_daily_kpis` 和 `manufacturing_daily_analysis` 三个演示 Tool，后两者读取本地模拟业务服务。[Worker 装配](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/apps/worker/forgeagent_worker/main.py)说明了这些能力在哪里进入 Harness。

“已注册”仍不等于“已授权”。在本文基线中，Registry 没有依据用户、租户或数据范围执行 Policy；接口也没有正式身份认证。它能拦住未知工具与无效参数，**不能充当企业权限系统**。后续 M5.2 已在 API 层增加本地身份、角色和租户范围控制，仍未让 Registry 承担工具级 Policy 或制造数据范围授权。同样，`wait_for` 只限制协程等待；如果未来 Tool 调用外部写入系统，超时或取消不等于外部副作用已撤销，还需要业务幂等键与独立的授权和补偿设计。

## 为什么状态要离开模型，进入数据库

一次 Run 经过 API、Redis 和 Worker。API 先在 PostgreSQL 写入 `queued` Run 与起始事件，再把 **Run ID** 放进 Redis；Worker 从队列拿到 ID 后，用数据库条件和租约领取任务。[ADR-003](https://github.com/toupil111/ForgeAgent/blob/74c8b39/docs/ADR.md) 的设计理由是让 PostgreSQL 成为 Run、Step、Event 的权威来源，Redis 只承担进程间交接。页面的 SSE 也按事件 ID 从 PostgreSQL 读取。

这三种记录回答的问题不同：

| 记录 | 回答的问题 | 当前实现中的例子 |
| --- | --- | --- |
| Run | 任务现在处于什么状态，最终结果是什么 | `queued → running → completed`，或取消、失败、待审批 |
| Step | 本次执行做过什么，结构化输入输出是什么 | 工具结果、模型回答与顺序号 |
| Event | 哪些状态变化需要页面观察和续读 | `tool_started`、`step_recorded`、`run_completed` |

Redis 的 `BLPOP` 会移除队列元素，Worker 若在取出后退出，队列本身无法证明任务已经完成。当前 Worker 用 PostgreSQL 中的状态、租约心跳和恢复扫描补投可恢复 Run；Loop 从已保存的 Step 还原 Observation，跳过已经完成的只读 Tool。重复队列消息由领取条件挡住，旧 Worker 失去租约后不能继续写入状态。[PostgresRunStore](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/infrastructure/postgres_runs.py)、[RedisRunQueue](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/infrastructure/redis_queue.py)和[Worker 恢复代码](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/apps/worker/forgeagent_worker/main.py)共同实现这条链路。

这里的恢复保证有范围：已保存的**只读**步骤可以安全地用于继续演示 Run；它不保证未来的 MES 写操作只执行一次。外部写 Tool 必须由目标业务系统识别幂等键，并在服务端检查权限。把 Step 记录当作外部事务的提交凭证，会在崩溃窗口制造重复副作用。

## 设计取舍与失败模式

| 决策 | 解决的问题 | 代价或边界 |
| --- | --- | --- |
| Model 只返回 `ToolCall` / `FinalAnswer` | 模型提议与真实执行分离 | 目前是固定规则模型，尚无真实 LLM 适配与质量数据 |
| Registry 用显式注册、Schema 和超时 | 未知工具、错误参数和 Tool 执行的超时等待可以被拦截 | 本文基线的 Model 决策尚无通用超时；当时也没有身份、租户和工具级授权 |
| Loop 保存 Step 与 Event | 回答、工具结果、页面事件可以追溯 | 数据库仍需负担事件读取；SSE 当前采用轮询 |
| PostgreSQL 持久状态，Redis 传 ID | Worker 可按数据库状态领取和恢复 | 扫描与租约要处理丢消息和旧 Worker 竞态 |
| 已保存 Step 还原 Observation | 重启后不重复调用已完成的只读 Tool | 外部写入仍需业务系统的幂等保证 |

Loop 捕获执行异常时，只把异常**类型**写入失败 Step 与 Run，避免把可能含敏感内容的原始错误直接保存；这也意味着详细故障定位仍依赖受控日志和后续观测能力。取消是协作式检查，不会强行终止正在运行的外部动作。在本文基线中，多租户授权、OpenTelemetry、Langfuse、MCP 工具执行沙箱和真实模型评估均未交付。后续 M5.2 已增加本地账号与租户范围控制，M5.3 已增加 OpenTelemetry 运行链路；企业身份源、制造数据细粒度授权、Langfuse 和真实模型评估仍待建设。

## 怎样判断这套边界是否真的工作

对应的[单元测试](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/tests/unit/test_agent_loop.py)分别验证：注册工具后的 Tool → Model 两步、未知或无效工具参数、超时、模型等待期间取消，以及从保存步骤恢复时不重复执行只读 Tool。[PostgreSQL 集成测试](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/tests/integration/test_run_store.py)验证取消与迟到写入的顺序。另一组[制造 Tool 测试](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/tests/unit/test_manufacturing_demo.py)核对固定命令确实选对工具，并由业务服务给出 KPI 数值。

本文写作时，从仓库根目录执行了下列定向检查（2026-12-01，本地 Python 3.12 与已迁移的 PostgreSQL）：

```bash
(cd backend && ../.venv/bin/pytest -q tests/unit/test_agent_loop.py tests/unit/test_manufacturing_demo.py)
(cd backend && FORGEAGENT_INTEGRATION=1 ../.venv/bin/pytest -q tests/integration/test_run_store.py)
```

第一条实际结果为 **19 passed**；第二条在真实 PostgreSQL 上为 **3 passed**。它们是**工程行为证据**，不能证明真实 LLM 能理解任意生产问题，也不能证明正式权限、安全隔离或生产现场可用性。此前完整 M5.1 的测试数量见[开发报告](../../tasks/M5_AUDIT_FOUNDATION.md)，不是本文重新执行的全仓测试。要继续追踪架构，可读[正式架构文档](../../docs/ARCHITECTURE.md)、[架构决策记录](../../docs/ADR.md)和[本文证据笔记](../../docs/knowledge/agent_loop_harness_evidence.md)；想亲手观察 Run ID、Step 和事件，再选读[旧版动手实验](01-Run-Lifecycle.md)。
