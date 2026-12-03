# ForgeAgent

ForgeAgent 是面向生产制造场景的企业级智能生产运营 Agent 平台。平台采用自研 Harness Core 管理 Agent Loop、Tool Registry、Context、Policy、Event 和运行记录，使用 LangGraph 管理显式工作流、Checkpoint、Interrupt 和恢复。

M1 已有可运行的后端 Agent 演示链路：模拟模型调用注册工具，Worker 执行并保存 Run、Step 和事件。M2 加入生产、质量、设备分析及 Excel，M3 加入本地演示审批和故障恢复。M4 工作台保存会话和每轮 Run，提供全局审批、报告与只读能力目录。M4.2 的 Context Builder 为模型提供有界的同会话历史；默认规则模型只支持一个明确的跨轮追问。M5.2 加入本地登录、角色与租户范围，M5.3 加入 OpenTelemetry 运行链路。M5.4 接入显式启用的 DeepSeek 适配器；M5.5 允许工作台为新 Run 明确选择已部署的模型，并保存该选择。M5.6 为外部模型的固定制造命令增加工具证据门槛。M6.1 增加租户内 Agent 与 Prompt 版本，M6.2 固定只读 Tool 集合，M6.3 加入 Workflow、Policy、配置审计和管理员配置控制室。M7.1 增加制造数据授权，M7.2 增加部署固定的 MES/ERP 只读测试来源，M7.3 增加租户知识文档与独立解析 Worker，M7.4 增加有界词法检索和引用证据门槛。M10 增加设备资产与文档治理、证据绑定的分步骤教程，以及代码强制的高风险确认门槛。默认不向外部模型发送数据，默认制造来源仍为进程内 demo，默认 MinerU 关闭。

M8.1 增加可选企业 OIDC 与账号生命周期管理。默认 `IDENTITY_MODE=local` 不改变本地开发登录；`hybrid` 或 `oidc` 需要部署者配置 discovery、client、回调、目标租户和组白名单。管理员“账号”页可改变角色或停用用户，操作会撤销目标用户全部会话。当前只完成协议替身验收，尚未连接真实企业 IdP，也不包含 SCIM。

M8.2–M8.4 增加真实供应商 Token 的本地权威账本、调用前月度预算、可选 Langfuse v3 镜像、不可变版本报告、交付证据、租户哈希审计链和保留策略。管理员可在“治理”页检查预算与链状态。规则模型不产生 Token；真实 DeepSeek/Langfuse 在线链路仍未验收。接口见[治理 API](docs/api/GOVERNANCE.md)与[持久报告 API](docs/api/REPORTS.md)。

M9 增加 Redis 登录限流、生产配置失败关闭、文件密钥、TLS/Compose 部署边界、数据库与对象备份、隔离恢复、队列故障恢复、容量基线和证据型发布门禁。这些能力已在本地容器环境验收，但不等于公网证书、云备份、正式告警或生产容量通过；运维入口见[部署手册](docs/operations/DEPLOYMENT.md)与[备份恢复手册](docs/operations/BACKUP_RESTORE.md)。

M2 的业务服务提供模拟班次数据查询、确定性日报 KPI，以及质量、设备和异常分析，代码位于 `backend/packages/domain_services/`。Worker 将业务服务注册为只读 Tool，页面可用固定命令触发日报或分析演示。演示阈值见 [PRD](docs/PRD.md)；这些固定命令都不是任意自然语言查询或真实工厂数据。

## 本地启动

需要 Python 3.11+、Node.js 20.19+、npm 和 Docker Desktop。项目根目录依次执行：

```bash
cp .env.example .env
make install
make compose-up
make migrate
./.venv/bin/python -m platform_services.identity.bootstrap
```

最后一条命令需要交互式终端：按提示输入租户、管理员邮箱及密码，密码不会出现在命令参数中。另开三个终端执行 `make api`、`make worker` 和 `make web`。打开 `http://127.0.0.1:5173` 登录后创建会话，输入固定演示命令，可查看每轮执行、审批、历史事件及结果。`http://127.0.0.1:8000/health` 返回进程状态，`/ready` 检查 PostgreSQL 和 Redis，`/docs` 展示 API 文档。项目容器使用本地 `15432` 和 `16379` 端口，以免与已有数据库服务冲突。

