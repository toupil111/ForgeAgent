# M5.3 OpenTelemetry 运行链路基础

状态：Completed（代码、容器链路、隐私边界和质量检查已验证）

## 背景与目标

M5.2 为 API 请求建立了可信用户与租户主体，但一次 Run 从 FastAPI 写入 PostgreSQL、投递 Redis、由 Worker 执行 Agent Loop、经过审批再恢复时，还没有贯通的运行观测。现有 `run_events` 负责产品状态和 SSE，`audit_events` 负责审批及文件生成证据；它们都不能代替跨进程的性能与故障追踪。

本切片让开发者能用一个 Run ID 找到相关 API 请求、入队、Worker 尝试、模型决策、工具调用与审批恢复的跨度和结构化日志。使用 OpenTelemetry 标准数据；保留 Redis 只传 Run ID 的架构。Langfuse 集成、真实模型 Token/成本统计、告警和看板作为后续切片，不能把规则演示模型的调用次数冒充真实 LLM 用量。

## 验收标准

1. API 和 Worker 分别配置可选的 OpenTelemetry SDK 与 OTLP 导出。未配置导出端点时应用照常运行；导出器或 Collector 不可用时不能改变 Run 的业务结果。服务名明确区分 `forgeagent-api` 和 `forgeagent-worker`。
2. API 为创建会话 Run、独立 Run 和审批决定记录请求跨度。新 Run 保存服务端生成的起始 Trace 上下文；Worker 的每次领取、恢复尝试使用**新的跨度/尝试**并关联起始上下文，避免把长时间审批等待误算成一个持续执行的跨度。旧 Run 没有起始上下文时仍可执行，并以 Run ID 关联日志。Redis 队列内容仍只有 Run ID。
3. 一次实际执行至少能观察到 `run.id`、`tenant.id`、`user.id`（已认证请求）、执行尝试、最终状态、模型决策和工具名及耗时。审批中断、批准/拒绝后的恢复和 Worker 扫描重投可按 Run ID 区分。跨度与日志不记录 Cookie、CSRF、密码、邮箱、Prompt 正文、工具参数/结果或 Excel 内容。
4. API 与 Worker 统一输出结构化日志，包含时间、级别、服务、事件名、Run ID 及可用的 Trace/Span ID。异常记录类型与可定位的 Run ID；不把原始请求体和可能含生产内容的异常字符串直接写入日志。现有 `/health`、`/ready` 语义不变。
5. 提供可选的本地 Collector 配置及启动命令。按一个新 Run、一次审批恢复和一次 Worker 重试核对导出记录：同一个 Run ID 能找到多个尝试及其关联关系；禁用 Collector 再运行，业务仍能完成。
6. 单元/集成测试验证跨 API→数据库→Worker 的关联字段、旧 Run 降级路径、导出失败时的业务行为、跨度和日志的敏感字段排除；执行 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`，记录实际结果。`make eval` 仍只代表固定规则演示回归。

## 文件与依赖计划

| 文件或模块 | 计划修改 |
| --- | --- |
| `backend/pyproject.toml` | 在核对当前官方版本与兼容性后新增 OpenTelemetry API/SDK/OTLP 运行时依赖，不顺带升级其他依赖。 |
| `backend/packages/shared_kernel/config.py`、`.env.example` | 增加可选导出端点、采样和服务标识配置；默认本地可启动。 |
| `backend/packages/harness_core/observability/` | 建立最小 Trace/日志封装；Harness Core 不依赖 FastAPI、制造业务或具体 Collector。更新 setuptools 包列表。 |
| `backend/apps/api/forgeagent_api/main.py`、`runs.py`、`sessions.py` | API 初始化/关闭 Provider；在创建和审批边界生成关联上下文与跨度。 |
| `backend/apps/worker/forgeagent_worker/main.py`、`backend/packages/harness_core/runtime/agent_loop.py`、`tools/registry.py` | Worker 尝试、模型决策和工具调用跨度；恢复与失败路径显式记录状态。 |
| `backend/migrations/versions/0007_run_trace_origin.py`、Run/Conversation 存储端口 | 给 Run 增加可空的服务端起始 Trace 上下文字段；旧行保持 NULL，创建事务写入。字段不作为权限或业务状态依据。 |
| `infra/observability/otel-collector.yaml`、`docker-compose.yml`、相关 Docker 环境 | 可选的本地 OTLP 接收和调试导出，不引入生产外发地址或密钥。 |
| `backend/tests/`、`docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/ADR.md`、`docs/TESTING_STRATEGY.md`、`README.md` | 覆盖调用链、隐私和故障验证；同步解释 Trace、Run Event 与审计的不同职责及实际启动方法。 |

## 实施顺序

1. 确认 M5.2 代码、迁移、测试及提交基线，核对 OpenTelemetry 版本和 FastAPI/asyncio/OTLP 的当前官方用法；先定 Trace 字段和命名约定。
2. 加可选 SDK、结构化日志与本地 Collector；用无业务依赖的小实验确认启动、关闭和导出失败行为。
3. 为新 Run 的创建事务保存起始上下文；给 Worker 每次尝试建立关联跨度，再覆盖 Agent Loop、工具与审批恢复。保持旧 Run 与无 Collector 的执行路径。
4. 完成针对性测试、真实 PostgreSQL/Compose 链路验收、敏感字段检查和文档报告；用记录到的 Trace/Run ID 证明关联，而非仅凭代码推断。

## 风险与边界

- API 请求、Worker 执行与人工审批可能相隔很久；不同尝试不应伪装成一个连续耗时的父子跨度。具体使用 Span Link 或等效的起始上下文关联，以 Run ID 作为稳定检索键。
- 不信任浏览器自报的 Trace、租户或用户标识；起始 Trace 上下文由服务端生成并写入 Run。Trace 字段不参与授权、状态流转或重试幂等。
- Trace/日志中的标识有访问控制要求。即使本地 Collector 只绑定回环地址，也不能导出 Prompt、密钥或工具原始内容；正式环境还需采样、留存与权限策略。
- Langfuse 更适合在真实模型端口和 Prompt/模型版本明确后接入。此切片不把 Langfuse、真实 Token、成本或质量评估标记为完成。

## 开发报告

### 任务与实际修改

- 新增 `harness_core.observability`，在 API 和 Worker 进程分别初始化 OpenTelemetry SDK；只配置端点时才启用 OTLP HTTP 导出。`JsonLogFormatter` 只输出事件名、允许的标识、状态、错误类型和当前 Trace/Span ID，忽略原始日志正文与异常文本。
- `0007_run_trace_origin` 为 Run 增加可空、带格式约束的 `origin_traceparent`。独立 Run 与会话 Run 在服务端创建跨度，并在创建事务中保存起点；审批决定和三条入队路径分别建立跨度。公开 Run 响应不返回该内部字段，Redis 消息仍仅包含 Run ID。
- Worker 每次成功领取 Run 都建立独立根跨度，以 Span Link 关联创建起点，标出初次执行、步骤重放或审批恢复。模型决策与工具调用使用子跨度；旧 Run 没有起点时仍按 Run ID 执行。Worker 扫描补投、尝试完成和失败写入结构化事件。
- 联调发现 Uvicorn Access Logger 会输出原始 URL，FastAPI `0.165.0` 默认遥测会导出 `url.query`。API 已将 Uvicorn 日志纳入白名单 JSON 格式，关闭框架默认遥测，改由项目 HTTP 跨度只记录方法、路由模板与状态码。独立 Run 与会话 Run 都另起服务端 Trace，并用 Link 关联 HTTP 请求，避免客户端自报的 `traceparent` 成为 Run 起点。
- 增加可选的本地 Collector、Compose `observability` profile 和 README 启动命令；同步 PRD、架构、数据库、ADR、测试策略与开发计划。版本核对见 [OpenTelemetry 研究笔记](../docs/research/m5_otel_run_tracing.md)。

### 验证记录

| 实际命令或检查 | 结果 |
| --- | --- |
| `make migrate` | 本地 PostgreSQL 已应用 `0007_run_trace_origin`；旧 Run 字段保持 NULL |
| `make lint` | Ruff、格式检查与前端 ESLint 通过 |
| `make typecheck` | 后端 Mypy 与前端 TypeScript 检查通过 |
| `make test` | 后端单元/契约测试 130 项通过，默认配置跳过 32 项数据库测试；前端 47 项通过 |
| `make test-integration` | 真实 PostgreSQL 上 32 项通过，包括新 Run 创建事务的 Trace 字段断言 |
| `make eval` | M3 4 条、M4.2 5 条固定规则样本通过；不代表真实 LLM 质量或 Token/成本评估 |
| 前端生产构建、`git diff --check` | 均通过 |
| 最小 OTLP SDK 实验 | 本地 Collector 已收到一条实验跨度 |
| Compose Run 与审批恢复 | Run `56100ae1-9d74-4d91-8195-410fc130ca84` 的数据库起始 Trace ID 为 `4cfbc9ac02f4abbadb077537fc60fee4`；Collector 中按 Run ID 找到 API 创建/入队、Worker `initial` 至 `waiting_approval`、批准后的 `approval_resume` 至 `completed`、Model/Tool 子跨度及指向起点的 Span Link |
| Collector 停止 | Run `14e2b04a-dde0-48df-b6a1-32e0dc0fe84f` 在 Collector 停止时仍执行至 `completed` |
| Redis 消息丢失 | Run `65c7824a-91c5-41d9-987c-e83cfa8b8834` 经 `run_requeued_by_scan` 补投并完成 |
| 客户端 Trace 注入 | 会话 Run `fe181c1a-ac61-4ccb-8f3b-fb5c152b5db3` 与独立 Run `fc237168-d09f-4b46-8225-96916b2988bb` 的数据库起点均未采用自报的 `111…` Trace ID |
| 最终 HTTP 遥测隐私 canary | 新版 API 容器中，带 `canary=m5-final-query-canary-8f2d` 的 `/health` 返回 200；API JSON 日志与 Collector 均无 canary，Collector 无 `url.query` 属性，观察到 19 个项目 HTTP 白名单跨度。会话 Run `ab27266e-a5de-4249-b3cd-7f015d4d0ed2` 起点为 `04b8a564eef4b51a21d3261211c693b5`，客户端自报 Trace 被拒绝，两个 Worker 尝试均以 Link 指向该起点并完成审批恢复。 |
| M5.3 课程原样启动命令 | `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://otel-collector:4318/v1/traces docker compose --profile app --profile observability up -d --build --wait` 执行成功，API、Worker、Web、PostgreSQL、Redis 和 Collector 均就绪；同源 `/api/ready` 返回 200。最终 HTTP 跨度的 Kind 为 `Server`，公开测试标记 `forgeagent-public-canary` 未进入 API 日志或 Collector，Collector 无 `url.query`。 |

