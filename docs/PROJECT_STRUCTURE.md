# ForgeAgent 实现文件架构规划

> 版本：v0.1
>
> 本文只定义代码仓库的边界、目录和依赖方向，不代表所有目录在第一天都要实现。
> 第一阶段采用“模块化单体 + 异步 Worker”的形态，等边界稳定后再按需拆成独立服务。

## 1. 结构决策

ForgeAgent 是一个平台型项目，生产制造是第一个业务域。因此代码分为三类：

1. **平台内核**：Harness Core、Runtime、Tool Registry、Policy、Checkpoint、观测和评估。
2. **业务能力**：生产、质量、设备、知识库、报表和审批等普通 Python 服务模块。
3. **产品应用**：FastAPI API、异步 Worker、Vue 3 管理与业务工作台。

初期不做微服务拆分。所有后端模块运行在一个 Python workspace 中，通过端口和依赖规则隔离；部署时由 `api`、`worker` 两个进程承载。这样可以先验证领域边界和业务闭环，后续再把边界稳定的模块提取为服务。

## 2. 目标目录树

```text
ForgeAgent/
├── README.md                         # 项目入口、快速启动和开发约定
├── LICENSE
├── .env.example                      # 不放真实密钥
├── .gitignore
├── .agents/skills/                   # 本项目教学与写作 Skill
├── Makefile                          # lint / test / migrate / dev / compose 命令
├── docker-compose.yml                # postgres、redis、api、worker、web、观测依赖
│
├── docs/                             # 项目正式交付文档
│   ├── PRD.md
│   ├── ARCHITECTURE.md
│   ├── DATABASE.md
│   ├── DEVELOPMENT_PLAN.md
│   ├── ADR.md
│   ├── PROJECT_STRUCTURE.md          # 本文
│   ├── api/                          # OpenAPI 补充说明、事件协议、错误码
│   ├── diagrams/                     # Mermaid 源文件和架构图说明
│   └── learning/
│       └── production_agent_harness_mindmap_and_prompt.md
│
├── blog/                             # 与源码版本关联的草稿和已发布文章
│   ├── drafts/
│   └── published/                    # 首篇正式发布时创建
│
├── academy/                          # 首份教案产生时创建
│
├── backend/
│   ├── pyproject.toml                # Python workspace、依赖、ruff、pytest、mypy
│   ├── alembic.ini
│   ├── migrations/                   # Alembic 数据库迁移
│   │   └── versions/
│   │
│   ├── apps/                         # 可运行进程；只负责组装，不承载领域规则
│   │   ├── api/
│   │   │   └── forgeagent_api/
│   │   │       ├── main.py           # FastAPI app factory、健康检查、生命周期
│   │   │       ├── config.py         # 环境变量和运行配置
│   │   │       ├── dependencies.py   # DB、Redis、当前用户、租户等依赖
│   │   │       ├── middleware.py     # request-id、租户、审计、异常映射
│   │   │       └── routers/
│   │   │           ├── auth.py
│   │   │           ├── agents.py
│   │   │           ├── conversations.py
│   │   │           ├── runs.py
│   │   │           ├── approvals.py
│   │   │           ├── reports.py
│   │   │           ├── knowledge.py
│   │   │           └── admin.py
│   │   ├── worker/
│   │       └── forgeagent_worker/
│   │           ├── main.py           # Worker 入口
│   │           ├── consumer.py       # Redis 队列消费
│   │           ├── jobs/
│   │           │   ├── run_agent.py
│   │           │   ├── resume_workflow.py
│   │           │   ├── build_report.py
│   │           │   └── evaluate_run.py
│   │           └── scheduler.py      # 后续接入定时任务
│   │   └── manufacturing_source/     # M7.2 独立只读 MES/ERP 本地测试进程
│   │   └── knowledge_worker/          # M7.3 独立文档解析、租约与 MinerU 调用
│   │
│   ├── packages/
│   │   ├── shared_kernel/            # 跨模块的最小公共内核
│   │   │   ├── ids.py                # TenantId、RunId、CorrelationId
│   │   │   ├── clock.py
│   │   │   ├── errors.py
│   │   │   ├── result.py
│   │   │   └── events.py
│   │   │
│   │   ├── harness_core/             # 与制造业务无关的平台核心
│   │   │   ├── domain/
│   │   │   │   ├── entities.py       # Agent、Tool、Run、Step、Checkpoint
│   │   │   │   ├── value_objects.py
│   │   │   │   ├── states.py          # Run/Step/Approval 状态机
│   │   │   │   └── events.py
│   │   │   ├── application/
│   │   │   │   ├── commands.py       # StartRun、CancelRun、ResumeRun
│   │   │   │   ├── queries.py
│   │   │   │   └── ports.py           # Model、Tool、State、Event、Policy 端口
│   │   │   ├── runtime/
│   │   │   │   ├── agent_loop.py     # Model → Tool Call → Result 循环
│   │   │   │   ├── context.py        # 上下文组装、预算、裁剪
│   │   │   │   ├── planner.py
│   │   │   │   ├── router.py
│   │   │   │   ├── executor.py
│   │   │   │   └── cancellation.py
│   │   │   ├── tools/
│   │   │   │   ├── registry.py       # 注册、发现、版本、Schema
│   │   │   │   ├── contracts.py
│   │   │   │   ├── dispatcher.py
│   │   │   │   └── adapters/         # REST、MCP、内部 Python Tool
│   │   │   ├── policy/
│   │   │   │   ├── engine.py         # 服务端强制授权，不依赖 Prompt
│   │   │   │   ├── models.py
│   │   │   │   └── guards.py
│   │   │   ├── workflows/
│   │   │   │   ├── graph_factory.py  # LangGraph 图装配
│   │   │   │   ├── state.py
│   │   │   │   ├── interrupts.py     # 审批、中断、恢复
│   │   │   │   └── registry.py
│   │   │   ├── reliability/
│   │   │   │   ├── retry.py
│   │   │   │   ├── timeout.py
│   │   │   │   ├── idempotency.py
│   │   │   │   ├── circuit_breaker.py
│   │   │   │   └── recovery.py
│   │   │   ├── observability/
│   │   │   │   ├── tracing.py        # OpenTelemetry / Langfuse 适配
│   │   │   │   ├── metrics.py
│   │   │   │   ├── audit.py
│   │   │   │   └── cost.py
│   │   │   └── infrastructure/
│   │   │       ├── llm/              # Provider、模型路由、Token 统计
│   │   │       ├── persistence/      # SQLAlchemy repository
│   │   │       ├── redis/
│   │   │       └── langfuse/
│   │   │
│   │   ├── domain_services/          # 业务服务；不依赖 LLM，也不反向依赖 Agent Loop
│   │   │   ├── manufacturing/        # M7.1 工厂、产线、日期授权领域合同
│   │   │   ├── production/
│   │   │   │   ├── domain.py
│   │   │   │   ├── service.py         # 产量、工单、产线查询
│   │   │   │   ├── repository.py
│   │   │   │   └── tools.py           # 暴露给 Harness 的只读 Tool
│   │   │   ├── quality/
│   │   │   ├── equipment/
│   │   │   ├── reporting/             # KPI 和 Excel 生成
│   │   │   ├── knowledge/              # 文档、切分、检索、引用
│   │   │   └── approval/               # 审批规则和状态持久化
│   │   │
│   │   ├── platform_services/         # 账户、租户、会话、工作台、审计、文件、配置
│   │   │   ├── identity/
│   │   │   ├── tenancy/
│   │   │   ├── conversations/
│   │   │   ├── workspace/             # M4 运营列表只读查询
│   │   │   ├── audit/                 # M5.1 Run 审计事件
│   │   │   ├── manufacturing_access/  # M7.1 PostgreSQL 制造范围存储
│   │   │   ├── knowledge/             # M7.3 文档版本、解析租约与片段持久化
│   │   │   ├── files/                 # M7.3 受控对象键与本地原件存储
│   │   │   └── configuration/
│   │   │
│   │   └── adapters/                  # 外部系统适配器，不污染领域层
│   │       ├── manufacturing_http/    # M7.2 严格映射、授权复核与错误分类
│   │       ├── mineru_http/            # M7.3 固定端点、任务轮询与安全 ZIP 读取
│   │       ├── llm/
│   │       └── storage/
│   │
│   └── tests/
│       ├── unit/                      # 领域规则、策略、Runtime 小部件
│       ├── contract/                  # Tool Schema、API、事件协议
│       ├── integration/               # PostgreSQL、Redis、LangGraph
│       ├── e2e/                       # 从请求到审批交付的闭环
│       └── fixtures/
│
├── frontend/
│   ├── package.json
│   ├── package-lock.json
│   ├── vite.config.ts
│   ├── src/
│   │   ├── app/                       # 路由、Pinia、全局错误和权限
│   │   ├── api/                       # OpenAPI 生成客户端、SSE/WS 客户端
│   │   ├── layouts/
│   │   ├── views/
│   │   │   ├── workspace/             # Agent 对话和执行过程
│   │   │   ├── runs/                  # 任务中心、状态、重试、恢复
│   │   │   ├── reports/
│   │   │   ├── approvals/
│   │   │   ├── knowledge/
│   │   │   └── admin/                 # Agent、Tool、Workflow、权限配置
│   │   ├── components/
│   │   │   ├── agent/
│   │   │   ├── run-timeline/
│   │   │   ├── metrics/
│   │   │   └── approval/
│   │   ├── stores/
│   │   ├── composables/
│   │   ├── types/
│   │   └── styles/
│   └── tests/
│       ├── unit/
│       └── e2e/
│
├── infra/
│   ├── deploy/                        # M9 TLS 与生产 Compose 边界参考
│   ├── docker/
│   │   ├── api.Dockerfile
│   │   ├── worker.Dockerfile
│   │   └── web.Dockerfile
│   ├── postgres/
│   ├── redis/
│   ├── observability/
│   │   ├── otel-collector.yaml
│   │   └── grafana/
│   └── scripts/
│       ├── check_deployment.py        # 部署模板离线安全检查
│       ├── backup.sh                  # PostgreSQL 与对象备份包
│       ├── restore_drill.sh           # 一次性隔离数据库恢复
│       ├── recovery_drill.sh          # Redis/Worker/PostgreSQL 故障演练
│       ├── capacity_baseline.py       # 本机只读延迟回归基线
│       └── release_gate.sh            # 汇总真实演练证据的门禁
│
└── evals/
    ├── datasets/                      # 生产日报黄金样本
    ├── scenarios/                     # 正常、缺数、审批拒绝、工具失败
    ├── graders/                       # 任务完成、引用、工具调用正确性
    └── reports/
```

