# 第 01 课：追踪一次 Agent Run

[上一课：工程证据闭环](00-Engineering-Habits.md) · [课程地图](Course-Map.md) · [下一课：业务服务与 Tool](02-Business-Service-and-Tool.md)

预计 30 分钟。完成后，你应能沿着一次请求找到 API、Redis、Worker、Agent Loop、Tool Registry 和 PostgreSQL 各自的职责，并区分 **Run 状态、Step 与 Event**。

> **版本说明**：M1 最初实现见提交 [`0495ac1`](https://github.com/toupil111/ForgeAgent/commit/0495ac1)。下面的请求在当前 M4.1 版本运行：独立 `POST /runs` 仍可用，普通文字仍走 `echo` Tool；当前 Worker 已比 M1 增加故障恢复和审批能力。课程共用环境见[课程地图](Course-Map.md)。

## 先预测一条普通输入

假设提交 `Wiki Run 生命周期练习`。它不是 `生产日报 YYYY-MM-DD [产线ID]` 或 `生产分析 YYYY-MM-DD [产线ID]`，你预计会调用哪个 Tool？Run 完成后应有几条 Step？事件和 Step 是同一件事吗？先写下答案，再看下面的链路。

## 从提交到结果

```mermaid
sequenceDiagram
    participant C as 客户端
    participant A as FastAPI
    participant P as PostgreSQL
    participant R as Redis
    participant W as Worker
    participant H as Harness Core
    C->>A: POST /runs
    A->>P: 保存 queued Run 与首事件
    A->>R: 投递 Run ID
    A-->>C: 202 + Run ID
    W->>R: 获取 Run ID
    W->>P: 领取 Run
    W->>H: 运行 Agent Loop
    H->>H: 模型决策 → Registry 调用 Tool → 模型回答
    H->>P: 保存 Step、Event 与终态
    C->>A: GET /runs/{id}
    A->>P: 读取权威记录
```

对照固定提交查看：[M1 Run API](https://github.com/toupil111/ForgeAgent/blob/0495ac1/backend/apps/api/forgeagent_api/runs.py)负责协议；[Redis 队列](https://github.com/toupil111/ForgeAgent/blob/0495ac1/backend/packages/harness_core/infrastructure/redis_queue.py)只交接 ID；[Agent Loop](https://github.com/toupil111/ForgeAgent/blob/0495ac1/backend/packages/harness_core/runtime/agent_loop.py)决定执行次序；[Tool Registry](https://github.com/toupil111/ForgeAgent/blob/0495ac1/backend/packages/harness_core/tools/registry.py)校验注册名、参数和超时；[PostgreSQL 存储](https://github.com/toupil111/ForgeAgent/blob/0495ac1/backend/packages/harness_core/infrastructure/postgres_runs.py)保存 Run、Step、Event。

**Run** 是任务的当前状态和最终结果；**Step** 是一次工具执行或模型回答的结构化记录；**Event** 是供页面按 ID 观察状态变化的时间线。Redis 里只有待消费的 Run ID，不能靠队列内容恢复一份完整执行记录。M1 的[单元测试](https://github.com/toupil111/ForgeAgent/blob/0495ac1/backend/tests/unit/test_agent_loop.py)用内存 Store 核对 Tool→Model 的两步，以及无效 Tool、超时和取消；它不等于真实 PostgreSQL 验证。[存储集成测试](https://github.com/toupil111/ForgeAgent/blob/0495ac1/backend/tests/integration/test_run_store.py)承担数据库侧核对。

## 动手：沿一个 Run ID 找证据

在仓库根目录使用课程地图中的当前 M4.1 容器。若服务未启动，执行 `make compose-up`、`make migrate`、`make compose-app`，并用 `curl -fsS http://127.0.0.1:18080/api/ready` 检查依赖。

创建一条独立 Run，把响应中的完整 `id` 复制到下一条命令的引号内：

```bash
curl -fsS -H 'Content-Type: application/json' -d '{"prompt":"Wiki Run 生命周期练习"}' http://127.0.0.1:18080/api/runs
RUN_ID="把上一步返回的完整id填在这里"
curl -fsS "http://127.0.0.1:18080/api/runs/${RUN_ID}" | python3 -m json.tool
curl -fsSN --max-time 10 "http://127.0.0.1:18080/api/runs/${RUN_ID}/events"
```

**预期现象**：创建响应是 `202`，包含 `status=queued` 和 Run ID。Worker 很快执行，第一次查询若仍是 `queued` 或 `running`，稍后再查；终态应为 `completed`。`steps` 按顺序有工具、模型两项，工具 Step 的 `payload.name` 是 `echo`。事件流按 ID 输出 `run_queued`、`run_started`、`tool_started`、两条 `step_recorded`、`run_completed`，共六条；事件 ID 是数据库全局编号，不要求从 1 开始。`--max-time 10` 避免网络异常时一直挂起。

再用只读 SQL 比较事件与任务本身。这里的 `RUN_ID` 应是上一步返回的 UUID：

```bash
docker compose exec -T postgres psql -U forgeagent -d forgeagent -c "SELECT id, status, result FROM runs WHERE id = '${RUN_ID}'"
docker compose exec -T postgres psql -U forgeagent -d forgeagent -c "SELECT id, kind FROM run_events WHERE run_id = '${RUN_ID}' ORDER BY id"
```

在笔记中画出 `API → PostgreSQL/Redis → Worker → Harness → PostgreSQL → 页面`，把每条箭头标成“传 ID”“读状态”或“保存结果”。如果第一次请求已返回 202，但数据库里还没有 Step，说明任务已被接受，不能因此声称执行成功。

## 自检与参考答案

1. **为什么 `POST /runs` 返回 202 而不是最终回答？** API 保存并排队任务，Worker 异步执行；客户端之后按 Run ID 查询。
2. **为什么 Redis 不保存最终状态？** 它只传 ID。PostgreSQL 的 Run、Step、Event 才是当前实现的权威记录。
3. **Step 与 Event 有什么不同？** Step 保存工具或模型步骤的内容与顺序；Event 提供供订阅与续读的状态变化。两条 `step_recorded` 事件只是摘要，不替代完整 Step。
4. **普通文本能证明模型理解制造业务吗？** 不能。当前模型是固定规则演示，普通文本走 `echo`；没有外部 LLM 或任意自然语言生产查询。
5. **M1 的内存单测能证明数据库并发正确吗？** 不能。要结合真实 PostgreSQL 集成测试和运行记录；后来 M3 又增加租约与恢复机制。

本课命令已在当前容器链路核对：普通文字 Run `182a8a6d-72e2-4a54-a87d-db85ef314fbf` 完成，保存 `tool/model` 两步与上述六种事件顺序。这个 ID 仅是本地模拟数据示例，你练习时会得到新的 ID。

**下一课：**[业务计算与 Tool 边界](02-Business-Service-and-Tool.md)。
