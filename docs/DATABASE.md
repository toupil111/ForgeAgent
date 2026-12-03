# ForgeAgent 数据库设计

状态：Draft

## 设计范围

首阶段需要覆盖租户、用户、Agent、Tool、Session、Run、Step、Checkpoint、Approval、Report、Audit 和 Evaluation。

## 设计原则

- 任务状态和审批状态使用显式状态机。
- 运行记录保留 Trace、模型、Prompt、工具和成本信息。
- 租户数据隔离通过服务端约束和数据库字段共同保证。
- Schema 变化使用 Alembic 迁移并记录回滚方式。

## M0 迁移基线

`backend/migrations/versions/0001_baseline.py` 是空 Schema 标记，用于验证迁移工具链。正式实体表在后续里程碑以增量迁移引入。执行 `make migrate` 会建立 Alembic 版本记录。

## M1 Run 最小持久化

迁移 `0002_runs` 建立三张表：

| 表 | 核心字段 | 用途 |
| --- | --- | --- |
| `runs` | `id`、`prompt`、`status`、`result`、时间戳 | 一次任务的当前状态与结果 |
| `run_steps` | `run_id`、`sequence`、`kind`、`status`、`payload` | 工具和模型步骤，`(run_id, sequence)` 唯一 |
| `run_events` | 自增 `id`、`run_id`、`kind`、`payload`、时间戳 | 可按 ID 续读的 SSE 事件 |

`run_steps.run_id` 和 `run_events.run_id` 外键指向 `runs.id`；`run_events` 有 `(run_id, id)` 索引。状态为 `queued → running → completed/failed`，`queued` 与 `running` 均可转为 `cancelled`。只有 `running` 可写入完成或失败，取消不会被完成状态覆盖。步骤和普通事件在同一事务中先以 `SELECT ... FOR UPDATE` 锁定 Run 行并确认 `running`，与取消或完成的条件更新按行锁顺序提交。若取消先提交，迟到的步骤和普通事件不会写入；若步骤先提交，取消会等待步骤事务结束。M1 的数据只用于本地演示，后续仍需加入租户、用户、模型版本、审计和保留策略。

## M2 Excel 报告的临时来源

当前报表下载读取已完成 Run 的 `run_steps.payload`，选出 `name=manufacturing_daily_analysis` 的工具结果快照。Excel 在请求中即时生成，不写入数据库或对象存储，因此本阶段不新增 `reports` 表或迁移。工具结果是演示来源记录，不能代替正式报表的版本、签发、审批、撤回、留存和下载审计模型；这些实体及授权约束留待后续设计。

## M3 审批记录、租约和 Checkpoint

迁移 `0003_approval_workflow` 扩展 `runs.status` 的 CHECK 约束，增加 `waiting_approval` 和 `rejected`；增加可空的 `runs.lease_token`，并建立 `(status, updated_at)` 索引，供恢复扫描寻找久未更新的任务。新表 `approvals` 以 `run_id` 为主键和指向 `runs.id` 的级联删除外键；一条 Run 至多对应一条审批记录。

| 字段 | 约束与含义 |
| --- | --- |
| `approvals.run_id` | 主键、外键；关联被审批的分析 Run |
| `approvals.status` | CHECK：`pending`、`approved`、`rejected`、`cancelled` |
| `approvals.actor` | 可空；本地演示决定时由服务端写入 `local_demo_reviewer`，不是用户认证身份 |
| `approvals.decided_at` | 可空；决定或取消发生的时间 |
| `approvals.created_at` | 创建待审批记录的时间 |

```mermaid
erDiagram
    RUNS ||--o| APPROVALS : has
    RUNS ||--o{ RUN_STEPS : records
    RUNS ||--o{ RUN_EVENTS : emits
    RUNS {
        text id PK
        text status
        text result
        text lease_token
        timestamptz updated_at
    }
    APPROVALS {
        text run_id PK,FK
        text status
        text actor
        timestamptz decided_at
        timestamptz created_at
    }
```