执行 `make lint`、`make typecheck`、`make test` 检查代码，`make eval` 核对确定性演示链路的黄金样本。数据库运行并完成迁移后，可用 `make test-integration` 验证会话并发、审批事务和故障恢复。也可以运行 `make compose-app` 在容器内启动完整应用，访问 `http://127.0.0.1:18080`；容器 API 文档位于 `http://127.0.0.1:18000/docs`。若只使用容器，迁移后可在交互式终端执行 `docker compose --profile app exec api python -m platform_services.identity.bootstrap` 创建管理员。本机与容器 Worker 共用 Redis 队列，验证某一版本时需确保其他 Worker 不会抢走任务。`make compose-down` 停止容器，保留本地数据卷。Docker Desktop 未运行时可先启动 API 与前端，此时 `/health` 可用，`/ready` 会返回 503。

## 演示 Run 与生产日报

API 提供 `POST /runs`、`GET /runs/{id}`、`POST /runs/{id}/cancel` 和 `GET /runs/{id}/events`。M5.2 起业务 API 需要登录 Cookie；创建和取消还需要 `X-CSRF-Token`。最直接的验收方式是在浏览器登录后使用工作台，HTTP 协议见[本地身份 API](docs/api/AUTH.md)。

普通输入使用 `echo` 工具，只回传输入文字。要查询固定模拟数据，在页面输入 `生产日报 2026-12-01 A`；省略 `A` 会汇总当日所有模拟产线。A 产线示例应显示计划 180、实际 170、一次合格 161、停机 30 分钟、达成率 94.44% 和一次合格率 94.71%。输入 `生产日报 2026-12-02 A` 会提示没有生产记录，而不会返回全零日报。

质量、设备与异常分析的演示命令为 `生产分析 2026-12-01 A`。按固定样本，A 产线质量检验 170 件、一次合格 161 件、缺陷 9 件；设备计划运行 960 分钟、停机 30 分钟、可用率 96.88%。本地演示阈值会提示产量达成率、质量一次合格率和设备可用率偏低。输入 `生产分析 2026-12-02 A` 应说明没有匹配记录；详细口径见 [任务记录](tasks/M2_OPERATIONAL_ANALYSIS.md)。这组规则只用于本地学习，真实业务阈值需要工厂确认。

Excel 下载切片按 [M2 报告任务](tasks/M2_EXCEL_REPORT.md) 实现。M3 中，有数据的 `生产分析` Run 会先显示分析草稿并进入 `waiting_approval`；在当前页面选择“本地演示批准”后，Worker 恢复流程，Run 到 `completed` 才显示“下载 Excel 报告”。也可用完整 Run ID 调用 `GET /runs/{id}/report.xlsx`（容器页面经 `/api/runs/{id}/report.xlsx`）。文件使用该 Run 保存的工具结果快照，批准后的文件标有“本地演示审批已通过”；旧 M2 历史 Run 没有审批记录，仍标“未审批”。拒绝后为 `rejected`，不开放下载；无数据 Run 不生成报告，普通 `生产日报` Run 也没有这份分析报告。下载不创建持久报告实体。

审批 API 使用 `POST /runs/{id}/approval`，JSON 为 `{"decision":"approved"}` 或 `{"decision":"rejected"}`；`GET /runs/{id}` 返回审批状态、草稿和步骤。相同决定重试可读取已有结果，相反决定或取消后的决定返回 409。LangGraph 在 PostgreSQL 保存中断点，Worker 通过数据库租约和恢复扫描处理进程退出后的待执行 Run。详见 [M3 任务](tasks/M3_APPROVAL_WORKFLOW.md)与 [学习练习](docs/learning/m3_approval_workflow_lab.md)。

## M4.1 持久会话

页面可以创建和切换会话；每次提交都是会话中的一条新 Run。刷新后会恢复最近选中的会话，并可选择旧轮次查看已保存的状态、步骤、事件和符合条件的 Excel 下载。等待审批或运行中的会话暂不能提交下一轮；批准、拒绝、取消或执行结束后可继续。