## 3. 依赖方向与边界

```text
Vue Web
  ↓ REST / SSE
FastAPI API ─────── Worker
  ↓                    ↓
Application Services → Harness Core
  ↓                    ↓
Domain Services ←──── Tools / Workflow
  ↓
Ports (Repository / Queue / LLM / Storage)
  ↓
Infrastructure Adapters
  ↓
PostgreSQL / Redis / Langfuse / 外部 MES
```

必须遵守以下规则：

- `harness_core` 不导入 `production`、FastAPI、Vue 或 SQLAlchemy Model。
- `domain_services` 不调用 LLM；需要的计算、校验和 KPI 必须是确定性 Python 代码。
- `Tool` 是业务能力的适配层，不是业务逻辑的存放位置。
- LangGraph 只负责显式工作流的状态、Checkpoint、Interrupt 和 Resume；Agent Loop、Tool Registry、Context、Policy、Event 由 Harness Core 掌握。
- API 只做认证、参数转换、调用 application service 和返回协议，不在路由中编排业务流程。
- Worker 负责耗时任务和恢复，不在 HTTP 请求中执行长时间 Agent Run。
- 外部系统只能通过 `adapters` 进入；领域层依赖抽象端口。

## 4. 关键文件的首批实现顺序

### M0：工程骨架

