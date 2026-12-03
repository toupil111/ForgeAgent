# ForgeAgent 架构文档

状态：Draft

## 架构基线

采用 Vue 3 + TypeScript、Python + FastAPI、PostgreSQL、Redis 和 Docker Compose。Runtime 采用自研 Harness Core 加 LangGraph Workflow。

## 边界

- Harness Core 管理 Agent Loop、Context、Tool Registry、Policy、Event 和运行记录。
- LangGraph 管理显式 Workflow、Checkpoint、Interrupt 和 Resume。
- 生产、质量、设备、报表、知识库和审批由业务服务承载。
- API 负责协议和认证，Worker 负责耗时任务和恢复。

详细目录和依赖方向见 [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md)。

## M0 运行入口

本地使用 `make api` 和 `make web` 启动应用，Docker Compose 提供 PostgreSQL 与 Redis。前端通过 Vite `/api` 代理访问 FastAPI。`/health` 表示 API 进程可响应，`/ready` 实际查询数据库并 Ping Redis。Worker 只保留进程入口，队列消费在 M1 实现。

## M1 模拟 Agent 执行链路

```mermaid
sequenceDiagram
    participant Client
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Queue as Redis
    participant Worker
    participant Core as Harness Core
    Client->>API: POST /runs
    API->>DB: 保存 queued Run 和事件
    API->>Queue: 入队 Run ID
    API-->>Client: 202 + Run ID
    Worker->>Queue: 取 Run ID
    Worker->>DB: 条件更新为 running
    Worker->>Core: 执行 Agent Loop
    Core->>Core: DemoModel 选择 echo Tool
    Core->>DB: 保存 Tool Step 和事件
    Core->>DB: 保存最终答案与 completed
    Client->>API: GET /runs/{id}/events
    API->>DB: 按事件 ID 读取
    API-->>Client: SSE
```

`harness_core.application.ports` 定义 Model、Tool、RunStore 和队列接口；Runtime 只依赖这些端口与 Registry。FastAPI 负责输入输出和入队，Worker 消费任务，PostgreSQL 保存状态与事件。`DemoModel` 是确定性演示适配器，不调用外部模型；`EchoTool` 只回传文本。Run 终态通过条件更新写入；Step 和普通事件在事务中先锁定所属 Run 行，因而与取消、完成按事务顺序提交。取消后的迟到写入会跳过；已开始的模型或工具计算仍需协作式检查取消状态。SSE 目前每 0.5 秒轮询数据库，支持 `Last-Event-ID` 续读。

M1 阶段的 Redis 消费使用 `BLPOP`，取出任务后异常退出会遗留运行中的任务；M3 用 PostgreSQL 恢复扫描和 Worker 租约补齐这条链路。Run API 目前没有认证和租户隔离，仅用于本机演示，不可公开部署。M2 提前提供基础交互页及当前 Run 的 Excel 下载，M3 在此页加入最小审批操作；报告列表及管理配置组成的完整 Vue 工作台仍在 M4 实现。

## M2 业务服务首个切片

`domain_services.production` 保存班次记录定义、只读查询端口和内存模拟仓库；`domain_services.reporting` 汇总班次并计算日报 KPI。日报服务通过查询端口读取记录，KPI 公式由普通 Python 代码执行。两个业务包不导入 `harness_core`；Worker 装配层通过只读 Tool 把业务服务暴露给 Agent，避免把 KPI 公式写入 Prompt 或 Agent Loop。业务服务切片不新增生产数据库表。

## M2 基础交互页的数据流

Vue 页面通过现有同源 `/api` 代理提交 `POST /runs`。服务返回 Run ID 后，前端订阅 `GET /runs/{id}/events` 的命名 SSE 事件，显示排队、开始、工具执行和终态。`step_recorded` 事件只带步骤摘要；最终回答与完整步骤通过 `GET /runs/{id}` 读取。取消操作调用 `POST /runs/{id}/cancel`，页面以服务端返回的状态为准。终态到达后关闭事件连接并查询最终 Run，避免浏览器在 SSE 正常结束后自动重连。Nginx 对 `/api/` 关闭响应缓冲，以便及时转发事件。

页面只管理当前一次 Run 的展示状态；服务端 PostgreSQL 仍是任务状态的权威来源。没有会话列表和多轮上下文接口，因此刷新页面不代表恢复历史对话。此基础页不复制 Agent 状态机或 KPI 公式。

## M2 生产日报 Tool 的调用边界

Worker 将只读生产日报 Tool 注册到现有 `Registry`，并从固定模拟班次记录创建 `DailyReportService`。演示模型仅对 `生产日报 YYYY-MM-DD [产线ID]` 形式的请求选择该 Tool；其他输入仍调用 `echo`。`Registry` 在执行前校验 Tool 参数，Tool 再查询业务服务并把 `Decimal` 比率转换成可序列化的结果。模型第二轮根据工具结果生成可读摘要。生产数据的过滤、记录校验和 KPI 公式始终由 `domain_services` 执行，`harness_core` 不导入制造模块。

这条链路沿用现有 Run API、Redis 队列、PostgreSQL Step/Event 与前端 SSE 协议。命令匹配仅用于演示路由，不能代替服务端授权；当前数据固定且无租户隔离，尚不连接 MES，也没有真实语言模型。

## M2 质量、设备与异常分析切片

`domain_services.quality` 保存检验与缺陷原因记录、只读查询端口和质量汇总服务；`domain_services.equipment` 保存设备运行与停机记录、只读查询端口和可用率汇总服务。两者都使用固定模拟样本，不导入 Harness Core，也不连接真实设备。`domain_services.reporting.analysis` 组合现有生产日报 KPI、质量摘要和设备摘要，按 PRD 的固定阈值生成异常、数据缺口及口径不一致提示。它只读取并计算，不修改生产或设备状态。

```mermaid
flowchart LR
    UI[Vue 单轮交互页] --> API[FastAPI Run API]
    API --> Queue[Redis Run ID 队列]
    Queue --> Worker[Worker 演示模型]
    Worker --> Registry[Harness Registry]
    Registry --> Tool[只读生产分析 Tool]
    Tool --> Analysis[分析业务服务]
    Analysis --> Production[生产日报服务]
    Analysis --> Quality[质量汇总服务]
    Analysis --> Equipment[设备汇总服务]
    Worker --> Store[PostgreSQL Run / Step / Event]
    Store --> UI
```

