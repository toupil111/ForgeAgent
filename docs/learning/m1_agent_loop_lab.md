# M1 学习练习：追踪一次模拟 Agent Run

目标：自己解释一次请求如何经过 API、队列、Worker、Harness Core 和数据库，区分模型决策、工具执行、状态和事件。

## 准备

按 `README.md` 启动 PostgreSQL、Redis、API 和 Worker，并执行 `make migrate`。打开 `http://127.0.0.1:8000/docs` 查看 Run API。

## 练习一：看完整链路

1. 发送 `POST /runs`，请求体为 `{"prompt":"A 产线"}`，记下返回的 Run ID。
2. 查询 `GET /runs/{id}`：观察 `queued → running → completed` 的最终结果，以及第 1 步工具、第 2 步模型的记录。
3. 查询 `GET /runs/{id}/events`：按 ID 记录 `run_queued`、`run_started`、`tool_started`、`step_recorded` 和 `run_completed`。
4. 带 `Last-Event-ID: 3` 再请求事件接口，观察只返回 ID 大于 3 的事件。

对照阅读：`backend/apps/api/forgeagent_api/runs.py`、`backend/apps/worker/forgeagent_worker/main.py`、`backend/packages/harness_core/runtime/agent_loop.py`、`backend/packages/harness_core/infrastructure/postgres_runs.py`。

## 练习二：验证取消

停掉 Worker，创建一条 Run 并立即调用 `POST /runs/{id}/cancel`。重启 Worker 后查询该 Run：状态应保持 `cancelled`，`steps` 为空。再看 `backend/tests/integration/test_run_store.py`：测试分别验证先取消、先记录步骤，以及取消事务持有行锁时迟到的步骤和事件如何等待并跳过。注意数据库顺序保障不会中断已经开始的工具计算。

## 自检问题

- 为什么创建 Run 时只把 ID 放入 Redis，而主要状态放 PostgreSQL？
- `Registry` 如何拒绝未注册工具与无效参数？工具超时在哪里处理？
- 为什么取消后仍可能有迟到的 Worker 计算，但数据库状态不能被覆盖？
- SSE 的事件 ID 与 Run Step 的 `sequence` 分别解决什么问题？
- 当前 `DemoModel` 与真正的 LLM 有什么区别？

当前系统还没有登录、租户隔离和失败恢复，也不处理生产数据。请勿把演示接口暴露到公网。完成练习后，把你观察到的答案和一个疑问记录在学习笔记中。