有数据的分析 Run 在草稿回答已保存、审批图中断点已持久化后，`running → waiting_approval`，同时插入 `pending` 审批记录并写 `approval_requested` 事件。此时 `runs.result` 保存草稿文本，不能把它当作已交付答案。批准或拒绝事务把审批改为对应决定，Run 改为 `queued` 并写 `approval_decided`；Worker 恢复图后分别将 Run 置为 `completed` 或 `rejected`，拒绝终态同时写 `run_rejected`。`queued`、`running`、`waiting_approval` 可取消；若审批仍为 `pending`，同步改为 `cancelled`。

决定和取消都锁定同一 Run 行，以事务顺序确定唯一结果。同一决定重试只读现有结果，不重复写事件；相反决定或取消后决定被拒绝。Worker 每次领取 `queued` 或超时的 `running` Run 时写新 `lease_token`，心跳更新 `updated_at`。Step、普通事件、等待审批和完成写入均核对当前令牌；被接管的旧 Worker 无法覆盖新执行者。`run_steps` 的 `(run_id, sequence)` 唯一约束继续存在；重复保存同一内容为幂等操作，冲突内容报错。恢复扫描从较久未更新的 `queued/running` Run 补发 ID；Redis 列表仍不是权威状态。

LangGraph PostgreSQL checkpointer 管理自己的 Checkpoint 表，按 Run ID 对应的 `thread_id` 保存图位置。它们和 `runs/approvals` 不在同一业务事务中；不能用 Checkpoint 替代审批记录，也不能只凭 `runs.status` 推断图恢复点完好。Worker 必须核对两侧并补偿中间崩溃窗口。`0003` 降级会先检查是否还有 `waiting_approval` 或 `rejected` Run；有则拒绝降级，以免旧状态约束无法表示现有数据。

## M4.1 持久会话与轮次

迁移 `0004_sessions` 建立 `sessions`，并给 `runs` 增加可空的会话字段。旧 Run 的 `session_id`、`turn_index` 和 `client_turn_id` 均为 NULL，保持原 ID 查询能力。

| 表和字段 | 约束与用途 |
| --- | --- |
| `sessions.id` | 文本 UUID 主键 |
| `sessions.title` | 1–100 字标题；默认“新会话”，第一轮提交时可由输入生成 |
| `sessions.next_turn` | 下一个正整数轮次；在会话行锁下分配 |
| `sessions.created_at` / `updated_at` | 创建时间 / 最近提交时间；列表排序使用后者和 ID |
| `runs.session_id` | 可空外键；旧独立 Run 为 NULL |
| `runs.turn_index` | 会话内从 1 开始的轮次；旧 Run 为 NULL |
| `runs.client_turn_id` | 客户端生成的 UUID 文本；网络重试复用 |

`runs_session_fields_check` 要求三个字段要么全为 NULL，要么同时存在且 `turn_index > 0`。`(session_id, turn_index)` 和 `(session_id, client_turn_id)` 各有唯一约束；`ux_runs_one_active_per_session` 是仅覆盖 `queued/running/waiting_approval` 的部分唯一索引。`ix_sessions_recent(updated_at, id)` 支持最近会话的游标分页；轮次查询使用唯一轮次索引反向扫描。Run 与 `run_queued` 事件在同一事务提交，然后才向 Redis 投递 ID，因此队列故障不会留下无数据库记录的轮次。

```mermaid
erDiagram
    SESSIONS ||--o{ RUNS : contains
    RUNS ||--o{ RUN_EVENTS : emits
    RUNS ||--o{ RUN_STEPS : records
    RUNS ||--o| APPROVALS : may_request
    SESSIONS {
        text id PK
        text title
        int next_turn
        timestamptz updated_at
    }
    RUNS {
        text id PK
        text session_id FK
        int turn_index
        text client_turn_id
        text status
    }
```