先创建 `backend/pyproject.toml`、API/Worker 入口、`frontend` Vite 项目、Docker Compose、健康检查和数据库迁移基线。此阶段不实现真实 Agent。

### M1：Harness 最小闭环

实现 `harness_core/domain`、`runtime/agent_loop.py`、`tools/registry.py`、LLM port、一个模拟 Tool、Run/Step 持久化和 SSE 事件。验收标准是能够运行一个可追踪、可取消的 Tool Calling 任务。

### M2：生产日报业务闭环

实现 `production`、`quality`、`equipment`、`reporting` 四个业务模块和对应 Tools；先使用 seed demo data，不连接真实 MES/PLC。验收标准是查询数据、计算 KPI、生成文件。

基础 Agent 交互页提前放在 M2，先消费 M1 的 Run API：`frontend/src/api/runs.ts` 保存 HTTP 契约，`frontend/src/composables/useRunWorkspace.ts` 管理单次 Run 和 SSE 生命周期，`frontend/src/App.vue` 展示输入、状态、事件与结果。现阶段单页不引入路由或 Pinia；业务 KPI Tool 接入后仍沿用相同的 Run 协议。前端只呈现服务端状态，不负责计算 KPI。

### M3：LangGraph 与人工审批

实现 `workflows`、`approval`、Checkpoint、Interrupt、Resume、幂等和失败恢复。验收标准是报告生成后暂停，主管批准后继续交付，拒绝后可审计结束。

### M4：Vue 工作台与管理后台

在 M2 基础页上实现持久会话、完整 Run Timeline、工具调用详情、审批、报告下载和 Agent/Tool 能力目录。M4.1 的会话协议位于 `backend/apps/api/forgeagent_api/sessions.py`，事务和分页位于 `backend/packages/platform_services/conversations/`，前端会话选择与轮次状态位于 `frontend/src/composables/useSessionWorkspace.ts`。M4.2 的 Context Builder 位于 `harness_core/runtime/context.py`，数据查询适配位于 `platform_services/conversations/context.py`；Worker 显式把有界历史传给 Model 端口。它只支持固定规则的一个跨轮追问示例，不能概括为通用模型记忆。M4.3 的全局审批、报告与只读目录分别由 `forgeagent_api/operations.py`、`platform_services/workspace/` 和前端 `views/OperationsView.vue` 承载。前端只呈现服务端状态，不复制状态机规则；本地身份与租户范围进入 M5，可写平台配置进入 M6。

