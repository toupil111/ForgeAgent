# M1 Harness 最小闭环

状态：Done（本机链路与完整容器链路均已验证）

## 目标

从 API 创建一次演示 Run，经 Redis 队列交给 Worker，由 Harness Core 的模拟模型选择只读工具，保存 Run、Step 和事件；客户端可查询、取消并通过 SSE 观察进度。

## 范围与依赖

- `harness_core` 定义模型、工具、状态存储端口和 Agent Loop，不依赖 FastAPI 或制造业务。
- API 负责协议转换；Worker 负责消费队列；PostgreSQL 持久化运行数据；Redis 仅传递 Run ID。
- 模拟模型与工具不使用外部 API，也不读取生产数据。真实模型接入、业务 KPI、LangGraph 审批分别留给后续任务。

## 验收标准

- [x] 创建 Run 后返回 ID，可查询最终状态和步骤。
- [x] 未注册工具或无效参数被拒绝；工具超时和失败产生可观察的失败状态。
- [x] 可取消排队中或执行中的任务，取消后不覆盖为完成。
- [x] SSE 按事件 ID 顺序输出，并在终态结束。
- [x] Alembic 迁移可升级；单元、API 与本地集成检查通过。

## 风险与验证

异步取消存在并发竞态，使用数据库条件更新保证终态只能写一次。SSE 先用数据库轮询实现，后续按负载评估推送。验证使用 `make lint`、`make typecheck`、`make test`、迁移、本机 API/Worker 加 Docker PostgreSQL/Redis 的端到端请求。完整容器构建与运行结果见 `tasks/M1_COMPOSE_VALIDATION.md`。