会话 API 包含 `POST /sessions`、`GET /sessions`、`GET /sessions/{id}`、`GET /sessions/{id}/runs` 和 `POST /sessions/{id}/runs`。创建轮次时传入本次输入与客户端 UUID；网络重试须复用同一 UUID 和输入，以免重复创建任务。`GET /sessions` 和 `GET /sessions/{id}/runs` 分别使用 `cursor` 与 `before_turn` 翻页；历史事件使用 `after_id`。旧的独立 `POST /runs` 路径继续可用，但不会出现在会话列表。M4.1 仅保存并展示历史；M4.2 在此基础上才选择受限的已完成历史传给模型接口。

M5.2 已加入本地身份和租户授权；迁移前匿名记录不会自动归入新租户，对登录用户不可见。页面显示的审核者来自当前登录账号，但仍非企业身份或正式主管认证。可按 [M4.1 学习练习](docs/learning/m4_session_workspace_lab.md)观察会话顺序和事件恢复，练习中的匿名 Curl 命令须按当前身份协议补充 Cookie 和 CSRF。

## M4.2 上下文与运营视图

会话 Run 的 Context Builder 只读取同一会话中已完成的较早轮次，最多选择 4 轮、合计 1600 个字符；Tool 和模型 Step 记录引用的来源 Run ID 与预算信息。当前规则模型只在本轮输入恰好为 `那昨天呢？`、且最近一条可用历史为固定日报或分析命令时，查询该命令前一天的同一产线。其他自由表达仍按原有固定命令或 `echo` 处理；独立 Run 没有会话上下文。此规则演示上下文传递和来源追踪，不代表真实 LLM 的跨轮理解。实现与验收见 [M4.2 任务](tasks/M4_CONTEXT_BUILDER.md)。

页面顶部可切换“审批”“报告”“配置”：审批页按服务端状态筛选并在决定前重新读取 Run；报告页只列出已完成、快照有效且可下载的生产分析 Run。普通用户的配置页仍只读展示运行能力；管理员在相同入口进入版本配置控制室。审批和报告 API 使用 `next_cursor` 翻页；配置写入后页面重新读取服务端状态。正式企业身份、持久报告和不可变审计仍属后续治理范围。

## M5.1 Run 审计基础

首次批准或拒绝时，服务端在保存决定的同一事务写入 `approval_decided` 审计记录；相同决定重试不会重复写入。符合门槛的 Excel 在生成后、返回前写入 `report_generated`，记录字节数与 SHA-256；审计写入失败时下载返回 503。工作台选中的 Run 可查看、刷新和分页加载这些记录，也可使用 `GET /runs/{id}/audit?limit=30` 查询。旧 Run 不补造历史审计。此处的 `report_generated` 只说明服务端生成并准备返回文件，不证明浏览器收到；M5.2 已让新操作记录当前用户 ID 并按租户查询，但仍无不可变审计留存。实现范围见 [M5.1 任务](tasks/M5_AUDIT_FOUNDATION.md)。

## M5.2 本地身份与租户授权

工作台需登录后使用，顶部展示当前租户和角色。`viewer` 可读，`operator` 可创建及取消，`approver` 可审批，`admin` 兼有全部操作。服务端按可信 Cookie 会话限定会话、Run、审批、报告、审计与事件；不同租户及历史无归属对象不可见。登出、失效会话或切换账号会清空旧工作台。M7.1 起制造业务查询还会按 Run 创建者的工厂、产线和日期授权校验；新用户默认没有制造数据权限。企业 SSO、真实 MES/ERP 数据与生产级治理尚未完成。任务和验证见 [M5.2 记录](tasks/M5_IDENTITY_TENANCY.md)与 [M7.1 记录](tasks/M7_MANUFACTURING_DATA_SCOPE.md)。

## M5.3 本地运行追踪

API 创建的新 Run 保存服务端 Trace 起点；Worker 每次执行与恢复各建一个跨度，用 Span Link 关联同一 Run。默认没有外部导出端点，业务仍可运行。要在完整 Compose 中观察跨度，先完成迁移和本地账号初始化，再从项目根目录执行：

```bash
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://otel-collector:4318/v1/traces docker compose --profile app --profile observability up -d --build
docker compose logs --tail=100 otel-collector
```

Collector 的 OTLP HTTP 接收端口只映射到本机 `127.0.0.1:14318`；若在主机上分别运行 `make api` 和 `make worker`，将两进程的 `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` 设为 `http://127.0.0.1:14318/v1/traces`。本地 Collector 将跨度打印到容器日志用于教学核对，不应输入真实生产内容。跨度与结构化日志只记录允许的标识、状态、工具名与错误类型；固定规则模型尚无真实 Token、成本或 Langfuse 观测。详见 [M5.3 任务](tasks/M5_OBSERVABILITY_FOUNDATION.md)和 [研究笔记](docs/research/m5_otel_run_tracing.md)。

