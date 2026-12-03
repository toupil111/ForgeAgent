# Agent Loop 与 Harness 可控执行：源码证据笔记

证据基线：[`74c8b39`](https://github.com/toupil111/ForgeAgent/commit/74c8b39)。这是一份供技术文章写作的知识笔记，不是运行教程。最初的模拟执行循环由 [`0495ac1`](https://github.com/toupil111/ForgeAgent/commit/0495ac1) 引入；审批恢复和会话上下文分别在 `9f33ece`、`6c5a8cc` 扩展。

## 要解决的问题与现有行为

M0 只有 API、Worker 入口和健康检查，尚不能让一次请求按可控步骤执行。M1 增加了从模型决策到工具结果再到模型回答的循环，要求工具先注册、参数先校验、执行有超时和步数上限，Run 的状态及步骤可追踪。当前基线仍由确定性 `ManufacturingDemoModel` 选择工具，不能将其描述为已接入真实 LLM。需求与最初验收见 [M1 任务](https://github.com/toupil111/ForgeAgent/blob/74c8b39/tasks/M1_AGENT_LOOP.md)。

## 数据流与模块边界

```mermaid
sequenceDiagram
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Queue as Redis
    participant Worker
    participant Loop as AgentLoop
    participant Store as RunStore 适配器
    participant Model as Model 端口
    participant Registry
    API->>Store: 创建 queued Run 与首事件
    Store->>DB: 提交 Run 和事件
    API->>Queue: 投递 Run ID
    Worker->>Queue: 取出 Run ID
    Worker->>Store: 领取 Run，取得租约
    Worker->>Loop: 注入模型、工具和存储
    Loop->>Model: decide(prompt, observations, context?)
    Model-->>Loop: ToolCall 或 FinalAnswer
    Loop->>Registry: invoke(name, arguments)
    Registry-->>Loop: 工具结果
    Loop->>Store: 保存 Tool Step 与事件
    Loop->>Model: 交回 ToolObservation
    Loop->>Store: 保存模型 Step；普通 Run 写终态
    Store->>DB: 提交状态与步骤
```

`RunCommands` 先保存 Run 再投递 ID；Redis 列表不保存运行状态。Worker 领取并装配执行环境，`AgentLoop` 本身不处理 HTTP、队列消费或制造 KPI。Model 端口只提出下一步决定，Registry 控制工具调用，RunStore 端口隔离 PostgreSQL 实现。证据：[命令](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/application/runs.py)、[端口与决策类型](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/application/ports.py)、[Worker 装配](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/apps/worker/forgeagent_worker/main.py)、[ADR-003](https://github.com/toupil111/ForgeAgent/blob/74c8b39/docs/ADR.md)。

## 设计选择、证据与取舍

| 设计选择 | 源码证据 | 作用与取舍 |
| --- | --- | --- |
| `ToolCall`、`FinalAnswer`、`ToolObservation` 是明确的决策与观察类型 | [ports.py](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/application/ports.py#L10-L30)、[agent_loop.py](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/runtime/agent_loop.py#L80-L116) | 模型选择动作，循环执行并把结果交回模型；模型不能直接调用工具。当前 Loop 构造函数仍接收具体 `Registry`，不能声称工具注册层已完全通过抽象端口替换。 |
| 显式注册、Pydantic 参数模型、单次等待超时 | [registry.py](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/tools/registry.py#L23-L46)、[EchoArguments](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/adapters/demo.py#L15-L32) | 未注册名称与无效参数不能直接到达业务工具；额外字段是否被拒绝取决于每个参数模型的配置。`wait_for` 约束等待时间，不保证已发出的外部副作用被撤销。 |
| 步数上限、协作式取消和失败记录 | [agent_loop.py](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/runtime/agent_loop.py#L76-L130) | 默认最多 4 步；模型或工具等待后重查取消，失败时保存异常类型而非原始异常正文。Loop 不提供模型调用超时、通用重试、熔断或成本预算。 |
| Run、Step、Event 持久化，Redis 只交接 ID | [postgres_runs.py](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/infrastructure/postgres_runs.py)、[redis_queue.py](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/infrastructure/redis_queue.py)、[ADR-003](https://github.com/toupil111/ForgeAgent/blob/74c8b39/docs/ADR.md) | 数据库是权威记录，状态条件更新及同 Run 行锁约束取消与迟到写入。Redis `BLPOP` 无消费确认；M3 后加租约和扫描补投，但跨数据库、队列、Checkpoint 仍不是单一原子事务。 |
| 从已保存 Step 恢复并把会话上下文显式传给 Model | [agent_loop.py](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/packages/harness_core/runtime/agent_loop.py#L41-L74)、[Worker](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/apps/worker/forgeagent_worker/main.py#L158-L167) | 已完成的只读 Tool Step 可还原为观察值，重领后不必重调；未来写入 Tool 仍需外部业务幂等键。会话候选由 Worker 与 Context Builder 选择，Loop 只转交，不能称为通用记忆。 |

Harness Core 不导入制造业务模块。Worker 在装配处把普通 Python 业务服务包装为只读 Tool；公式仍在 `domain_services`。这落实了 [ADR-002 的 Hybrid Runtime 分工](https://github.com/toupil111/ForgeAgent/blob/74c8b39/docs/ADR.md)：Agent Loop 和 Registry 控制单次执行，LangGraph 负责显式审批图的 Checkpoint、Interrupt 与 Resume。

## 测试与运行证据

| 证据 | 实际证明的范围 |
| --- | --- |
| [Agent Loop 单测](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/tests/unit/test_agent_loop.py) | 内存 Store 验证 Tool→Model 两步、未知工具/无效参数、工具超时、等待模型时取消、已存 Step 恢复不重复调只读 Tool，以及上下文来源元数据。它不证明真实数据库并发。 |
| [RunStore 集成测试](https://github.com/toupil111/ForgeAgent/blob/74c8b39/backend/tests/integration/test_run_store.py) | 真实 PostgreSQL 验证取消后迟到 Step/事件不能写入、先写 Step 再取消的顺序、取消事务持锁时写入等待。 |
| [M3 报告](https://github.com/toupil111/ForgeAgent/blob/74c8b39/tasks/M3_APPROVAL_WORKFLOW.md) | 历史记录：`make test` 后端 102 通过、14 个数据库测试按默认配置跳过；`make test-integration` 14 通过，覆盖恢复与租约竞态。 |
| [M5.1 报告](https://github.com/toupil111/ForgeAgent/blob/74c8b39/tasks/M5_AUDIT_FOUNDATION.md) | 历史记录：`make lint`、`make typecheck`、`npm run build` 通过；`make test` 后端 119 通过、27 个数据库测试按默认配置跳过，前端 32 通过；`make test-integration` 27 通过；`make eval` 固定规则样本 4/4 和 5/5 通过。这些是该提交的既有验收记录。 |
| 本篇写作时的定向复核 | 2026-12-01 在本地执行 `pytest -q tests/unit/test_agent_loop.py tests/unit/test_manufacturing_demo.py`，19 项通过；连接已迁移的真实 PostgreSQL 执行 `pytest -q tests/integration/test_run_store.py`，3 项通过。实际完整命令见[技术文章](../../academy/wiki/Knowledge-01-Agent-Loop-and-Harness.md)。 |

## 读完应能回答的问题与尚存缺口

1. 为什么 Model 返回 `ToolCall` 后仍须由 Registry 校验？模型给出的名称与参数是候选动作，不是授权或可信业务输入。
2. 为什么恢复运行要读 Step，而不能只看最终回答？Step 中保存了工具观察值，允许跳过已完成的只读调用；最终回答不足以重建中间决策。
3. 为什么数据库有 Run 状态，Redis 仍有用？数据库保存权威事实，Redis 将待执行 ID 交给独立 Worker；队列本身不提供状态或交付证明。

当前没有真实 LLM、通用意图规划、正式 Policy/RBAC、多租户、MCP 工具或 Sandbox。工具只有应用层注册和参数校验；这不构成用户级授权。真实模型的质量、延迟、Token 成本与 Prompt Injection 防护也尚无运行证据。