会话列表和轮次列表采用 keyset 分页。会话 `updated_at` 只在创建轮次时变化，已存在游标的页面与并发提交之间可能出现列表顺序变化；客户端刷新列表即可获取最新顺序。尚无用户、租户或会话删除规则，不能把此 Schema 用于公开多租户服务。

## M5.1 Run 审计事件

迁移 `0005_audit_events` 新增 `audit_events`，与原有 Run 关联，不回填历史审批或下载记录。

| 字段 | 约束与用途 |
| --- | --- |
| `id` | 自增大整数主键；按 Run 倒序翻页的游标 |
| `run_id` | 非空外键，指向 `runs.id`；当前沿用级联删除，正式留存策略待定 |
| `action` | CHECK：`approval_decided` 或 `report_generated` |
| `actor` | 可空；审批为 `local_demo_reviewer`，报告生成没有已认证的用户身份 |
| `details` | 非空 JSONB；审批只存决定，报告只存字节数与 SHA-256 摘要 |
| `created_at` | PostgreSQL 写入时间 |

索引 `ix_audit_events_run_id_id(run_id, id)` 支持 `GET /runs/{id}/audit` 按 ID 倒序翻页。审批决定、Run 状态、SSE 事件和审计插入共用一个事务；同决定重试不会再次插入。每次成功生成 Excel 可追加一条 `report_generated`，同一 Run 因多次下载可有多条记录。报告事件只证明文件在服务端生成并准备返回。当前应用只提供追加和查询路径，但数据库账户尚无禁止 UPDATE/DELETE 的独立审计权限，Run 级联删除也会删除对应审计；不能将该表当成不可篡改或具备正式留存保证的合规日志。已有事件时，迁移降级会拒绝删除审计表。

## M5.2 本地身份与租户归属

迁移 `0006_identity_tenants` 建立身份表，并给既有 `sessions` 和 `runs` 增加归属字段。迁移不回填历史记录，两个归属字段同时为 NULL 的旧行对新登录用户不可见。

| 表和字段 | 约束与用途 |
| --- | --- |
| `tenants.id`、`slug`、`name` | 租户主键、唯一短标识和显示名 |
| `users.id`、`tenant_id`、`email`、`password_hash`、`role`、`active` | 用户隶属一个租户；邮箱全局唯一且小写；角色限定为四种；密码只存 scrypt 摘要 |
| `auth_sessions.token_hash`、`user_id`、`csrf_token`、`expires_at` | 只保存随机 Cookie 令牌的 SHA-256 摘要；关联用户、CSRF 值和有效期 |
| `sessions.tenant_id`、`created_by` | 新会话创建时成对写入，旧行为 NULL |
| `runs.tenant_id`、`created_by` | 独立 Run 或会话轮次创建时成对写入，旧行为 NULL |

```mermaid
erDiagram
    TENANTS ||--o{ USERS : owns
    USERS ||--o{ AUTH_SESSIONS : logs_in
    TENANTS ||--o{ SESSIONS : owns
    TENANTS ||--o{ RUNS : owns
    USERS ||--o{ SESSIONS : creates
    USERS ||--o{ RUNS : creates
    SESSIONS ||--o{ RUNS : contains
```

`sessions` 与 `runs` 的 `(created_by, tenant_id)` 复合外键指向 `users(id, tenant_id)`，两列的成对 CHECK 防止仅写一个归属字段。`runs(session_id, tenant_id)` 复合外键指向 `sessions(id, tenant_id)`，使新增会话轮次不能跨租户挂接。`ix_sessions_tenant_recent` 与 `ix_runs_tenant_created` 支持租户内列表和时间排序；运营及审计列表先按 Run 租户限定再分页。身份表与租户归属记录一旦存在，迁移降级会拒绝丢弃这些数据。当前邮箱是全局唯一键；未来企业身份源和同邮箱多租户成员关系需要单独设计。