`生产分析 YYYY-MM-DD [产线ID]` 由演示模型按固定格式选择 `manufacturing_daily_analysis` Tool；Registry 校验日期与产线，Tool 调用分析服务并把 `Decimal` 转为可序列化字符串，第二轮模型仅格式化已有结果。阈值、对账和数据缺口逻辑位于业务服务，不写进 Prompt 或 Harness Core。原 `生产日报` 和 `echo` 路由继续可用。页面沿用现有 Run API 和 SSE，不新增通信协议。

质量示例采用全检，因此可以对账生产实际量和一次合格量。真实工厂若抽检，需先定义可比较范围。设备可用率使用设备累计分钟，不能用生产记录的产线停机分钟直接对账。当前系统尚无租户授权、真实模型或 MES；审批在 M3 以本地演示形式加入。

## M2 Excel 报告的来源与交付

分析 Tool 的结构化结果已保存在 PostgreSQL `run_steps.payload.result`。下载 API 先查询 Run 和步骤，核对 Run 为 `completed`、步骤为已完成的 `manufacturing_daily_analysis`、结果有数据，再验证快照结构。`domain_services.reporting.excel_report` 把该快照转换为工作簿字节；FastAPI 只负责条件检查、响应状态、文件名和 Excel 附件响应。生成时不回查生产、质量或设备仓库，也不在工作簿重复计算指标。这样同一个 Run 的回答、工具步骤和下载报告可以逐项核对。

```mermaid
sequenceDiagram
    participant UI as Vue 页面
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Report as Excel 报表服务
    UI->>API: GET /runs/{id}/report.xlsx
    API->>DB: 读取 Run 与 Tool Step
    DB-->>API: 状态和保存的分析结果
    API->>API: 检查完成状态、工具名和数据
    API->>Report: 校验快照并生成 XLSX 字节
    Report-->>API: 工作簿字节
    API-->>UI: 附件下载
```