### M5：生产化治理

M5 已分切片建设基础审计、本地身份与租户范围、OpenTelemetry 链路、DeepSeek 适配器、Run 模型绑定和固定制造命令的工具证据门槛。M5.1 将审批与报告生成的业务审计存放在 `platform_services/audit/`，因为它以 Run 和产品操作为中心；Harness Core 原有 Step/Event 仍负责执行过程记录。M5.2 之后审计查询也使用同一服务端租户授权边界。可写平台配置和适配器框架规划在 M6，制造数据接入与知识库规划在 M7，Langfuse、成本和正式审计规划在 M8，限流、部署及恢复演练规划在 M9。具体顺序见 [开发计划](DEVELOPMENT_PLAN.md)。

M5.5 的 `harness_core/application/model_binding.py` 定义与业务域无关的 Run 模型身份；`forgeagent_api/model_selection.py` 只把部署可用性转为 HTTP 选项和创建约束。PostgreSQL Run 存储负责绑定不可变、领取能力过滤和旧数据回退；Worker 只按已保存的身份装配模型。DeepSeek 凭据留在 Worker 专用配置，前端不保存或发送密钥。

### M7：制造来源与知识导入

M7.1 在 `domain_services/manufacturing/` 与 `platform_services/manufacturing_access/` 建立制造范围，M7.2 由 `adapters/manufacturing_http/` 提供部署固定的只读测试来源。M7.3 的文本切片合同位于 `domain_services/knowledge/`，版本和租约位于 `platform_services/knowledge/`，原件边界位于 `platform_services/files/`，MinerU 协议位于 `adapters/mineru_http/`；独立 `apps/knowledge_worker/` 组装这些能力，不把解析依赖放进 Harness Core 或 Agent Run Worker。M7.4 的词法评分仍位于知识领域服务，PostgreSQL Store 只负责租户与版本范围，Agent Worker 只组装 `knowledge_search` Tool 和引用 Evidence Policy；Vue 知识页只操作租户 API，不接触对象键、主机路径、SQL 或 MinerU 凭据。

M8.1 的 OIDC 协议和账号生命周期位于 `platform_services/identity/`，FastAPI 只提供登录回调和管理员租户 API。企业身份适配不能进入 Harness Core，也不能从模型参数读取 issuer、client、租户或组映射；Vue 只根据 `/auth/capabilities` 展示部署允许的入口。

## 5. 第一版明确不放入核心路径的内容

- 不直接控制 PLC、设备参数或其他高风险执行动作。
- 不实现通用多 Agent 编排器；先实现一个生产日报 Workflow。
- 不在首版引入复杂微服务、Kubernetes 和独立向量数据库。
- 不把 Prompt、前端按钮或模型输出当作权限控制。
- 不把 Excel、KPI、数据完整性校验交给 LLM。
- MinerU 已作为 M7.3 可替换适配器接入，但默认关闭；真实模型质量不阻塞文本导入，也不能未经样本验收就声明通过。

## 6. 文件迁移建议

现有根目录的 `production_agent_harness_mindmap_and_prompt.md` 是学习资料，不应与正式架构文档混在根目录。项目初始化时将其移动到：

```text
docs/learning/production_agent_harness_mindmap_and_prompt.md
```

根目录只保留 `README.md`、工程配置和少量入口文件；正式决策进入 `docs/ADR.md`，每次架构变化追加一条 ADR，而不是直接覆盖历史结论。

## 7. 现在可以开始创建的最小文件集

```text
README.md
.env.example
docker-compose.yml
Makefile
backend/pyproject.toml
backend/apps/api/forgeagent_api/main.py
backend/apps/worker/forgeagent_worker/main.py
backend/packages/shared_kernel/ids.py
backend/packages/harness_core/domain/states.py
backend/packages/harness_core/application/ports.py
frontend/package.json
docs/PRD.md
docs/ARCHITECTURE.md
docs/DATABASE.md
docs/DEVELOPMENT_PLAN.md
docs/ADR.md
```

这些文件足以启动第一轮工程化实现；其余目录随着对应里程碑进入时再创建，避免提前生成大量空壳代码。

M8 已在 `platform_services/governance/` 建立预算、用量、持久报告与治理审计存储；API 的 `governance.py` 暴露租户治理入口，前端 `GovernanceView.vue` 只向管理员展示权威账本和链状态。报告字节使用 `platform_services/files` 的受控本地对象存储。