## M5.3 Run 起始追踪上下文

迁移 `0007_run_trace_origin` 给 `runs` 增加可空的 `origin_traceparent`。API 创建新 Run 时，在创建事务内保存服务端生成的 W3C Trace Context；迁移前的 Run 保持 NULL，Worker 不因该字段缺失拒绝执行。该值只用于 OpenTelemetry Span Link，不是授权凭据、租户归属、状态或幂等键。排队、重试和审批恢复依旧以 Run ID、PostgreSQL 状态与租约为准；Redis 消息体仍只有 Run ID。

## M5.5 Run 模型身份

迁移 `0008_run_model_binding` 为 `runs` 增加三个文本字段。API 创建独立 Run 或会话轮次时，在 Run 与首条 `run_queued` 事件的事务中写完整三元组；它只记录模型身份，不保存密钥、端点或模型输入。

| 字段 | 当前合法值与含义 |
| --- | --- |
| `model_provider` | `demo` 或 `deepseek`；历史 Run 为 NULL |
| `model_name` | `manufacturing-demo`、`deepseek-flash` 或 `deepseek-v4-pro`，须与提供方匹配 |
| `prompt_version` | 规则模型为 `demo-rules-v1`，DeepSeek 适配器为 `m5.4-v1` |

`runs_model_binding_check` 只允许三个字段全部为空，或完整的规则/DeepSeek 合法组合。三个 NULL 用于保留迁移前 Run 以及直接创建的旧式内部测试记录；应用读取时将其显示并执行为 `demo/manufacturing-demo/demo-rules-v1`，数据库原值不回填。`runs_model_binding_immutable` UPDATE 触发器拒绝创建后改变任一字段，即使直接执行 SQL 也不能切换已有 Run 的模型。旧式空三元组可以作为旧 Run 保留，但不能事后改写成外部模型。

Worker 在 `claim` 和恢复扫描中以三元组过滤能执行的 Run：所有 Worker 可处理规则和旧式空三元组；外部 Run 需要与 Worker 当前允许的 DeepSeek 模型名及 Prompt 版本一致。过滤不新增索引，沿用 `runs(status, updated_at)` 的恢复候选索引；后续模型数和 Run 量增长时需评估查询计划。会话的 `(session_id, client_turn_id)` 仍是幂等键，重试必须比较原输入和有效模型绑定。迁移降级会先检查有无已保存的非空绑定；存在时拒绝删除字段，以免丢失用户选择。

## M6.1 Agent 与 Prompt 配置版本

迁移 `0009_agent_prompt_versions` 新增租户归属的 Agent 配置、Prompt 版本、Agent 版本，并给 `runs` 增加可空的 `agent_version_id`。既有 Run 不回填；空引用继续解释为 M5 内置代码版本。

| 实体 | 关键字段与约束 |
| --- | --- |
| `agents` | `id`、`tenant_id`、租户内唯一 `slug`、显示 `name`；租户外不可读取。 |
| `prompt_versions` | `id`、`agent_id`、`revision`、`kind`、`content`、创建时间；`system` 保存非空正文，`demo_rules` 保存空正文并引用代码规则；内容和归属创建后不可更改。 |
| `agent_versions` | `id`、`agent_id`、`prompt_version_id`、`model_provider`、`model_name`、发布状态和时间；模型及 Prompt 绑定不可更改，状态只允许草稿→发布→停用。 |
| `runs.agent_version_id` | 可空外键；新建受管 Run 与模型三元组同事务固定，后续 UPDATE 不可改变。 |

```mermaid
erDiagram
    TENANTS ||--o{ AGENTS : owns
    AGENTS ||--o{ PROMPT_VERSIONS : defines
    AGENTS ||--o{ AGENT_VERSIONS : publishes
    PROMPT_VERSIONS ||--o{ AGENT_VERSIONS : used_by
    AGENT_VERSIONS ||--o{ RUNS : pinned_by
```