## M5.4 可选 DeepSeek 模型适配器

Worker 默认使用 `MODEL_PROVIDER=demo`，按固定命令运行，不调用外部模型。要在**仅含模拟制造数据**的本地环境试用 DeepSeek，在未提交的根目录 `.env` 中设置 `MODEL_PROVIDER=deepseek`、`MODEL_NAME=deepseek-flash`、`MODEL_TIMEOUT_SECONDS=20`，并从安全保存的位置填入 `DEEPSEEK_API_KEY`。`deepseek-v4-pro` 也是允许的模型名，但供应商[公告](https://api-docs.deepseek.com/news/news260910/)说明它目前可能暂时路由到 Flash，不能仅按名称判断推理能力。容器版变更配置后从项目根目录运行 `docker compose --profile app up -d --build --force-recreate api worker`，使两个进程看到相同的可用模型。Compose 只向 API 传提供方和模型名；密钥只进入 Worker，由专用 `ModelSettings` 读取。

明确选择外部模型的 Run 会把本轮输入、Context Builder 选中的历史和已完成 Tool Observation 发送给 DeepSeek。Model 只能提出一个已注册的只读 Tool Call 或最终回答；Registry 仍在本地校验工具名和参数，制造 KPI、审批与租户授权仍由服务端代码处理。当前工作台只有文本输入路径，没有图片接入；Run 的选择在创建后固定，不会在执行中自动切换。固定制造命令的回答规则见下文 M5.6；其他外部模型回答仍需单独核查事实。

`make eval` 继续验证规则演示的固定样本。`./.venv/bin/python evals/run_m5_model.py --validate` 只检查新样本集格式，不请求模型；`make eval-model` 是需显式配置 DeepSeek 密钥的在线评估，会把模拟样本发给供应商并在忽略 Git 的 `evals/reports/` 保存供人工阅读的结果。在线检查只有实际运行后才能记录通过率；它不代表真实生产数据可用。设计与验收见 [M5.4 任务](tasks/M5_MODEL_ADAPTER.md)和 [接口研究](docs/research/m5_model_adapter.md)。

## M5.5 新 Run 的模型选择

登录后，工作台从 `GET /runs/model-options` 读取可用选项；`demo` 始终存在并默认选中。只有部署配置启用的一个 DeepSeek 模型会成为外部选项。选择它时页面提示：本轮输入、所选会话历史和工具结果将发送给外部模型。创建独立 Run 的请求为 `{"prompt":"生产日报 2026-12-01 A","model":"demo"}`；创建会话轮次还需 `client_turn_id`。省略 `model` 仍是 `demo`。请求不接受密钥、自定义端点或任意模型名；未启用的模型返回 422。

`POST /runs`、`POST /sessions/{id}/runs`、`GET /runs/{id}` 和会话轮次列表显示 `model_provider`、`model_name`、`prompt_version`。三个字段与 Run 和首事件同事务保存，之后不能修改。Worker 只领取当前配置能执行的 Run；重试、租约接管和审批恢复都沿用保存的绑定。切换部署模型不会改写旧 Run，暂时没有匹配 Worker 的外部 Run 会留在数据库等待匹配的 Worker 恢复扫描。会话同键重试复用原输入和模型选择；同键换模型返回 409。迁移前未保存模型字段的 Run 解释为本地规则演示，不会因后来启用 DeepSeek 而外发。

配置接口只说明 API 当前允许创建的模型，不能证明 Worker、供应商网络和密钥都可用。M5.4 的在线真实 DeepSeek 契约与质量仍需单独验收。设计、迁移及测试范围见 [M5.5 任务](tasks/M5_RUN_MODEL_BINDING.md)。

## M5.6 固定制造命令的工具证据

外部模型处理 `生产日报 YYYY-MM-DD [产线]`、`生产分析 YYYY-MM-DD [产线]`，或在有明确历史命令的会话里处理精确的 `那昨天呢？` 时，最终回答必须有本轮已完成、工具类型及日期和产线都匹配的制造 Tool 结果。缺少匹配结果、工具结果损坏或模型直接编写业务数字时，Run 不会把未核实文本作为成功回答；有匹配结果时，由服务端从该 Tool 快照确定性生成日报或分析文字。审批草稿和 Excel 继续使用保存的分析快照。

这项检查仅覆盖上述可明确解析的命令。自由文本制造问题、真实 DeepSeek 在线行为以及真实工厂数据权限仍需分别验收；规则演示模型和普通非制造输入沿用现有路径。实现与验收见 [M5.6 任务](tasks/M5_MANUFACTURING_EVIDENCE.md)。

## M6.1 Agent 与 Prompt 版本

管理员登录后可通过 `/docs` 查看 `agent-configs` API：先创建 Agent，再创建 `demo_rules`（正文为空）或 `system` Prompt 版本，然后创建 Agent 草稿版本并发布。API 写操作需要登录 Cookie 和 `X-CSRF-Token`；包含 Prompt 正文的详情只对本租户管理员开放。管理页面计划在 M6.3 实现。

创建独立 Run 或会话轮次时，可在原有请求中增加 `agent_version_id`，同时保留 `model` 选择。只有已发布、属于当前租户且模型匹配当前部署的版本能用于新 Run。响应和 Run 详情展示固定的版本 ID 与 `prompt_version`；停用后，新请求被拒绝，原 Run 的重试与审批恢复继续读取保存的版本。未传版本 ID 时仍使用内置规则模型。具体协议、数据库约束与验证见 [M6.1 任务](tasks/M6_AGENT_PROMPT_VERSIONS.md)。

## M6.2 只读 Tool 版本

管理员可在 `/docs` 的 `tool-configs` 接口查看三个内置只读适配器，创建、发布和停用本租户的 Tool 版本，并在 Agent 草稿版本中选择已发布的工具版本。Agent 详情显示每个版本的固定工具集合。工具参数 Schema 由代码生成，配置只允许设置受限超时；发布后的 Agent 工具绑定不可更改。新 Run 校验工具版本仍已发布，旧 Run 的执行和审批恢复沿用创建时固定的集合。历史 Agent 版本与无版本 Run 继续使用原内置三个工具。

管理员配置控制室已在 M6.3 接入；普通用户的 `/operations/catalog` 仍展示内置能力参考。具体请求格式与状态码见 [Tool 配置 API](docs/api/TOOL_CONFIGS.md)。配置只能限制租户内哪些 Agent 版本可选用工具，当前固定制造模拟数据仍是各租户共用，真实数据范围授权计划在 M7.1 实现。

## M6.3 Workflow、Policy 与配置控制室

管理员打开 `#/catalog` 可创建和发布受控 Workflow、Policy、Tool、Prompt 与 Agent 版本，并在 Agent 草稿固定绑定。Workflow/Policy 只能来自服务端编译目录：制造分析仍使用现有 LangGraph 审批图，Policy 只能选择标准审批角色或更严格的仅管理员审批。发布后绑定不可修改；停用阻止新 Run，旧 Run 和待审批 Run 仍按固定版本恢复。非管理员继续看到只读运行目录。

配置发布、停用和 Agent 治理绑定写入当前租户的最小配置审计；其中不保存 Prompt 正文、密钥或业务数据。它不是合规不可变审计。协议见 [Workflow 与 Policy 配置 API](docs/api/GOVERNANCE_CONFIGS.md)，设计与验证见 [M6.3 任务](tasks/M6_WORKFLOW_POLICY_ADMIN.md)。

## M7.1 制造数据范围

管理员可在 `/docs` 使用 `manufacturing-access` API 查看本租户 DEMO 工厂、A/B 产线和用户，并为用户原子替换逐产线有效日期。新用户默认没有制造权限；现有本地用户在 `0012` 升级时获得 2026 年 A/B 演示授权。用户可通过 `GET /manufacturing/access/me` 查看自己的范围。

Worker 按 Run 创建用户加载授权。`生产日报 2026-12-01 A` 只有在 A 产线和日期有效时才执行；未指定产线只汇总当日已授权子集，未授权请求不会伪装成无数据。Tool 快照与 Excel 记录实际产线范围。协议见 [制造数据范围 API](docs/api/MANUFACTURING_ACCESS.md)，设计和验证见 [M7.1 任务](tasks/M7_MANUFACTURING_DATA_SCOPE.md)。这仍是模拟数据，未连接 MES/ERP。

## M7.2 MES / ERP 只读测试来源

默认 `MANUFACTURING_SOURCE_MODE=demo`，Worker 不发制造数据网络请求。M7.2 增加独立本地测试源和严格 HTTP 适配器：ERP 返回生产计划，MES 返回实绩、质量和设备记录；适配器在 M7.1 授权后请求，并对返回行再次核对范围和业务键。来源故障不会降级成演示数据。

本地网络链路可用以下方式显式启动；令牌默认值只用于本机 Compose：

```bash
MANUFACTURING_SOURCE_MODE=test_http docker compose --profile app --profile test-source up -d manufacturing-source worker
curl -fsS http://127.0.0.1:18090/health
```

恢复默认演示来源：

```bash
MANUFACTURING_SOURCE_MODE=demo docker compose --profile app up -d --no-deps worker
```

Tool Step 和 Excel 会显示来源系统、数据集、快照标识、时间与记录数。测试源没有写接口，不代表真实工厂接入。字段和错误合同见 [MES / ERP 测试来源](docs/api/MANUFACTURING_SOURCE.md)，实现计划与证据见 [M7.2 任务](tasks/M7_MES_ERP_READONLY.md)。

## M7.3 知识文档导入与 MinerU 解析

登录后可在顶部“知识”页面创建租户文档、上传新版本、查看解析状态和片段。`.txt`、`.md`、`.markdown` 由独立知识 Worker 本地解析；PDF 和 Office 需要部署者显式配置固定 MinerU 服务。默认 `MINERU_MODE=disabled`，因此复杂文档会显示 `MinerUNotConfigured`，不会伪装成功。上传上限为 20 MiB，原件使用随机对象键，数据库与 API 不暴露主机绝对路径。

Compose 启动应用时会同时启动 `knowledge-worker`，API 与它共享 `forgeagent-knowledge` 命名卷。修改本切片代码后可执行：

```bash
docker compose --profile app up -d --build api web knowledge-worker
```

知识页可对当前租户每份文档最近完成版本进行词法检索，显示 `[K1]`、版本、片段位置、正文与哈希。工作台固定命令 `知识查询 安全停机步骤` 会调用只读 Tool；无匹配时拒绝推测，有匹配时从保存快照生成引用答案。该能力是确定性词法基线，不是向量或语义 RAG。接口见 [知识文档 API](docs/api/KNOWLEDGE_DOCUMENTS.md)，设计见 [M7.4 任务](tasks/M7_KNOWLEDGE_RETRIEVAL.md)。真实 MinerU 和外部模型质量仍需分别验收。

M10 在同一知识页增加管理员设备资产登记、设备文档发布和教程编排。教程步骤正文只能来自已批准文档固定版本的原始片段，用户通过 `设备教程 <资产编码> <问题>`、`下一步`、`重复`、`为什么`、`返回上一步` 学习。高风险步骤必须声明 PPE、停机和 LOTO，并使用页面签发的一次性令牌完成自我确认后才能推进；授权收紧、文档过期或教程退役会立即使活跃会话失效。该确认不证明 ForgeAgent 检测过现场状态，不授予操作资质，系统也不会控制设备。

## 文档入口

- [架构与技术专题：知识点 01 Agent Loop 与 Harness](academy/wiki/Knowledge-01-Agent-Loop-and-Harness.md)（按技术问题讲设计、源码和取舍）
- [旧版 M0–M4 动手实验](academy/wiki/Course-Map.md)（按历史分支复现，作为可选练习）
- [AI 工程开发素养规范](AI_ENGINEERING_PRACTICES.md)
- [AI 开发指令](AGENTS.md)
- [实现文件架构](docs/PROJECT_STRUCTURE.md)
- [学习路线](docs/LEARNING_PATH.md)
- [开发日志](docs/DEVELOPMENT_LOG.md)
- [M1 学习练习](docs/learning/m1_agent_loop_lab.md)
- [M1 容器链路练习](docs/learning/m1_compose_lab.md)
- [M2 生产日报 KPI 练习](docs/learning/m2_production_kpi_lab.md)
- [M2 基础交互页练习](docs/learning/m2_run_workspace_lab.md)
- [M2 生产日报 Tool 练习](docs/learning/m2_production_tool_lab.md)
- [M2 质量、设备与异常分析练习](docs/learning/m2_operational_analysis_lab.md)
- [M2 Excel 报告下载练习](docs/learning/m2_excel_report_lab.md)
- [M3 审批、Checkpoint 与恢复练习](docs/learning/m3_approval_workflow_lab.md)
- [M3 LangGraph 接口研究](docs/research/m3_langgraph_interrupt_checkpoint.md)
- [M4.1 会话与幂等练习](docs/learning/m4_session_workspace_lab.md)
- [M5.1 审计证据练习](docs/learning/m5_audit_foundation_lab.md)
- [M5.2 本地身份 API](docs/api/AUTH.md)
- [M5.2 身份与租户练习](docs/learning/m5_identity_tenancy_lab.md)
- [M5.3 OpenTelemetry 运行追踪](tasks/M5_OBSERVABILITY_FOUNDATION.md)
- [M5.3 Trace 与 Span Link 动手练习](docs/learning/m5_observability_lab.md)
- [M5.4 模型适配器任务与验收](tasks/M5_MODEL_ADAPTER.md)
- [M5.4 DeepSeek Responses 接口研究](docs/research/m5_model_adapter.md)
- [M5.5 Run 模型选择与固定](tasks/M5_RUN_MODEL_BINDING.md)
- [M5.6 制造回答的工具证据门槛](tasks/M5_MANUFACTURING_EVIDENCE.md)
- [M6.1 Agent 与 Prompt 版本配置](tasks/M6_AGENT_PROMPT_VERSIONS.md)
- [M6.2 Tool 注册与只读适配器配置](tasks/M6_TOOL_ADAPTERS.md)
- [M6.2 Tool 配置 API](docs/api/TOOL_CONFIGS.md)
- [M6.3 Workflow、Policy 与管理界面](tasks/M6_WORKFLOW_POLICY_ADMIN.md)
- [M6.3 Governance 配置 API](docs/api/GOVERNANCE_CONFIGS.md)
- [M7.1 制造数据合同与范围授权](tasks/M7_MANUFACTURING_DATA_SCOPE.md)
- [M7.1 制造数据范围 API](docs/api/MANUFACTURING_ACCESS.md)
- [M7.2 MES / ERP 只读测试接入](tasks/M7_MES_ERP_READONLY.md)
- [M7.2 制造测试来源合同](docs/api/MANUFACTURING_SOURCE.md)
- [M7.3 知识文档导入与 MinerU 解析](tasks/M7_KNOWLEDGE_IMPORT.md)
- [M7.3 知识文档 API](docs/api/KNOWLEDGE_DOCUMENTS.md)
- [M7.3 MinerU 集成研究](docs/research/m7_mineru_integration.md)
- [M7.4 知识检索、引用与评估](tasks/M7_KNOWLEDGE_RETRIEVAL.md)
- [M8.1 企业身份与账号生命周期](tasks/M8_ENTERPRISE_IDENTITY.md)
- [M9.1 部署与入口安全](tasks/M9_DEPLOYMENT_SECURITY.md)
- [M9.2 恢复与容量验收](tasks/M9_RECOVERY_CAPACITY.md)
- [部署与入口安全手册](docs/operations/DEPLOYMENT.md)
- [备份恢复手册](docs/operations/BACKUP_RESTORE.md)
- [容量基线说明](docs/operations/CAPACITY_BASELINE.md)
- [发布与回滚手册](docs/operations/RELEASE_ROLLBACK.md)
- [M10 设备文档与操机教程问答](tasks/M10_EQUIPMENT_TUTOR_QA.md)
- [M0 技术博客草稿](blog/drafts/m0-engineering-baseline.md)
- [变更记录](CHANGELOG.md)

## 开源许可与安全报告

ForgeAgent 使用 [Apache License 2.0](LICENSE) 发布。参与贡献前请阅读
[贡献指南](CONTRIBUTING.md)。发现安全问题时不要创建公开 Issue，请按照
[安全政策](SECURITY.md)使用 GitHub Private Vulnerability Reporting 私下报告。

## 项目原则

- 业务服务与 Agent Runtime 分离。
- 确定性计算和权限判断交给代码。
- Workflow 显式管理状态、审批和恢复。
- 每项修改都有任务来源、Git 记录和验证结果。
- Agent 输出需要运行观测和质量评估。