单元测试已检查 TraceContext 序列化与损坏值降级、Worker 三次独立尝试与 Span Link、日志正文和异常文本的排除。上述 Compose 核心链路和最终新版容器的隐私 canary 均已实际观察。临时租户与 Run 数据在验收脚本结束时清理；Collector 调试日志仍保留这些演示 Run ID，直到容器日志轮转或删除。当前检查结果不代表真实模型质量评估。

### 教学示例核对

| 示例 | 状态与实际依据 |
| --- | --- |
| `make compose-up`、`make migrate` | 已核实：本地 PostgreSQL/Redis 已启动，`0007_run_trace_origin` 已应用。 |
| 课程中的 Compose `--wait` 与 `/api/ready` | 已核实：完整命令成功，六项容器服务就绪，同源 HTTP 返回 200。 |
| 按 Run ID 搜 Worker/Collector 日志，再按创建 Span Link 搜 HTTP Trace | 已核实：演示 Run 的两次尝试、共同起点与 `/sessions/{session_id}/runs` 路由模板在 Collector 中可见；课程已补明 HTTP Span 本身没有 Run ID。 |
| 已登录浏览器读取事件/审计路径及下载前后条数 | 已核实对应路由和 PostgreSQL 集成测试；这轮没有重复手动浏览器点击，教学步骤仍需学习者在自己的账号中执行。 |
| 公开 canary 与两条日志搜索 | 已核实：HTTP 200，两个日志搜索均无标记，Collector 无 `url.query`，HTTP Span Kind 为 `Server`。 |
| 课程的两条定向 Pytest 命令 | 已核实：单元测试 5 项、租户边界集成测试 3 项通过。 |

[M5.3 动手练习](../docs/learning/m5_observability_lab.md)的源码引用、16 个相对链接和预期现象经教学复核；示例已按固定实现提交 `f61b204` 核对，课程状态为 `reviewed`。

### 关键决策与后续风险

- 人工审批等待可能持续很久，因此 Worker 恢复与重试各建新的根跨度，使用 Link 与 Run ID 关联；Trace 字段不参与租户授权、业务状态或幂等判断。
- 目前只有固定规则模型，不能从这些跨度得出真实模型 Token、成本或质量；Langfuse、生产环境的采样、留存和观测权限另立任务。
- `origin_traceparent` 只在新 Run 创建时写入；旧 Run 保持可执行。Collector 停止时的单条 Run 已完成，仍需持续关注正式环境的导出失败率、队列容量和采样行为。
- 实现 Commit：`f61b204`；任务分支：`codex/m5-observability`。