新建 Run 需在事务中锁定版本，确认版本已发布、属于 Run 租户、模型身份与请求一致；数据库约束同时阻止直接 SQL 绕过。发布新版本或停用旧版本不得删除被引用的内容。Worker 读取历史 Run 时允许已停用版本，只按保存的引用加载原内容；审批恢复也走同一规则。Prompt 正文只存在配置表，不写入 Redis、Run 事件和 Trace。索引支持租户内 Agent 列表和版本查询；Run 的版本引用由外键保护。配置删除权限与正式留存策略归 M8.4。

## M6.2 Tool 版本与 Agent 绑定

迁移 `0010_tool_versions` 新增租户内 Tool 版本、Agent 版本到 Tool 版本的绑定，并在 `agent_versions` 增加 `tool_policy`。已有 Agent 版本标记为 `legacy`，继续使用原有三个内置 Tool；迁移后的 Agent 版本必须为 `configured`。Run 不增加可变 Tool 字段，已有 `runs.agent_version_id` 指向固定的 Agent 版本和其 Tool 集合。

| 实体 | 关键字段与约束 |
| --- | --- |
| `tool_versions` | `id`、`tenant_id`、`adapter_key`、`revision`、`description`、JSONB `arguments_schema`、`timeout_seconds`、`status`、发布时间与创建时间；租户、适配器、修订号唯一。适配器键仅限三个内置只读工具，超时为 0.1–10 秒。正文创建后不可 UPDATE，状态只允许草稿→发布→停用。 |
| `agent_version_tools` | `(agent_version_id, adapter_key)` 主键；复合外键确保 Tool 版本 ID 与适配器键一致。触发器验证 Agent 仍是草稿、Tool 已发布且双方同租户，发布后禁止增删改绑定。 |
| `agent_versions.tool_policy` | `legacy` 或 `configured`；迁移只将旧行标为 `legacy`，新行只能为 `configured`，后续不可改写。发布配置版 Agent 时必须有至少一个仍发布的 Tool。 |

```mermaid
erDiagram
    TENANTS ||--o{ TOOL_VERSIONS : owns
    AGENT_VERSIONS ||--o{ AGENT_VERSION_TOOLS : fixes
    TOOL_VERSIONS ||--o{ AGENT_VERSION_TOOLS : selected_by
    AGENT_VERSIONS ||--o{ RUNS : pinned_by
```

新 Run 创建时，数据库 INSERT 触发器再次核对所引用 Agent 版本的每个 Tool 均已发布且属于 Run 租户，防止绕过 API 和停用竞态。旧 Run 的恢复不检查当前发布状态；Tool 版本的外键维持固定引用。Schema 与 Python 实现的一致性由应用发布和 Worker 装配时复核，数据库只限制 Schema 为 JSON 对象，不能单独证明其语义正确。制造模拟数据仍为各租户共用，配置表的租户关系不是业务数据授权。

## M6.3 Workflow、Policy 与配置审计

迁移 `0011_workflow_policy_versions` 增加以下实体：

| 表 / 字段 | 约束与用途 |
| --- | --- |
| `workflow_versions` | 租户内不可变 Workflow 合同快照；当前只允许 `manufacturing_approval_v1` |
| `policy_versions` | 租户内不可变 Policy 合同快照；只允许标准审批和仅管理员审批 |
| `agent_version_governance` | Agent 版本到 Workflow / Policy 的一对一固定关系 |
| `agent_versions.governance_policy` | `legacy` 或 `configured`；迁移前版本不改变原行为 |
| `configuration_audit_events` | 发布、停用和 Agent 治理绑定的租户内最小事件 |

```mermaid
erDiagram
    TENANTS ||--o{ WORKFLOW_VERSIONS : owns
    TENANTS ||--o{ POLICY_VERSIONS : owns
    AGENT_VERSIONS ||--o| AGENT_VERSION_GOVERNANCE : pins
    WORKFLOW_VERSIONS ||--o{ AGENT_VERSION_GOVERNANCE : selected_by
    POLICY_VERSIONS ||--o{ AGENT_VERSION_GOVERNANCE : selected_by
    TENANTS ||--o{ CONFIGURATION_AUDIT_EVENTS : records
```