这一切片在请求内即时生成文件，不保存工作簿。M2 报告包含来源 Run ID、“模拟数据”和“未审批”标记；M3 新 Run 获得批准后，下载 API 根据服务端审批记录改写审批标记。动态文本按工作簿文本类型写入，避免被解释为公式。API 没有身份和租户控制，仅限本机演示；正式报告留存、下载审计、签发与授权仍需持久化 Report 实体和独立存储适配器。架构取舍见 [ADR-004](ADR.md#adr-004m2-从已完成-run-的分析快照即时生成-excel)。

## M3 LangGraph 审批与恢复边界

M3 让 Agent Loop 先把只读分析 Tool 结果和草稿回答写入 Run Step。只有分析结果 `found=true` 才进入显式审批图；无数据、普通日报和回声任务不进入图。图中纯节点依次为 `prepare → approval(interrupt) → approved/rejected`，图状态以 Run ID 作为 `thread_id` 写入 PostgreSQL Checkpoint。`approval` 节点在 `interrupt()` 前不写 Run、发事件或调用 Tool，因为收到决定时 LangGraph 会从该节点开头重跑。`Command(resume=decision)` 使用同一个 Run ID 恢复；审批图不计算 KPI，也不负责判断谁有审批权限。

```mermaid
sequenceDiagram
    participant UI as 本地单轮页面
    participant API as FastAPI
    participant DB as Run / Approval / Event
    participant Worker
    participant Graph as LangGraph Checkpoint
    UI->>API: POST /runs（生产分析）
    API->>DB: 创建 queued Run
    Worker->>DB: 领取 Run 与租约
    Worker->>DB: 保存分析 Tool Step 和草稿回答
    Worker->>Graph: start(thread_id=Run ID)
    Graph-->>Worker: 审批 interrupt（已持久化）
    Worker->>DB: running → waiting_approval，写 pending 审批与事件
    UI->>API: POST /runs/{id}/approval（approved）
    API->>DB: 原子记录决定，Run → queued
    API->>Worker: Redis 入队 Run ID
    Worker->>DB: 再次领取 Run 与租约
    Worker->>Graph: Command(resume=approved)
    Graph-->>Worker: approved 结果
    Worker->>DB: completed 与最终事件
```

PostgreSQL `runs` 与 `approvals` 是业务状态的权威来源；LangGraph Checkpoint 保存中断位置和决定后的图状态；Redis 仅传递 Run ID。三者不在一个事务中。先持久化图的中断，再使 Run 进入 `waiting_approval`，防止页面收到可审批状态但图还没有恢复点；若 Worker 恰好在两步之间退出，恢复扫描根据已有 Step 和 Checkpoint 补写等待状态。批准和拒绝决定都先写数据库，再将 Run 置为 `queued` 交给 Worker 恢复对应图分支；队列投递失败时扫描补发。Worker 恢复拒绝分支后写 `rejected` 终态；取消在 `waiting_approval` 时关闭待审批决定。

Worker 领取和重领使用数据库租约令牌；运行期间心跳更新租约，旧 Worker 在租约被新 Worker 接管后不能写入 Step、Event 或终态。图操作还用同一 Run ID 的 PostgreSQL advisory lock 串行化，取得锁后重验租约，防止旧 Worker 与接管者同时写同一 Checkpoint 线程。扫描较久未更新的 `queued/running` Run 以弥补 `BLPOP` 无确认的缺口；队列或数据库短暂报错时 Worker 主循环会记录异常并重试，容器另设自动重启。相同 Tool Step 的重复持久化不会重复发事件，冲突内容会报错；已保存的步骤用于恢复 Agent 观察值。当前 Tool 都只读，未来写工具必须在外部业务系统增加幂等键，不能仅依赖图 Checkpoint 或数据库步骤去保证一次执行。完整取舍见 [ADR-005](ADR.md#adr-005m3-审批图与业务状态分离并用租约恢复)。

## M4.1 会话、轮次与历史事件

`platform_services.conversations` 管会话列表、轮次分配和提交幂等。FastAPI 路由只校验协议并调用应用命令；应用命令先让 PostgreSQL 在同一事务中保存 Run 与首事件，再将 Run ID 投递 Redis。投递失败保留 `queued`，沿用 M3 恢复扫描。Harness Core 和制造业务服务仍不依赖会话包，Worker 继续按 Run ID 执行原流程。

```mermaid
sequenceDiagram
    participant UI as Vue 工作台
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Queue as Redis
    participant Worker
    UI->>API: POST /sessions/{id}/runs + client_turn_id
    API->>DB: 锁定 Session；检查幂等键和活动 Run
    DB->>DB: 分配 turn_index；提交 Run 与 run_queued 事件
    API->>Queue: 投递 Run ID
    API-->>UI: 202 + Run ID、轮次
    Worker->>Queue: 消费或恢复扫描补投
    Worker->>DB: 更新 Run、Step 和事件
    UI->>API: GET /sessions/{id}/runs
    UI->>API: GET /runs/{id}/events/history?after_id=0
    UI->>API: GET /runs/{id}/events（未终结时）
```

同一 Session 的创建事务通过 Session 行锁串行化，数据库唯一约束保证 `(session_id, turn_index)` 与 `(session_id, client_turn_id)` 不重复；部分唯一索引限制一个活动 Run。会话列表按最近提交时间和 ID 做游标分页，轮次列表按 `turn_index` 倒序分页。旧 M1–M3 Run 的会话字段为 NULL，仍可按 Run ID 查询，不会出现在会话列表。

前端读取旧 Run 时先按事件 ID 分页装载 PostgreSQL 历史，再对未终结 Run 建立 SSE。历史与 SSE 可能重叠，按事件 ID 去重；切换会话或轮次时废弃迟到请求并关闭旧流。M4.1 时会话历史尚未进入模型输入，演示模型只处理本轮固定命令；M4.2 的上下文传递见下一节。正式权限仍待后续阶段，接口运行范围仅限本机。

## M4.2 有界上下文与 Model 端口

M4.1 的历史不进入模型输入是当时的能力边界。M4.2 在 Worker 领取当前 Run 后，使用 `session_id` 和 `turn_index` 从 PostgreSQL 查询同会话较早且已完成的轮次；独立 Run 不查询历史。`platform_services.conversations.context` 只返回用户输入、最终回答和来源字段，不把 Tool Step、审批草稿或未完成轮次混进模型输入。Harness Core 的 `ContextBuilder` 再按轮次倒序选择最近最多 4 个完整轮次及最多 1600 字符，输出按轮次正序排列的 `ConversationContext`。历史中出现失败或拒绝轮次时，该轮被排除，较早的已完成轮次仍可进入候选；遇到超预算的近轮时停止选择更早轮次。

```mermaid
sequenceDiagram
    participant Worker
    participant DB as PostgreSQL Run 历史
    participant Builder as Harness Context Builder
    participant Model as Model 端口
    Worker->>DB: 按 session_id / turn_index 查询 completed 轮次
    DB-->>Worker: prompt、result、来源与总数
    Worker->>Builder: 候选轮次及 4 轮 / 1600 字符预算
    Builder-->>Worker: ConversationContext
    Worker->>Model: 本轮 prompt、Tool 观察、历史上下文
    Model-->>Worker: ToolCall 或 FinalAnswer
    Worker->>DB: Step 记录来源 ID、字数、省略轮数
```

`Model.decide` 接受单独的当前输入、Tool 观察值和可选的 `ConversationContext`；Agent Loop 仍管理模型与 Tool 循环，业务计算和参数校验仍由确定性代码负责。默认 `ManufacturingDemoModel` 只对精确的“那昨天呢？”且最近历史是明确日报/分析命令时复用类型与产线、将日期减一天。其他自由文本继续 `echo`，这是一条固定规则演示，不是自然语言理解。独立 Run、M3 固定命令评估与审批恢复保留原行为。Step 的上下文元数据只含来源和预算，不复制历史正文；Worker 重领同一会话 Run 时从不可变的已完成先前轮次重建上下文。

1600 字符限制不等于供应商模型 Token 上限。M4.2 交付时尚无外部 LLM Adapter、用户身份或租户隔离；Model 端口为后续适配保留接口。M5.2 已补本地身份和租户范围，M5.4 才开始显式启用外部适配器；数据传输、Token 预算和真实模型评估必须独立说明，不能把固定规则样本当作真实模型质量结果。取舍见 [ADR-007](ADR.md#adr-007m42-有界会话上下文与规则演示追问)。

## M5.1 Run 审计基础

`platform_services.audit` 负责按 Run 追加和读取最小审计证据。首次审批决定由现有 Run 存储适配器在审批事务内写 `approval_decided`，这样审计插入失败会回滚审批状态、Run 状态和 SSE 事件；幂等重试不会产生第二条记录。Excel 下载仍由 API 核对完成状态、审批和已保存的分析快照；工作簿成功生成后，API 先写 `report_generated`（字节数与 SHA-256），再返回附件。审计写入失败返回 503，不把未记录的文件交付给请求方。

```mermaid
sequenceDiagram
    participant UI as 本地工作台
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Report as Excel 服务
    UI->>API: POST /runs/{id}/approval
    API->>DB: 同事务写决定、Run、SSE 与 approval_decided
    UI->>API: GET /runs/{id}/report.xlsx
    API->>DB: 读取 Run、审批与分析快照
    API->>Report: 校验并生成 XLSX
    Report-->>API: 文件字节
    API->>DB: 追加 report_generated（大小、摘要）
    API-->>UI: Excel 附件
    UI->>API: GET /runs/{id}/audit
    API->>DB: 按事件 ID 倒序分页
```

审计事件没有可信用户身份、租户归属或外部不可变存储；`report_generated` 也不能证明网络传输完成。此阶段仅记录本地演示操作的服务端证据。正式授权、数据隔离、留存与删除策略要在后续 M5 任务中设计。取舍见 [ADR-008](ADR.md#adr-008m51-用独立-run-审计表记录决定与文件生成)。

## M5.2 身份和租户授权边界

`platform_services.identity` 管本地密码验证、随机会话令牌和数据库主体；`forgeagent_api.auth` 负责登录、登出、Cookie、CSRF 和路由角色检查。浏览器只持有 HttpOnly Cookie 与从 `/auth/me` 或登录响应获得的 CSRF Token；租户和角色只从服务端会话解析，客户端自报的身份字段与 Header 不参与授权。API 的所有数据入口把主体的 `tenant_id` 显式传给仓库查询，SQL 在分页、对象读取和写入时限定范围。Worker 从队列读取已授权创建的 Run ID，继续执行原有业务流程。

```mermaid
sequenceDiagram
    participant UI as Vue 工作台
    participant API as FastAPI
    participant Identity as 身份存储
    participant DB as 租户范围仓库
    UI->>API: POST /auth/login（邮箱、密码）
    API->>Identity: 验证账号，保存令牌摘要与有效期
    API-->>UI: HttpOnly Cookie、主体与 CSRF Token
    UI->>API: POST /sessions（Cookie、X-CSRF-Token）
    API->>Identity: 校验会话、租户、角色与 CSRF
    API->>DB: 在事务内写 tenant_id 与 created_by
    DB-->>UI: 本租户 Session
    UI->>API: GET /runs/{id}（Cookie）
    API->>DB: WHERE id=:id AND tenant_id=:tenant_id
    API-->>UI: 本租户 Run 或 404
```

会话和 Run 的 `tenant_id` 与 `created_by` 成对存在；跨租户关联由数据库复合外键阻止。历史无归属行保留 NULL，不会被新账号自动认领。审批决定与下载审计记录已校验的用户 ID，但审计仍随 Run 级联删除，尚不具备不可篡改或合规留存能力。SSE 在建立前按租户查 Run，流存续期间重验会话；登出后下一次检查关闭流。文件下载沿用同源 Cookie，服务端再次核对 Run、审批与分析快照。

角色是本地的粗粒度操作授权：`viewer` 只读，`operator` 可创建与取消，`approver` 可决定审批，`admin` 拥有全部操作。前端隐藏按钮只是交互提示，服务端查询和写入才是授权边界。此阶段尚未隔离固定制造模拟样本，也没有真实 MES/外部模型、企业 SSO、细粒度数据范围或生产部署所需的 TLS 与登录限流。取舍见 [ADR-009](ADR.md#adr-009m52-采用本地-cookie-会话与显式租户范围)。

## M5.3 API 到 Worker 的运行追踪

`run_events` 记录供页面续读的产品状态，`audit_events` 记录审批与报告生成的业务事实，OpenTelemetry 记录各进程的执行跨度和耗时。三者都以 Run ID 关联，但追踪数据不负责状态恢复，也不能替代审计或租户授权。API 只接受当前认证主体；创建 Run 时开启服务端新 Trace，并用 Link 关联 HTTP 请求跨度。即使 HTTP 请求继承了浏览器提供的 `traceparent`，数据库中保存的 Run 起点也使用服务端生成的 Trace ID；客户端 Header 不参与归属和授权。

```mermaid
sequenceDiagram
    participant UI as Vue 工作台
    participant API as FastAPI Trace
    participant DB as PostgreSQL Run
    participant Queue as Redis
    participant Worker as Worker Trace
    UI->>API: POST /sessions/{id}/runs
    API->>DB: 同事务保存 Run 与起始 traceparent
    API->>Queue: 投递 Run ID
    Queue-->>Worker: Run ID
    Worker->>DB: 领取并读取起始 Trace 上下文
    Worker->>Worker: 新执行跨度 + Span Link(起始上下文)
    Worker->>Worker: Model 与 Tool 子跨度
    Worker->>DB: 写 Step、Event、终态或待审批
    UI->>API: 审批请求（独立 API 跨度）
    API->>Queue: 批准后重新投递 Run ID
    Queue-->>Worker: 相同 Run ID
    Worker->>Worker: 新恢复跨度 + 同一个 Span Link
```

每次领取、重试或审批恢复是独立尝试，避免把人工等待算入一次执行时长。新 Run 在数据库保存起始上下文；旧 Run 字段为空时仍由 Run ID 关联日志。API 与 Worker 分别使用 `forgeagent-api` 和 `forgeagent-worker` 服务名，只有配置 OTLP 端点时才向本地 Collector 导出；导出失败不改变业务状态。FastAPI 默认遥测会采集普通 URL 查询参数，因此显式关闭，改用项目的 HTTP 白名单跨度，只记录方法、路由模板和状态码。业务跨度仅使用 Run、租户和用户 ID、状态、工具名、耗时与异常类型，不采集 Prompt、Cookie、CSRF、邮箱、工具参数/结果和报告内容。M5.5 将 Prompt 版本保存于 Run；真实模型 Token、成本与 Langfuse 留待后续切片。决策见 [ADR-010](ADR.md#adr-010m53-用-span-link-关联异步-run-尝试)。

## M5.4 可替换 Model 与受控外部调用

M5.4 在现有 `Model.decide` 端口外侧加入 DeepSeek Responses 适配器。该切片最初由 Worker 的 `MODEL_PROVIDER` 直接选择模型；M5.5 将执行依据改为 Run 保存的模型绑定，部署配置只决定可用能力。默认 `demo` 不发出模型 HTTP 请求。`deepseek` 模式只接受已允许的模型名，密钥只从 Worker 环境读取。当前 Model 端口只接收文本、受限同会话历史与已完成的 Tool Observation；Vue 和 API 不持有供应商密钥，也没有图片输入协议。

```mermaid
flowchart LR
    Queue[Redis Run ID] --> Worker[Worker 装配 Model]
    Worker --> Demo[规则演示 Model]
    Worker --> Adapter[DeepSeek Responses Adapter]
    Adapter --> Provider[DeepSeek API]
    Adapter --> Decision[单个 ToolCall 或 FinalAnswer]
    Demo --> Decision
    Decision --> Loop[Harness Agent Loop]
    Loop --> Registry[Tool Registry 校验]
    Registry --> Service[只读制造服务]
    Loop --> Store[(PostgreSQL Run / Step / Event)]
```

DeepSeek Responses 请求每轮重建当前输入和已选历史；不能依赖 `previous_response_id` 保存会话。供应商即使收到限制并行的参数也可能返回多个函数调用，因此适配器在本地要求恰好一个决策，并由 Registry 再次检查工具名和参数。模型可以建议调用工具，不能绕过服务端角色、租户、审批、日期 Schema 或确定性 KPI 公式。供应商返回的 Token 用量可写入仅含数值的 Trace；Prompt、历史正文、工具参数/结果及凭据不进入观测属性。模型成本、Langfuse、输入 Token 精确预算、真实数据出境治理和在线质量门槛另立任务。设计取舍见 [ADR-011](ADR.md#adr-011m54-通过显式-worker-配置接入外部-model)，接口依据见[研究笔记](research/m5_model_adapter.md)。

## M5.5 Run 级模型绑定与恢复

`harness_core.application.model_binding` 定义可保存的提供方、模型名和 Prompt 版本。工作台通过认证后的 `GET /runs/model-options` 读取 `demo` 与当前部署允许的一个外部模型；默认选 `demo`，外部选项说明会发送本轮输入、所选历史和 Tool 结果。API 使用不含密钥的共享配置校验新选择，不接受请求提供端点或凭据。Worker 使用专用配置读取密钥。Compose 把相同的非密钥可用性配置交给 API 和 Worker，仅把 `DEEPSEEK_API_KEY` 交给 Worker。

```mermaid
sequenceDiagram
    participant UI as Vue 工作台
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Queue as Redis
    participant Worker
    UI->>API: 查询模型选项并显式选择
    UI->>API: 创建 Run（输入、model）
    API->>DB: 同事务写 Run 绑定与 run_queued
    API->>Queue: 投递 Run ID
    Queue-->>Worker: Run ID
    Worker->>DB: 按可执行绑定领取并读取 Run
    Worker->>Worker: 用保存的绑定装配 Model
    Worker->>DB: 保存 Step、状态与事件
```

会话创建事务先以 `client_turn_id` 查原 Run 并比较原输入和有效绑定；同键同模型直接返回原 Run，同键换模型返回冲突。只有需要插入新 Run 时，才按当前部署配置检查外部模型资格。因此配置变更后，同键重试仍可读取原 Run；新的外部选择若已不可用则拒绝。独立 Run 和会话 Run 都将三元组与首事件一同提交。数据库 CHECK 限定合法组合，UPDATE 触发器拒绝更改；旧 Run 的三个 NULL 字段在读取时解释为 `demo/manufacturing-demo/demo-rules-v1`，数据库原值不回填。

Worker 在 PostgreSQL 领取租约前按自身能力过滤绑定；规则 Worker 可运行旧 Run 和 `demo`，外部 Worker 还可运行与自身 `MODEL_NAME` 完全一致的 DeepSeek Run。步骤重放、租约接管与审批恢复只使用保存的身份，不能因部署配置改变而换模型。Redis 仍仅传 Run ID；若不匹配的 Worker 消费了消息，它不会领取该 Run，匹配 Worker 的恢复扫描会补投。没有匹配 Worker 时 Run 保持待处理状态；选项接口也不能证明 Worker、供应商和密钥实际就绪。M5.4 的在线真实模型契约与质量验收仍独立进行。决策见 [ADR-012](ADR.md#adr-012m55-run-模型身份固定与-worker-能力过滤)。

## M5.6 制造回答的工具证据门槛

`Model.decide` 的最终文本不能充当制造事实来源。Agent Loop 在持久化 `FinalAnswer` 前调用可选的回答策略端口；Harness Core 只传当前输入、受限会话历史、已完成的 `ToolObservation` 和模型答案，不导入制造服务。Worker 只为保存为 DeepSeek 的 Run 装配制造策略。该策略仅解析固定的 `生产日报 YYYY-MM-DD [产线]`、`生产分析 YYYY-MM-DD [产线]`，以及从最近已完成固定命令推导出的精确 `那昨天呢？`。

```mermaid
flowchart LR
    Model[外部 Model 决策] --> Loop[Agent Loop]
    Loop --> Tool[只读制造 Tool]
    Tool --> Snapshot[(本轮 Tool Step 快照)]
    Snapshot --> Policy[制造回答策略]
    Loop --> Policy
    Policy -->|名称、日期、产线与结构有效| Answer[确定性日报或分析文字]
    Policy -->|缺失或不符| Failure[Run 受控失败]
    Answer --> Store[(Model Step 与 Run 结果)]
```

匹配要同时核对工具名、调用参数和结果中的日期与产线，并验证结果结构；模型输出中的业务数字不进入交付文本。固定分析命令只允许一份分析 Tool 结果，固定日报命令夹带分析 Tool 结果时失败，因此分析草稿、审批和 Excel 使用同一已保存的分析快照，日报也不会携带未经审批的分析附件。策略抛出的受控错误走现有 Agent Loop 失败路径，在成功 Model Step 写入前结束 Run。Worker 接管后会从已保存的 Tool Step 恢复 Observation；遇到已保存的 Model Step 时再次运行策略并检查结果文本一致，防止旧的不合规回答因重放而完成，也不重复调用只读 Tool。已批准的旧外部 Run 在交付前也会重放已保存的 Step 并核对审批草稿。

固定命令以外的自由文本制造意图尚无可靠识别范围；普通非制造输入仍走原有模型路径。规则演示模型不绑定该策略，保持确定性实验的现有行为。此门槛不替代租户数据授权、真实生产数据外发治理或在线 DeepSeek 质量验收。决策见 [ADR-013](ADR.md#adr-013m56-在最终回答前校验制造工具证据)。

## M6.1 Agent 与 Prompt 版本固定

配置归属 `platform_services.configuration`，以租户隔离 Agent、Prompt 版本和 Agent 版本。管理员先创建不可变的 Prompt 内容，再创建引用模型与 Prompt 的 Agent 草稿版本；发布后，新 Run 才能显式选择该版本。发布与停用是服务端状态流转，不能通过修改 Prompt 文本或改绑模型来更新已发布版本。管理入口只暴露受控字段，不接受供应商端点或密钥。

```mermaid
sequenceDiagram
    participant Admin as 管理员
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Worker as Worker
    Admin->>API: 创建 Prompt 与 Agent 草稿版本
    API->>DB: 保存不可变内容与版本关系
    Admin->>API: 发布版本
    API->>DB: 更新发布状态
    API->>DB: 创建 Run 时锁定并核验已发布版本
    DB-->>API: 固定 agent_version_id、模型和 Prompt 版本
    API->>Worker: Redis 仅投递 Run ID
    Worker->>DB: 按 Run 引用加载不可变 Prompt
    Worker->>Worker: 装配模型并执行
    Admin->>API: 停用旧版本或发布新版本
    Worker->>DB: 旧 Run 恢复时仍加载原引用
```

新建资格必须在 Run 创建事务内核验，以免发布或停用与提交请求竞态。会话的幂等键先查旧 Run，再检查新建资格；同键同输入同版本可在停用后返回旧 Run。Worker 领取依据已保存的模型能力，执行时从 Run 引用读取对应 Prompt；停用不破坏历史执行。`system` Prompt 的正文传给 DeepSeek 适配器；`demo_rules` 保存空正文，继续使用代码中的确定性规则。旧 Run 的空配置引用继续走 M5 固定代码指令和规则模型回退。Harness Core 只接收已解析的模型身份与指令，不导入配置表或制造业务服务。Prompt 不改变 Tool Registry、Policy 或审批状态机。决策见 [ADR-014](ADR.md#adr-014m61-用不可变版本固定-agent-与-prompt-配置)。

## M6.2 按 Run 固定只读 Tool 集合

`platform_services.configuration.tool_catalog` 列出服务端实现的只读适配器和 Pydantic 参数合同。`tool_versions` 只保存受控适配器键、由服务端生成的 Schema、说明、超时和状态；不保存可执行代码、动态导入路径或外部请求端点。`agent_version_tools` 将一组已发布的本租户 Tool 版本绑定到 Agent 草稿版本。发布后关系不可更改。旧 M6.1 Agent 版本标为 `legacy`，保持三个内置工具；新 Agent 版本标为 `configured`，必须有非空绑定。

```mermaid
sequenceDiagram
    participant Admin as 租户管理员
    participant API as 配置 API
    participant DB as PostgreSQL
    participant Worker as Worker
    participant Registry as Tool Registry
    Admin->>API: 创建并发布受控 Tool 版本
    API->>DB: 保存 Schema、超时与发布状态
    Admin->>API: 在 Agent 草稿绑定 Tool 版本并发布
    API->>DB: 校验同租户、已发布与不可变关系
    API->>DB: 新 Run 固定 agent_version_id，重验 Tool 状态
    Worker->>DB: 按 Run 的 Agent 版本读取固定 Tool 集合
    Worker->>Registry: 装配已核对合同和固定超时
    Registry-->>Worker: 相同集合用于模型声明和实际调用
```

独立 Run 先预检发布资格，数据库 INSERT 触发器在提交事务中再次检查；会话 Run 在幂等查询后于同一事务校验。停用某个 Tool 版本会阻止依赖它的新 Run，已有 Run 仍读取原 Tool 合同并使用已保存的 Tool Step 恢复。Worker 在装配时核对数据库 Schema 与当前代码的 Pydantic 合同，Schema 漂移会安全失败，不能把数据库 Schema 直接当作新的执行校验器。规则模型的固定命令若指向未绑定工具，由 Registry 拒绝；DeepSeek 的工具声明也从同一个 Registry 生成。Tool 执行所调用的制造服务仍负责只读查询和确定性计算，Harness Core 不导入制造模块。此处仅控制租户内的配置选择，不提供真实制造数据的行级授权。决策见 [ADR-015](ADR.md#adr-015m62-按-agent-版本固定受控只读-tool-集合)。

## M6.3 Workflow、Policy 与配置控制室

`governance_catalog` 只声明服务端已编译的 Workflow 和 Policy 合同。当前 Workflow 固定为制造分析审批图；Policy 只能选择标准审批角色（`approver/admin`）或更严格的仅管理员审批。配置 JSON 是合同快照，不是动态解释执行的图、代码或权限表达式。API 不接受 Python、SQL、任意节点、外部 URL 或自定义角色集合。

```mermaid
sequenceDiagram
    participant Admin as Vue 配置控制室
    participant API as Governance API
    participant DB as PostgreSQL
    participant Worker as Worker
    participant Graph as LangGraph
    Admin->>API: 创建并发布 Workflow / Policy 版本
    API->>DB: 保存白名单合同与最小配置审计
    Admin->>API: 在 Agent 草稿固定治理版本
    API->>DB: 校验同租户、已发布与草稿状态
    Admin->>API: 发布 Agent 版本
    API->>DB: 再验 Prompt / Tool / Workflow / Policy
    API->>DB: 创建新 Run 时锁定并重验发布资格
    Worker->>DB: 按 Run 的 agent_version_id 加载固定合同
    Worker->>Graph: 使用代码编译的审批图与 PostgreSQL Checkpoint
    Admin->>API: 提交审批决定
    API->>DB: 按 Run 固定 Policy 校验当前角色
```

迁移前 Agent 版本标记为 `legacy`，继续使用原审批图和 `approver/admin` 角色。新 Agent 草稿自动绑定本租户最新已发布合同，也可在发布前显式替换。发布后绑定不可更改；停用 Workflow 或 Policy 只阻止依赖它的新 Run，已有 Run 和等待审批 Run 仍加载原合同恢复。Worker 会把数据库合同与当前代码目录逐字段核对，配置漂移会让 Run 安全失败，不能让数据库内容扩展执行能力。

管理员在 `#/catalog` 使用 Policy Intelligence Room 管理 Agent、Prompt、Tool、Workflow 与 Policy，并查看发布、停用和治理绑定事件；每次写操作后页面重新读取服务端状态。非管理员仍使用 M4 的只读运行目录。配置审计按租户隔离且不保存 Prompt 正文、密钥或业务数据，但仍是普通可变数据库记录，正式不可变留存属于 M8.4。决策见 [ADR-016](ADR.md#adr-016m63-只配置已编译-workflowpolicy-并固定到-agent-版本)。

## M7.1 制造数据合同与范围授权

Tool 配置只决定一次 Run 可以调用哪些适配器，不能代表用户可以读取哪些业务数据。M7.1 新增独立的制造数据授权边界：PostgreSQL 保存租户工厂、产线及用户逐产线有效日期；Worker 从 Run 权威记录读取 `tenant_id` 与 `created_by`，为该次尝试加载 `ManufacturingDataScope`。生产、质量、设备业务服务在仓库读取前调用同一范围对象。明确请求未授权产线或日期会抛出 `ManufacturingAccessDenied`，不能伪装成正常的“无数据”。省略产线只汇总请求日期内已授权的产线子集。

```mermaid
sequenceDiagram
    participant User as 已认证用户
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Worker as Worker
    participant Service as 制造业务服务
    User->>API: 创建 Run
    API->>DB: 保存 tenant_id、created_by 与模型/Agent 绑定
    Worker->>DB: 领取 Run 并读取创建主体
    Worker->>DB: 加载该用户的工厂/产线/日期授权
    Worker->>Service: 注入不可变 ManufacturingDataScope
    Service->>Service: 校验日期与可选产线
    Service->>Service: 仅过滤同租户、获授权工厂/产线记录
    Service-->>Worker: 业务结果 + 实际 data_scope
    Worker->>DB: 保存 Tool Step 快照
```

本地模拟记录也带租户、工厂与产线身份。三类来源共享同一范围对象，Tool Step 的 `data_scope` 记录实际使用的工厂和产线；Excel 继续从保存快照生成，并显示实际产线子集。授权在初始执行时读取当前状态；已保存 Tool Step 的审批恢复不重新查询制造数据，也不会因后来扩大授权而改写旧结果。持续下载时是否仍有权限将在 M8.3 的持久报告授权中复核。

迁移为既有本地用户回填 2026 年 DEMO/A/B 显式授权以保持升级可用，新建普通用户默认无制造数据权限。历史无租户 Run 保留原演示范围兼容，但 API 对登录用户不可见。当前没有 MES/ERP 网络连接、真实工厂字段映射或显式 `factory_id` Tool 参数；后者若加入必须发布新的 Tool 合同版本。决策见 [ADR-017](ADR.md#adr-017m71-在业务服务前执行用户制造数据范围授权)。

## M7.2 MES / ERP 只读测试来源

M7.2 在业务服务的 Repository 端口外实现 `adapters.manufacturing_http`。生产仓库先从 ERP 读取计划、再从 MES 读取实绩，按租户、工厂、产线、生产日和班次一一对账后才构造 `ProductionRecord`；质量与设备响应也映射到原领域模型。Repository 端口改为异步，外部 I/O 不阻塞 Worker 事件循环，KPI、阈值与审批规则仍留在普通领域服务。

```mermaid
sequenceDiagram
    participant Worker as Worker
    participant Scope as M7.1 Data Scope
    participant Adapter as HTTP Adapter
    participant ERP as ERP Test API
    participant MES as MES Test API
    participant Service as Domain Service
    Worker->>Scope: 按 Run 主体授权日期与产线
    Scope-->>Adapter: AuthorizedManufacturingQuery
    par 读取来源
        Adapter->>ERP: GET 授权范围内计划
        Adapter->>MES: GET 授权范围内实绩/质量/设备
    end
    Adapter->>Adapter: 严格字段映射、范围复核、业务键对账
    Adapter-->>Service: RecordBatch + SourceEvidence
    Service->>Service: 确定性 KPI / 异常规则
    Service-->>Worker: Tool 结果 + data_scope + data_sources
```

来源模式、基址、超时和凭据只由 Worker 部署环境提供；API、Vue、Agent/Tool 配置和模型参数不能提供任意地址。默认 `demo` 不联网。`test_http` 发生网络或合同故障时明确失败，不向内存样本降级。客户端不跟随重定向，不使用系统代理，限制响应大小，并且不会把凭据、完整 URL、查询参数或原始响应正文写入 Run、日志与 Trace。

`ManufacturingRecordBatch` 把记录与来源证据绑定。Tool Step 保存系统、数据集、快照标识、生成时间和记录数；Excel 从 Step 快照展示证据，审批恢复不重新访问来源。独立 `forgeagent_manufacturing_source` FastAPI 进程模拟只读 ERP/MES 并用 Worker 令牌认证，只用于本地契约和真实网络链路验收。真实工厂的主数据、时区、迟到数据、返工、抽检、单位及凭据管理仍需业务和安全评审。决策见 [ADR-018](ADR.md#adr-018m72-用部署固定的异步只读适配器接入测试-meserp)，协议见[来源合同](api/MANUFACTURING_SOURCE.md)。

## M7.3 不可变知识版本与独立解析 Worker

知识导入不进入 Agent Run Worker。FastAPI 只负责认证授权、接收字节、文件合同校验、原件保存和版本入队；独立 `knowledge-worker` 从 PostgreSQL 领取任务并完成解析。两类 Worker 不共享状态机或 Redis 队列，避免大文件、远端解析等待和资源峰值阻塞在线 Agent Run。

```mermaid
sequenceDiagram
    participant User as 已认证用户
    participant API as FastAPI
    participant Files as 受控文件存储
    participant DB as PostgreSQL
    participant KW as Knowledge Worker
    participant MinerU as 固定 MinerU 服务
    User->>API: 创建文档并上传版本字节
    API->>API: 校验角色、文件名、类型和 20 MiB 上限
    API->>Files: 原子写入随机对象键
    API->>DB: 保存不可变版本、SHA-256、queued
    KW->>DB: SKIP LOCKED 领取并取得 lease token
    KW->>Files: 按对象键读取并复核摘要
    alt UTF-8 文本或 Markdown
        KW->>KW: 确定性切片
    else PDF 或 Office
        KW->>MinerU: 创建任务、上传、轮询并下载同源结果 ZIP
        KW->>KW: 校验逐文件状态、ZIP 路径和输出上限
    end
    KW->>DB: 按 lease token 原子保存片段并完成
    User->>API: 查看版本状态与可追溯片段
```

文档容器与版本分离；新上传只增加版本，不覆盖历史内容。版本状态为 `queued`、`parsing`、`completed` 或 `failed`。领取使用 `FOR UPDATE SKIP LOCKED`，租约过期可由另一进程回收；完成、失败和心跳必须携带当前 token，旧 Worker 不能覆盖新尝试。租户 ID 进入文档、版本、片段的复合约束，API 的每次读取和重试也显式带租户范围。

本地文件适配器只用于当前 Compose，共享命名卷给 API 和知识 Worker；正式环境可替换对象存储，但不能把主机绝对路径写进数据库。MinerU URL、超时和凭据只属于知识 Worker 部署配置，结果下载必须与配置服务同源。日志和错误只保留稳定分类，不记录文档正文、凭据或远端响应正文。M7.3 输出片段但不把它们交给模型；检索、引用和回答评估由 M7.4 另建边界。决策见 [ADR-019](ADR.md#adr-019m73-用不可变版本和独立-worker-导入知识文档)。

## M7.4 有界词法检索与引用证据门槛

`PostgresKnowledgeStore` 先在租户条件下为每份文档选择版本号最大的 `completed` 版本，再以固定候选上限读取片段；领域层使用规范化后的 ASCII 词项和中文二元组做确定性评分与稳定排序。API 和 Tool 共用同一检索实现，租户 ID 只由会话或 Run 注入，查询不能提供 SQL、索引、文档路径或外部地址。

```mermaid
sequenceDiagram
    participant User as 已认证用户
    participant API as API / Worker
    participant Store as Knowledge Store
    participant Ranker as Lexical Ranker
    participant Policy as Evidence Policy
    User->>API: 搜索或“知识查询 问题”
    API->>Store: tenant_id + 有界 query/limit
    Store->>Store: 每文档最近 completed 版本 + 候选上限
    Store->>Ranker: 可追溯片段
    Ranker-->>API: 稳定排序与引用快照
    API->>Policy: 保存 Tool Step 后形成最终回答
    Policy->>Policy: 校验 query、序号、范围、哈希、唯一快照
    Policy-->>User: [K1] 原文证据或明确无答案
```

规则模型从 Tool 结果确定性格式化引用；外部模型即使返回自写答案，固定知识命令也由 Evidence Policy 覆盖。已保存 Model Step 重放执行相同校验且不重跑已完成 Tool。文档正文只作为不可信数据引用，不能授予工具或权限。当前没有 embedding、向量索引、rerank 或生成式归纳，黄金评估只度量词法排序、引用格式和无答案行为。决策见 [ADR-020](ADR.md#adr-020m74-先建立确定性词法检索和服务端引用门槛)。
## M10.1 设备知识的归属、发布与持续授权

设备知识复用 M7 的不可变版本、解析 Worker、片段与词法检索，不建立第二套文档存储。新增 `equipment_assets` 将设备资产固定到租户产线；设备类 `knowledge_documents` 保存资产元数据快照、类别、语言、业务版本和有效区间。创建、上传和批准设备文档只允许管理员，解析成功只证明内容可读，不自动成为正式依据。

```mermaid
sequenceDiagram
    participant Admin as 管理员
    participant API as Knowledge API
    participant KW as Knowledge Worker
    participant DB as PostgreSQL
    participant User as 用户 / Agent Run
    Admin->>API: 登记资产（租户 + 产线）
    Admin->>API: 创建设备文档并上传版本
    API->>DB: 保存 draft 与设备元数据快照
    KW->>DB: 解析不可变版本与片段
    Admin->>API: 显式批准
    API->>DB: 要求 draft + completed 版本
    User->>API: list / get / search
    API->>DB: 用户身份 + 当前日期 + 产线授权过滤
    DB-->>User: 仅 approved 且有效的设备证据
```

数据库复合外键保证资产、产线和文档属于同一租户。批准后的设备文档不再接受上传或失败版本重试；内容修订必须创建新草稿并再次批准，避免更高版本未经批准自动替换证据。用户可见性不是 Prompt 或前端筛选：API 从 Cookie 主体注入 `user_id`，Agent Worker 从 Run 的 `created_by` 注入同一身份，Store 用 `manufacturing_access_grants` 和当前日期执行过滤。授权被收紧后，尚未检索的 Run 立即使用新范围；已保存 Tool Step 仍是历史快照。管理员读取使用审计视图，可看到 `draft`、`future`、`expired` 和 `retired`，但这些状态不会进入普通用户或 Agent 检索。

M10.1 不增加任何设备写入 Tool。设备教程状态与高风险门槛由下节的独立确定性服务实现。决策见 [ADR-023](ADR.md#adr-023m101-设备知识采用显式发布与持续制造授权)。

## M10.2–M10.3 证据绑定教程状态机与安全门槛

教程是业务学习服务，不把步骤自由生成交给模型，也不复用 Agent Loop 作为安全状态机。管理员从已批准设备文档的一个固定完成版本选择 `knowledge_chunks`；Store 直接复制片段原文和哈希到不可变教程步骤，数据库触发器核对来源版本、片段正文与哈希。教程发布后正文、顺序与风险元数据不可修改；修订需要新教程。

```mermaid
sequenceDiagram
    participant Admin as 管理员
    participant API as Tutorial API
    participant DB as PostgreSQL
    participant User as 获授权用户
    Admin->>API: 选择固定版本片段 + 风险元数据
    API->>DB: draft 教程与来源步骤
    DB->>DB: 核对 approved 文档、完成版本、正文哈希和高风险字段
    API->>DB: 发布教程
    User->>API: 设备教程 资产编码 固定问题
    API->>DB: 重新检查授权、有效期和发布状态
    DB-->>User: 步骤原文 + [Tn] + 版本/片段/哈希
    User->>API: 下一步
    API-->>User: 高风险时阻断并签发一次性令牌
    User->>API: 确认安全条件 8位令牌
    API->>DB: 校验摘要并记录自我声明
    DB-->>User: 允许继续；不声明现场已被检测
```

`equipment_tutorial_sessions` 以租户、用户和 `interaction_id` 唯一保存当前步骤、已确认步骤、令牌摘要与状态。令牌只返回一次，数据库只保存 SHA-256；每次阻断响应会轮换令牌，旧令牌不能重放。返回上一步清除确认。每条后续命令都重新检查资产启用、教程发布、文档批准/有效期和当前制造授权；条件变化时事务内把会话置为 `invalidated` 并记录事件。完成只表示学习流程结束，不表示获得操作资质。

命令解析只接受完整固定语法：开始、下一步、重复、为什么、返回上一步和带八位令牌的确认；附带 Prompt Injection 的文本不会被部分匹配。高风险与严重步骤由数据库和 Pydantic 双重要求 PPE、停机、LOTO 和确认文案。该服务不包含 PLC、机器人或机床写适配器，也不把用户确认解释为传感器或联锁证据。设计取舍见 [ADR-024](ADR.md#adr-024m102m103-用证据绑定状态机实现设备教程与安全确认)。

## M8.1 企业 OIDC 与本地授权分离

OIDC Adapter 只处理 discovery、Authorization Code + PKCE、state/nonce 和 ID Token 验证。身份 Store 以 `(issuer, subject)` 固定外部主体，并在部署指定租户内 JIT 建立账号；email 碰撞失败关闭。组声明只进入四档粗粒度角色映射，制造范围、知识租户范围、Tool Registry、Policy 与审批继续由本地服务端执行。

企业会话仍使用 ForgeAgent HttpOnly Cookie，数据库只保存 Cookie 摘要；角色变化和停用原子撤销目标用户全部会话。每个请求重新检查 `users.active`，本地停用立即生效。IdP 侧停用只有在下一次重新认证或未来目录同步后可知，当前以一小时企业会话缩短窗口，不把 OIDC 登录误称为完整账号生命周期同步。

授权码、Token、client secret 和远端错误正文不进入 Run、日志或 Trace。OIDC 地址和目标租户只来自部署配置，不能由用户、Prompt 或模型提供。

## M8.2–M8.4 治理账本、持久报告与审计链

外部模型响应把真实 usage 交给 Agent Loop；预算 Governor 在请求前检查租户月累计，并在响应后幂等记账。PostgreSQL 是权威源，Langfuse 只接收去正文的 best-effort 镜像。报告由 API 从已保存 Tool Step 生成，先原子写对象、再签发元数据；后续下载只交付已签发字节并验证摘要。

治理审计由数据库函数按租户 advisory lock 串行追加 SHA-256 链，触发器拒绝修改与删除。应用读取时重算哈希和链接；保留策略只表达期限与 legal hold，M8 不执行清理。