Workflow 与 Policy 版本只能 `draft → published → disabled`，正文、键、租户和修订号不可更新。绑定只允许写入同租户、已发布版本，且仅能在 Agent 草稿阶段删除后重建；Agent 发布触发器要求存在恰好一组可用治理合同。新 Run 的 INSERT 触发器再次检查版本仍为已发布，避免应用预检后的并发停用。执行和审批恢复只按已保存的 Agent 版本读取固定内容，不要求治理版本仍为发布状态。

`configuration_audit_events.details` 只保存版本号、合同键和关联 ID；不保存 Prompt、Cookie、密钥或制造数据。该表当前没有 WORM 存储、签名链或保留策略，不能宣称为合规不可变审计。

## M7.1 制造目录与用户数据范围

迁移 `0012_manufacturing_data_scope` 新增工厂、产线和逐用户有效期授权。Tool 参数继续使用租户内唯一的产线代码；数据库主键与显示代码分离，API 写入授权时必须提交数据库产线 ID。

| 表 | 关键字段与约束 |
| --- | --- |
| `manufacturing_factories` | `id`、`tenant_id`、租户内唯一 `code`、`name`；租户删除时级联清理本地目录。 |
| `manufacturing_lines` | `id`、`tenant_id`、`factory_id`、租户内唯一 `code`、`name`；`(factory_id, tenant_id)` 复合外键阻止挂到外租户工厂。 |
| `manufacturing_access_grants` | `user_id`、`line_id`、`tenant_id`、`valid_from`、`valid_to`、`source`；用户/产线均以复合外键绑定同一租户，用户与产线组合唯一，结束日期不得早于开始日期。 |

```mermaid
erDiagram
    TENANTS ||--o{ MANUFACTURING_FACTORIES : owns
    MANUFACTURING_FACTORIES ||--o{ MANUFACTURING_LINES : contains
    USERS ||--o{ MANUFACTURING_ACCESS_GRANTS : receives
    MANUFACTURING_LINES ||--o{ MANUFACTURING_ACCESS_GRANTS : grants
    TENANTS ||--o{ MANUFACTURING_ACCESS_GRANTS : scopes
```

升级会为每个既有本地租户建立 `DEMO` 工厂及 `A/B` 产线，并给既有用户写 `2026-01-01` 至 `2026-12-31` 的 `migration` 授权。应用新建租户时只给首个管理员写 `bootstrap` 授权；之后创建的用户没有默认授权。管理员通过 API 原子删除并重建目标用户的 `api` 授权。降级会拒绝删除管理员管理过的授权，避免静默丢失范围配置。

制造模拟记录本身不写入 PostgreSQL，但领域记录带 `tenant_id`、`factory_id` 和 `line_id`；内存仓库只接受已授权查询对象并同时过滤三层身份。Run 的 `created_by` 原本已存在，本切片修复 Worker 读取合同，确保它不会因查询遗漏创建者而退回历史演示范围。

## M7.2 外部来源快照证据

M7.2 不新增来源连接表，测试系统地址和凭据只存在于 Worker 部署环境，避免数据库配置成为任意 URL 或密钥入口。外部原始记录也不复制到 ForgeAgent PostgreSQL；生产、质量和设备领域服务只在 Run 执行期间读取。

成功 Tool Step 的既有 JSONB `payload.result` 增加 `data_sources` 数组，每项只保存 `system`、`dataset`、`snapshot_id`、带时区 `generated_at` 和非负 `record_count`。它与 M7.1 的 `data_scope`、聚合业务结果一起成为本次 Run 的不可变历史快照；审批恢复和 Excel 下载读取该 Step，不重新访问 MES/ERP。旧 Step 允许没有此字段。来源访问审计、持久原始数据、连接配置生命周期和凭据轮换仍需后续治理设计。

## M7.3 知识文档、不可变版本与片段

`knowledge_documents` 是租户内的逻辑文档容器，保存标题、创建者和更新时间。`knowledge_document_versions` 只追加版本，保存原文件名、扩展名、媒体类型、大小、SHA-256、随机对象键、解析状态、解析器、尝试次数、受控错误码及租约字段。`(tenant_id, document_id, version_number)` 唯一，已有版本不覆盖；数据库不保存本机绝对路径或解析服务凭据。

`knowledge_chunks` 只属于一个完成版本，以 `(tenant_id, document_version_id, ordinal)` 唯一保存顺序、正文、字符起止、内容 SHA-256 和 JSON 定位信息。版本与片段外键同时携带 `tenant_id`，阻止跨租户关联。删除文档级联删除版本和片段，但用户被文档或版本引用时受限制，避免失去创建者来源。

解析领取在一个事务中通过 `FOR UPDATE SKIP LOCKED` 选择 `queued` 或租约过期的 `parsing` 版本，并写入新的 `lease_token`、到期时间和递增尝试次数。完成事务先核对 token，再替换该版本片段并写 `completed`；失败与心跳同样使用 token fencing。只有 `failed` 可由租户内有写权限的用户恢复为 `queued`。片段正文保存在 PostgreSQL；M7.4 直接读取这些片段建立词法基线，未新增向量索引或独立引用实体。

## M7.4 检索读取边界

M7.4 不新增向量表或引用实体。检索通过现有 `knowledge_document_versions` 和 `knowledge_chunks` 读取：CTE 在 `tenant_id` 与 `status='completed'` 条件内按 `(tenant_id, document_id, version_number DESC)` 选择每份文档最近完成版本，然后在固定候选上限内交给领域评分。更新的 `failed`、`queued` 或 `parsing` 版本不会遮蔽较旧但已完成的版本。

引用随 Tool Step 的 JSON 快照保存，包含版本、片段定位、正文和 SHA-256；Evidence Policy 在最终回答和重放时复核。迁移 `0014_knowledge_search_tool` 仅把 `knowledge_search` 加入受控 `tool_versions.adapter_key` 白名单，不改变既有已发布 Agent 的工具集合。规模扩大后应建立独立、版本化的索引快照，而不是取消候选上限或无界扫描。
## M10.1 设备资产与知识发布范围

迁移 `0017_equipment_knowledge_scope` 新增 `equipment_assets`，并扩展 `knowledge_documents`。普通文档以 `document_kind='general'` 保持历史字段为空；设备文档以 `document_kind='equipment'` 强制具有完整归属。

| 表 / 字段 | 约束与用途 |
| --- | --- |
| `equipment_assets` | 租户内唯一 `asset_code`；保存 `line_id`、名称、厂商、型号、设备类型和启用状态。`(line_id, tenant_id)` 复合外键阻止跨租户产线绑定。 |
| `knowledge_documents.equipment_asset_id / line_id` | 同时以资产、租户和产线复合外键绑定，保证文档的资产与产线一致。 |
| 设备元数据快照 | `manufacturer`、`equipment_model`、`equipment_type`、`document_category`、`language_code`、`business_version`；资产后续变化不会静默改写已建文档的适用声明。 |
| 有效与发布字段 | `effective_from`、`effective_to`、`publication_status`、`approved_by`、`approved_at`；有效期不能倒置，草稿不得有批准信息，已批准或退役必须保存同租户批准人和时间。 |

设备类别限定为 `manual`、`sop`、`inspection`、`troubleshooting`、`training`、`safety`，语言使用 `zh-CN` 一类受限格式。可见性查询要求 `publication_status='approved'`、当前日期处于有效区间，并存在同租户、同用户、同产线且当前有效的 `manufacturing_access_grants`。管理员审计查询可跳过可见性条件，但不能绕过写入约束。发布操作只把存在 `completed` 版本的 `draft` 原子更新为 `approved`。

## M10.2–M10.3 设备教程、会话与事件

迁移 `0018_equipment_tutorials` 增加教程持久状态机，并给文档与版本补充复合唯一键，供全部教程外键携带租户和来源归属。

| 表 | 关键字段与约束 |
| --- | --- |
| `equipment_tutorials` | 固定 `equipment_asset_id`、`line_id`、`document_id`、`document_version_id`、触发问题和 `draft/published/retired`；来源必须是同租户已批准设备文档的完成版本。 |
| `equipment_tutorial_steps` | 教程内顺序唯一；固定来源片段、原文、SHA-256、风险、PPE、停机、LOTO 与确认文案。触发器要求原文/哈希等于来源片段，并禁止发布后修改。 |
| `equipment_tutorial_sessions` | `(tenant_id, user_id, interaction_id)` 唯一；保存当前序号、已确认序号、一次性令牌摘要和 `active/completed/invalidated`。 |
| `equipment_tutorial_events` | 追加记录 start/next/repeat/why/back/confirm/complete/invalidate、前后序号和 shown/blocked/confirmed/completed/refused 结果。 |

```mermaid
erDiagram
    KNOWLEDGE_DOCUMENTS ||--o{ EQUIPMENT_TUTORIALS : sources
    KNOWLEDGE_DOCUMENT_VERSIONS ||--o{ EQUIPMENT_TUTORIALS : pins
    EQUIPMENT_TUTORIALS ||--|{ EQUIPMENT_TUTORIAL_STEPS : contains
    KNOWLEDGE_CHUNKS ||--o| EQUIPMENT_TUTORIAL_STEPS : proves
    EQUIPMENT_TUTORIALS ||--o{ EQUIPMENT_TUTORIAL_SESSIONS : runs
    USERS ||--o{ EQUIPMENT_TUTORIAL_SESSIONS : learns
    EQUIPMENT_TUTORIAL_SESSIONS ||--o{ EQUIPMENT_TUTORIAL_EVENTS : emits
```

`high/critical` 步骤由 CHECK/触发器强制 PPE 非空、停机、LOTO 和确认文案齐全。应用只保存确认令牌的 SHA-256，签发新令牌会覆盖旧摘要。授权、教程状态和文档有效期不是会话快照：每次命令重新查询，条件变化后把会话置为 `invalidated`。事件用于本地学习审计，但当前没有独立 WORM 角色或哈希链，不能等同 M8 治理审计或正式培训资质记录。

## M8.1 企业身份关联与会话撤销

迁移 `0015_enterprise_identity` 为 `users` 增加 `auth_source`、`external_issuer`、`external_subject` 和最近同步时间。局部唯一索引保证外部 `(issuer, subject)` 只能绑定一个用户；CHECK 保证本地账号不携带外部身份字段。`auth_sessions.auth_method` 区分本地和 OIDC 会话。

`oidc_login_states` 短期保存 state 摘要、nonce、PKCE verifier 和过期时间。state 只能原子消费一次；过期记录在新登录开始时清理。角色或 active 更新与该用户全部会话删除处于同一事务，最后活跃管理员保护在用户行锁下执行。

## M8.2–M8.4 治理与交付表

迁移 `0016_m8_governance_completion` 新增 `tenant_ai_budgets`、`model_usage_events`、`reports`、`report_deliveries`、`governance_retention_policies` 和 `governance_audit_events`。用量以 `(run_id, sequence)` 唯一；报告以 `(run_id, version)` 唯一。治理事件保存前序哈希与事件哈希，数据库触发器禁止更新和删除。

报告对象字节不进入数据库；表保存不透明对象键、大小和 SHA-256。保留策略不会级联删除治理证据，实际归档与删除执行器属于 M9。
