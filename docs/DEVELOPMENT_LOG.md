# ForgeAgent 开发日志

## 2026-12-03 · M10.2–M10.3 设备教程与安全门槛

- 建立确定性教程状态机：管理员从已批准设备文档固定版本的原文片段编排步骤，用户通过固定命令逐步学习；回答保存版本、片段和正文哈希引用。
- PostgreSQL 与领域模型双重强制高风险步骤的 PPE、停机、LOTO 和确认文案；一次性令牌阻止未确认推进并防旧令牌重放。每次命令持续核验制造授权、教程状态和文档有效期。
- Vue 知识页增加教程管理与学习交互；新增 API、Store、事件审计、前端测试和 6 项离线合同评估。平台没有设备写入能力，用户确认不代表检测到物理现场状态。
- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval` 通过：后端 269 passed / 57 skipped、前端 64 passed、PostgreSQL 57 passed，M10 评估 6/6。
- Alembic `0018` 降级/升级、Wheel、前端构建、Compose 配置与镜像重建通过。真实容器 HTTP 验证发布两步教程、高风险阻断、令牌轮换、旧令牌 409、确认后完成和授权撤销失效；临时租户与对象已清理，残留为 0。

## 2026-11-29

- 建立项目文件架构规划。
- 整理 AI 工程开发素养规范。
- 建立 `AGENTS.md` 作为 AI 协作开发入口。
- 建立分阶段学习路线。
- 当前项目处于本地工程初始化阶段，尚未开始业务代码开发。

## M0 工程骨架

- 建立 FastAPI 健康检查和依赖就绪检查。
- 建立 Vue 3 + TypeScript 开发入口与 API 连接状态页。
- 建立 PostgreSQL、Redis、Alembic 基线、Dockerfile 和 CI 配置。
- 建立后端与前端的基本测试和检查命令。
- 验证后端 Ruff、Mypy、pytest，前端 ESLint、vue-tsc、Vitest、生产构建和 npm audit。
- 在本地执行 Alembic 基线迁移，并验证 Compose 的四个服务和反向代理。
- 验证结果：后端 2 项测试、前端 1 项测试通过；Ruff、Mypy、ESLint、vue-tsc、前端构建通过；`npm audit` 为 0 项漏洞。
- `/health` 和 `/ready` 返回 200，容器版 `http://127.0.0.1:18080/api/ready` 返回 200；桌面与手机视口已检查。
- 发现本机 Postgres.app 使用 `5432`，项目数据库改为 `127.0.0.1:15432`，Redis 使用 `127.0.0.1:16379`。

## 下一步

- 在 M1 实现 Harness Core 的最小可执行闭环。

## 知识沉淀工具链

- 建立六个 ForgeAgent 专属 Skill：项目知识提炼、技术研究、教案生成、博客写作、代码示例验证和教程审核。
- 建立写作流程文档、GitHub 内容 Issue 模板与 PR 审核项。
- 根据 M0 提交 `2ffb91f` 和已有测试记录编写首篇博客草稿；保持草稿状态，待作者审核后发布。
- 验证六个 Skill 的格式；核对草稿引用的提交与源码路径。执行 `make lint`、`make typecheck`、`make test`，均通过（后端 2 项、前端 1 项测试）。

## M1 模拟 Agent 闭环

- 新建 `feature/m1-agent-loop` 分支和 `tasks/M1_AGENT_LOOP.md`，明确范围、验收与风险。
- 实现 `DemoModel → EchoTool → FinalAnswer` 的 Harness Core 执行循环；工具注册、输入 Schema 校验、超时和最大步骤限制由代码处理。
- API 创建和查询 Run、取消任务、按事件 ID 输出 SSE；Worker 从 Redis 获取 Run ID；PostgreSQL 保存 Run、Step 与 Event。
- Alembic 升级到 `0002_runs`。将通用配置放到 `shared_kernel`，Worker 不依赖 API 模块。
- 本地端到端验证：Run `8a891191-b48a-4678-a68c-a918152a42c6` 完成，包含工具和模型两个步骤及 6 条有序事件；Run `0c64bd5e-3f95-45b9-9060-929ced1e8e26` 在 Worker 停止期间取消，重启 Worker 后仍为 `cancelled` 且无 Step。另一次修改后的 Run `6577fcea-3487-493f-948d-c87fb6400bfa` 完成。
- `make lint`、`make typecheck` 通过；`make test` 后端 8 项通过、1 项集成测试按预期跳过，前端 1 项通过；`make test-integration` 在本地 PostgreSQL 上 1 项通过；`make migrate`、`docker compose --profile app config --quiet` 通过。Python wheel 构建成功，包含 M1 新模块。
- `make eval` 目前只输出占位说明，未执行 AI 质量评估；确定性模拟模型不代表真实模型质量。
- 完整容器镜像构建因 Python 依赖下载缓慢而中止，尚未验证容器版 API/Worker；本机 API/Worker 加容器化 PostgreSQL/Redis 已验证。M1 未接入真实 LLM、制造数据、认证、租户、LangGraph 和失败恢复。

## 2026-12-01 · M0/M1 代码注释补充

- 按 `tasks/CODE_COMMENT_PASS.md` 为已实现的 API、Worker、Harness Core、数据适配器、迁移、前端和关键测试补充中文注释，解释职责、执行顺序和限制，没有修改运行逻辑。
- 复核时确认：Run 终态有条件更新保护；Step 和普通事件与取消并发写入时仍需严格顺序保障。已更正相关文档，并登记后续任务。
- `make lint`、`make typecheck` 通过；`make test` 后端 8 项通过、1 项集成测试按条件跳过，前端 1 项通过。`make eval` 仍为占位说明。22 个 Python 文件在去掉文档字符串后语法树无变化，`git diff --check` 通过。

## 2026-12-01 · M1 取消与写入顺序

- 先在 `tasks/M1_CANCEL_WRITE_ORDER.md` 记录目标、范围、风险和验收，再实现 Run 行锁。
- Step 和普通事件写入前在事务中锁定所属 Run 行；取消或完成使用同一行的条件更新，保证数据库提交顺序。
- 新增真实 PostgreSQL 并发测试：取消先持锁时，两个迟到写入等待并在提交后跳过；步骤先提交时，取消事件排在步骤事件之后。
- `make lint`、`make typecheck` 通过；`make test` 后端 8 项通过、3 项集成测试按配置跳过，前端 1 项通过；`make test-integration` 3 项通过。`make eval` 仍只输出占位说明，未执行模型质量评估。

## 2026-12-01 · M1 完整容器链路验收

- 按 `tasks/M1_COMPOSE_VALIDATION.md` 构建 API、Worker、Web 镜像；Python 依赖安装约 50 秒，Web 构建成功且 npm audit 为 0 项漏洞。
- 完整 Compose 的 PostgreSQL、Redis、API、Worker、Web 均运行；前三项健康检查通过。容器 API 与 Web 代理提供 M1 Run 接口。
- 临时停止本机 Worker 后，经容器 API 创建 Run `fc11f0eb-3520-41bf-975e-28a93ebf41b1`；由容器 Worker 完成，记录 2 个步骤和 6 条 SSE 事件。随后恢复本机 Worker。
- 此次仅补验 M1 部署链路，没有新增模型质量评估；`make eval` 仍是占位命令。本机与容器 Worker 现共用队列，后续验证新版本时需隔离消费者。
- `make lint`、`make typecheck` 通过；`make test` 后端 8 项通过、3 项集成测试按配置跳过，前端 1 项通过。此次文档更新没有重复执行 `make test-integration`；`git diff --check` 通过。

## 2026-12-01 · M2 模拟生产数据与日报 KPI 核心

- 按 `tasks/M2_PRODUCTION_KPI.md` 先定义演示字段、公式、零分母与无数据口径，再实现不可变班次记录、只读查询端口、内存模拟仓库、KPI 纯函数和日报服务。
- A 产线 2026-12-01 的两班次样本合计计划 180、实际 170、合格 161、停机 30 分钟；服务返回达成率 94.44%、一次合格率 94.71%。业务服务不导入 Harness Core；此切片完成时尚未接入 Agent Tool，后续同日的 Tool 任务已接入。
- `make lint`、`make typecheck` 通过；`make test` 后端 23 项通过、3 项集成测试按配置跳过，前端 1 项通过。后端 wheel 构建成功并确认 6 个新增业务文件入包；本地 editable 安装启用正常构建隔离后成功。
- 本次未重复运行 `make test-integration`，因为没有修改数据库或现有执行链路；`make eval` 仍为占位提示，未执行模型质量评估。

## 2026-12-01 · M2 基础 Agent 交互页

- 按 `tasks/M2_RUN_WORKSPACE.md` 提前实现基础单轮交互页，展示 Run 的输入、状态、回答、步骤、事件和取消；API 契约及 SSE 生命周期分别封装，前端不计算业务 KPI。
- Nginx `/api/` 代理关闭响应缓冲。Vite 与完整 Compose 容器页面均经真实浏览器提交请求，最终各显示 `completed`、2 个步骤与 6 条事件；桌面和 390px 手机布局已查看。
- `make lint`、`make typecheck`、`make test`、`npm run build` 均通过；后端 23 项测试通过、3 项数据库集成测试按条件跳过，前端 7 项通过。`make eval` 仍是占位提示，没有真实模型质量评估。此次未重复运行 PostgreSQL 集成测试。

## 2026-12-01 · M2 生产日报只读 Tool

- 按 `tasks/M2_PRODUCTION_TOOL.md` 将独立的 `DailyReportService` 通过 Worker 装配层注册为只读 Tool；固定命令 `生产日报 YYYY-MM-DD [产线ID]` 触发查询，普通输入保持 `echo`。Harness Core 没有导入制造业务代码。
- `make lint`、`make typecheck` 通过；`make test` 后端 33 项通过、3 项集成测试按配置跳过，前端 7 项通过；`make test-integration` 在 PostgreSQL 上 3 项通过。`make eval` 仍只输出占位说明。
- 重建 API、Worker、Web 镜像并启动完整 Compose。停止旧版本机 Worker 后，经容器页面提交 A 产线日报，运行完成并记录 Tool/Model 两步、6 条事件；Tool 结果与页面回答均为计划 180、实际 170、一次合格 161、停机 30、达成率 94.44%、一次合格率 94.71%。无数据、普通输入和无效日期路径也通过容器 API 核对。

## 2026-12-01 · M2 质量、设备与异常分析

- 先按 `tasks/M2_OPERATIONAL_ANALYSIS.md` 明确质量全检、设备累计分钟、演示阈值、数据缺口和数量对账口径，再实现质量与设备只读服务及 `OperationalAnalysisService`。Worker 新增 `manufacturing_daily_analysis` Tool；`生产分析 YYYY-MM-DD [产线ID]` 固定命令在现有页面展示三类摘要和异常提示，原日报与回声路径保持。
- `make lint`、`make typecheck`、`npm run build` 通过；`make test` 后端 79 项通过、3 项集成测试按默认配置跳过，前端 7 项通过；真实 PostgreSQL 上 `make test-integration` 3 项通过。Python wheel 已包含两个新业务包和分析模块；`make eval` 仍只输出占位提示，未运行 AI 质量评估。
- 重建 Worker 与 Web 容器并临时停止旧版机 Worker。通过 Web API 代理执行 A 产线分析 Run `e2066909-1075-4558-8293-91008abb6122`：生产实际 170、质量检验 170 / 一次合格 161 / 缺陷 9、设备计划 960 / 停机 30 / 可用率 96.88%，触发三项偏低提示；Run 保存 2 个步骤和 6 条 SSE 事件。无数据日期与原日报命令也各完成一条 Run。
- Playwright 在容器页面提交分析 Run `c330e788-5538-4815-99cb-ccb3e1591fe9`，页面显示完整回答、2 个步骤和 6 条事件。本机 Worker 已按新代码恢复运行。真实工厂阈值、抽检对账、Excel 报告、授权和模型评估继续后续任务。

## 2026-12-01 · M2 Excel 报告下载

- 按 `tasks/M2_EXCEL_REPORT.md` 实现报告交付：FastAPI 只允许已完成且有分析 Tool Step、至少一个业务来源有数据的 Run 下载；报表服务从 PostgreSQL 中保存的 Tool 结果快照生成 XLSX，不重新查询当前制造数据。工作簿保留日期、Run ID、业务数值、异常、缺陷和设备明细，标记“模拟数据、未审批”。
- `make lint`、`make typecheck`、`npm run build`、wheel 构建通过；`make test` 后端 93 项通过、3 项集成测试按默认配置跳过，前端 9 项通过；`make test-integration` 在 PostgreSQL 上 3 项通过。`make eval` 仍是占位提示，没有运行真实模型评估。
- 重建 API 与 Web 容器后，通过 Web 代理对新分析 Run `5714b553-2793-4f88-b7e5-a093444f24c2` 下载文件，核对其实际产量 170、缺陷 9、设备计划 960 / 停机 30 分钟、可用率 96.88% 与保存的 Tool Step 一致。无数据分析返回 409，普通日报 Run 返回 404。
- Playwright 从页面提交 Run `6c9bb615-0603-4206-9b14-f0dfc0cb5b63`，完成后显示“下载 Excel 报告”；点击后实际获得 XLSX，ZIP 与 `openpyxl` 读取通过，内容和 Run ID 正确。当前打包的 LibreOfficeDev PDF 预览会丢中文，同环境的独立字体对照文件也如此；XLSX 重新读取的中文值完整，尚未在 Excel/Numbers 人工检查外观。

## 2026-12-01 · M3 LangGraph 本地演示审批与恢复

- 按 `tasks/M3_APPROVAL_WORKFLOW.md` 先研究 LangGraph 的 `interrupt`、`Command(resume=...)` 和 PostgreSQL Saver，再实现纯审批图。Harness Agent Loop 保留工具执行权；只有实际分析结果有数据时才保存草稿并暂停，普通日报、回声和无数据分析沿用直接完成路径。
- `0003_approval_workflow` 迁移增加审批记录、审批状态与 Worker 租约。审批决定和取消由 PostgreSQL 事务串行化；Worker 以图 Checkpoint、租约、心跳、恢复扫描和同 Run 的 advisory lock 补偿崩溃窗口。前端在当前单轮页面展示待审批草稿、批准和拒绝；Excel 批准标记取自服务端审批记录。
- `make lint`、`make typecheck`、`npm run build` 和 `git diff --check` 通过；`make test` 后端 102 项通过、14 项集成测试按默认设置跳过，前端 13 项通过；`make test-integration` 在真实 PostgreSQL 上 14 项通过。`make eval` 的 4 个确定性黄金样本通过，真实模型质量尚未评估。
- 本机 API/Worker 的批准、拒绝、取消、无数据和 Excel 门槛均经过端到端核对。重建 Compose 镜像后，容器 Run `b51cabd7-c622-4baa-9295-aa52ada11c58` 从待审批经批准到完成，下载 XLSX 的 Run ID 与批准标记正确。Playwright 在桌面页面批准 Run `b72a3682-4e83-4652-bd5f-2b2d8331abf0` 并实际下载，在 390px 手机视口拒绝另一 Run，页面无横向溢出。详细数值、事件数和限制见 M3 任务报告。
- 按 M3 学习练习又执行了一次容器跨 Worker 重启：Run `49a84d21-6b43-4f90-8307-2166fa53c179` 在待审批时停止 Worker，API 保存批准决定并留在 `queued`，重启 Worker 后恢复原 Checkpoint 到 `completed`，Step 数保持 2。

## 2026-12-01 · M4.1 持久会话工作台

- 按 `tasks/M4_SESSION_WORKSPACE.md` 建立 Session、单调轮次、客户端幂等键、会话行锁和一个活动 Run 的数据库约束；API 先提交 Run 与首事件再投递 Redis，旧独立 Run 仍可按 ID 查询。新增历史事件分页接口，Vue 工作台支持会话与旧轮次、刷新恢复、审批及 Excel 下载。页面明确说明历史没有进入模拟模型。
- 前端独立复核并修复了事件历史与 SSE 交接的终态缺口、旧轮分页刷新丢失、切换会话迟到响应和幂等键生命周期问题。代码测试覆盖这些竞态；真实浏览器又核对审批阻塞、批准续轮、切换与刷新、旧轮下载和 390px 手机布局。
- `make migrate` 升级到 `0004_sessions`；`make lint` 首次发现 2 处 Python 格式差异，修复后通过。`make typecheck` 通过；`make test` 为后端 106 项通过、19 项集成测试按默认配置跳过，前端 23 项通过；真实 PostgreSQL 上 `make test-integration` 19 项通过；`make eval` 的 4 个确定性演示样本通过；前端生产构建和完整 Compose 重建通过。
- 真实容器 API 会话 `c08b4ea5-e6a6-47ae-bc97-e92e97773058` 的第一轮完成并保存 6 条事件；同键重试取回原 Run，改写输入返回 409；第二轮“那昨天呢？”使用 `echo`，证实本轮没有上下文记忆。浏览器会话 `86221c1e-501b-4d5a-94da-3cbf9b5dda6a` 的分析 Run 经本地审批完成，Excel 实际下载并核对批准标记；详细 Run ID、步骤、事件数和限制见任务报告。尚无正式用户、租户、真实模型或报告留存。

## 2026-12-01 · 首批 GitHub 工程课程

- 按 `tasks/WIKI_COURSE_V1.md` 在 `academy/wiki/` 写成 M0–M4.1 五课，另有目录入口、首页、课程地图和侧栏源文件。每课从问题、源码证据、可运行实验到自检答案，明确历史实现提交与当前 M4.1 实验环境。
- 文档提交 `4c67725`、GitHub 阅读适配提交 `bc4ba2b` 已推送到 `codex/course-wiki-v1`。当前私有仓库方案不开放独立 Wiki，因此在 GitHub 仓库的 Markdown 页面直接阅读；默认分支尚未包含课程。
- 9 个页面的 42 个相对链接、53 个源码/文档链接和 9 个固定提交链接经本地检查均可解析；已登录浏览器实际打开远端首页、课程地图、第 00 课与其固定提交源码。20 个 Bash 代码块通过语法复核，`git diff --check` 通过。本轮未重复执行应用质量命令，课程引用的运行证据见各阶段报告；M4.2 和后续视图仍待开发。

## 2026-12-01 · M4 工作台完成

- 按 `tasks/M4_COMPLETION.md` 完成 M4.2 Context Builder 与全局审批、报告、只读配置视图。模型端口显式接收带来源的受限会话历史；规则模型仅对精确“那昨天呢？”使用最近可用的固定命令。运营列表从现有数据库状态和 Tool 快照查询，报告下载与审批决定仍由服务端执行门槛检查。
- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建及完整 Compose 重建通过：后端 116 项单元/契约测试、23 项 PostgreSQL 集成测试、前端 29 项测试；M3 4 条与 M4.2 5 条确定性样本均通过。这些样本不衡量真实 LLM 质量。
- 容器两轮 Run 证实追问选中前一天的日报 Tool 并记录来源；有数据的分析 Run 在批准前下载返回 409，批准后进入报告列表并下载到含批准标记的 Excel。浏览器审批页实际批准新 Run，列表与报告页同步呈现服务端结果；配置/报告在 390px 无横向溢出。详细 Run ID、字节数与剩余边界见 M4 收尾报告。

## 2026-12-01 · 完整 M4 GitHub 工程课程

- 在 M0–M4.1 首批五课上增加 Context Builder 与运营工作台两课，更新课程首页、地图、目录、学习路径和阶段说明。每课都提供问题、固定提交源码证据、可复现实验、预期结果和自检答案；实现基线为 `6c5a8cc`，课程内容提交为 `a689556`。
- 对照源码、模拟数据、测试与 M4 开发报告复核两课；本轮 `make lint`、`make typecheck`、`make test`、`make eval` 通过，后端 116 项、前端 29 项测试通过，23 项 PostgreSQL 集成测试在默认命令中按配置跳过。课程 61 个相对链接、69 个固定提交源码链接和 31 段 Bash 代码块检查无错误。
- 课程已推送到 `codex/m4-workspace-completion`，已登录 GitHub 浏览器实际打开首页、第 05/06 课及固定提交源码。私有仓库的独立 Wiki 不可用，因此以仓库内 Markdown 页面作为直接阅读入口；默认 `main` 尚无课程入口。详见 `tasks/WIKI_COURSE_M4.md`。

## 2026-12-01 · M5.1 Run 审计基础

- 按 `tasks/M5_AUDIT_FOUNDATION.md` 先定义最小审计事实、事务边界和本地演示限制，再新增审批决定与报告生成的 Run 审计。审批决定与 Run、Approval、SSE 同事务写入；报告只记录响应前生成的文件大小和 SHA-256。工作台按 Run 倒序分页展示，下载后可刷新。
- `make migrate` 升级到 `0005_audit_events`；`make lint`、`make typecheck`、`npm run build` 和 `git diff --check` 通过。`make test` 后端 119 通过、27 个数据库测试按默认配置跳过，前端 32 通过；`make test-integration` 在真实 PostgreSQL 上 27/27 通过。`make eval` 的 M3/M4.2 固定规则样本分别 4/4、5/5 通过，不代表真实模型质量。
- 完整 Compose 重建后，容器 Run `d7dbb539-53c2-488e-9ddd-86a0ebec98e3` 经待审批、批准、完成，两次 HTTP 下载的字节数和摘要与各自审计记录匹配；同决定重试不重复记录。Playwright 打开容器页面，在 390px 视口核对审计显示与无横向溢出；浏览器下载第三份 XLSX 后刷新面板，最新审计记录与实际文件 6,844 字节及摘要一致。
- 新增 [M5.1 动手练习](learning/m5_audit_foundation_lab.md)，让学习者预测三阶段审计数量、验证幂等与文件摘要。实现提交为 `74c8b39`。正式身份、租户权限、不可变留存和客户端送达证明均尚未建立。

## 2026-12-01 · 架构与技术专题首篇

- 用户将写作目标明确为技术架构文章，按知识点解释设计与原理，不按 M 阶段做实验课程。本轮只写[Agent Loop 与 Harness 的可控执行](../academy/wiki/Knowledge-01-Agent-Loop-and-Harness.md)，并用[源码证据笔记](knowledge/agent_loop_harness_evidence.md)对照实现提交。GitHub 目录首页先展示技术文章，旧七篇作为可选动手实验保留原路径。
- 文章讲解 Model 决策与真实工具执行的边界、Registry 参数校验、Run/Step/Event、Redis 与 PostgreSQL 的职责，以及取消、租约和只读工具恢复。事实审阅修正了审批草稿与图中断的时序、Model 端口没有工具 Schema、模型调用尚无通用超时等细节。
- 写作时定向运行 Agent Loop/制造 Tool 单测 19 项和真实 PostgreSQL RunStore 集成测试 3 项，均通过；两段代码摘录、导航链接和固定提交源码路径已核对。内容提交 `49ba23f` 已推送到 `codex/architecture-knowledge-series`；已登录的 GitHub 浏览器核对首页入口和文章正文可以直接阅读。本轮文档改动未重跑全仓应用检查。详见 [任务报告](../tasks/TECHNICAL_ARTICLE_01.md)。

## 2026-12-02 · M5.2 本地身份与租户边界

- 按 [M5.2 任务](../tasks/M5_IDENTITY_TENANCY.md)实现本地账户、Cookie 会话、CSRF、四种角色及 Session/Run 归属；API 对会话、Run、审批、报告、审计、事件和运营列表实施租户范围。旧匿名记录不自动认领。前端登录、退出、账号切换和下载 401 会清理旧数据。
- `make migrate`、`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建与完整 Compose 启动均通过。后端 123 项单元测试、32 项 PostgreSQL 集成测试、前端 47 项测试通过；固定规则评估为 M3 4/4 和 M4.2 5/5。容器 `/ready` 为 200，匿名身份/业务读取为 401；Playwright 在桌面与 390px 手机视口核对登录页。
- [身份与租户动手练习](learning/m5_identity_tenancy_lab.md)给出状态码预测、数据库边界和前端清理的验证路径。固定制造数据仍共用，内部存储保留 legacy NULL 归属能力；企业身份源、登录限流、细粒度数据授权和不可变审计留存未完成。
- M5.2 实现提交为 `bb9fbe9`，任务分支为 `codex/m5-identity-tenancy`。

## 2026-12-02 · 技术写作方法研究

- 本地作者曾整理外部公开文章的表达方法作为写作研究；该研究资料不属于公开代码发布内容，具体技术事实仍以源码、测试和 ADR 为准。

## 2026-12-02 · M5.3 OpenTelemetry 运行链路基础

- 按 [M5.3 任务](../tasks/M5_OBSERVABILITY_FOUNDATION.md)将 API 创建、入队、审批决定和 Worker 每次领取接入手动 Trace。新 Run 在数据库创建事务保存服务端起始 Trace；Worker 用独立根跨度及 Span Link 关联初次执行、步骤重放和审批恢复，模型与工具执行为子跨度。旧 Run 没有起点时仍可按 Run ID 追踪。
- API 和 Worker 增加白名单结构化日志及可选 OTLP HTTP 导出，Compose 增加本地 Collector profile。Compose Run `56100ae1-9d74-4d91-8195-410fc130ca84` 的起始 Trace ID 为 `4cfbc9ac02f4abbadb077537fc60fee4`；Collector 实际收到 API 创建/入队、Worker 初次执行至待审批、批准恢复至完成、Model/Tool 子跨度和起点 Span Link。Collector 停止时 Run `14e2b04a-dde0-48df-b6a1-32e0dc0fe84f` 仍完成；Redis 消息丢失后 Run `65c7824a-91c5-41d9-987c-e83cfa8b8834` 经扫描补投完成。
- 联调发现 Uvicorn 原始 URL 日志及 FastAPI `0.165.0` 默认遥测的 `url.query` 采集，已改为白名单 JSON 日志和项目 HTTP 跨度。会话 Run `fe181c1a-ac61-4ccb-8f3b-fb5c152b5db3` 与独立 Run `fc237168-d09f-4b46-8225-96916b2988bb` 均未采用客户端自报的 `111…` Trace ID 作为起点。最终新版容器的 `/health?canary=m5-final-query-canary-8f2d` 返回 200；API 日志与 Collector 均没有该标记，Collector 没有 `url.query` 属性。会话 Run `ab27266e-a5de-4249-b3cd-7f015d4d0ed2` 的两次 Worker 尝试都 Link 到服务端起点 `04b8a564eef4b51a21d3261211c693b5`。
- `make migrate` 已应用 `0007_run_trace_origin`；`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建和 `git diff --check` 已通过。后端单元/契约测试 130 项、真实 PostgreSQL 集成测试 32 项、前端测试 47 项；固定规则样本为 M3 4/4 与 M4.2 5/5。这些评估不代表真实模型质量。
- [M5.3 动手练习](learning/m5_observability_lab.md)引导读者从一个 Run ID 追踪 HTTP、创建起点、Worker 两次尝试和审批恢复，并对照事件、审计与 Trace 的不同职责。课程中的 Compose `--wait` 命令、HTTP 200、`SERVER` 跨度、公开查询 canary、5 项定向单测和 3 项租户集成测试已核对；教学审阅通过，状态为 `reviewed`。
- M5.3 实现提交为 `f61b204`，任务分支为 `codex/m5-observability`。

## 2026-12-02 · M5.4 模型适配器开发启动

- 依据 [M5.4 任务](../tasks/M5_MODEL_ADAPTER.md)开始可替换 Model Adapter 切片，沿用 M4.2 的 Model 端口、M5.2 身份范围和 M5.3 Run 追踪。默认规则模型保留；DeepSeek Responses 需显式启用，密钥仅由 Worker 环境读取。接口、无状态历史和并行工具调用边界见[研究笔记](research/m5_model_adapter.md)。
- 离线契约测试与独立的真实模型评估入口将在本切片记录；`make eval` 继续只代表固定规则回归。实际命令、结果及在线验证状态以任务开发报告为准，本条记录不预先声称验证通过。
- 已完成 Worker 专用配置、DeepSeek Responses HTTP 适配、受控工具 Schema、`call_id` 持久与重放，以及 4 条待人工审阅的模拟制造评估样本。`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、样本离线校验、Compose 配置和 Worker 镜像构建均通过；后端单元/契约 156 项、真实 PostgreSQL 集成 32 项、前端 47 项通过，固定规则评估为 4/4 与 5/5。完整结果见[开发报告](../tasks/M5_MODEL_ADAPTER.md)。
- 本地未配置轮换后的 DeepSeek 密钥，`make eval-model` 按预期退出，未进行真实模型调用。M5.4 代码已实现，在线供应商契约与质量基线仍待实测和人工审核；不将离线模拟结果称为真实模型效果。
- M5.4 实现提交为 `65e4370`，分支为 `codex/m5-model-adapter`；真实模型验收完成前，任务清单继续标记为未完成。

## 2026-12-02 · M5.5 Run 模型选择与固定

- 按 [M5.5 任务](../tasks/M5_RUN_MODEL_BINDING.md)将模型提供方、名称和 Prompt 版本与 Run 和首事件原子保存。工作台默认选择本地规则模型，只有用户明确选择部署允许的 DeepSeek 模型才创建外部绑定；界面在提交前说明本轮输入、所选历史与工具结果的发送范围，并显示历史 Run 原绑定。
- 数据库迁移 `0008_run_model_binding` 加入合法组合约束和不可变触发器；旧空三元组按规则模型读取。会话同键重试先比较原绑定，配置变化仍返回原 Run；新建已停用模型返回 422。Worker 按保存绑定装配模型，领取和恢复扫描都过滤可执行模型，Redis 仍只传 Run ID。
- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建、Compose 配置和 `git diff --check` 通过。后端 161 项单元/契约测试、真实 PostgreSQL 36 项集成测试、前端 51 项测试通过；固定规则评估为 M3 4/4 与 M4.2 5/5。数据库当前版本为 `0008_run_model_binding`。
- 完整 Compose 重建 API、Worker、Web 后，临时租户规则 Run 经排队、待审批、批准恢复到完成，数据库三元组保持 `demo/manufacturing-demo/demo-rules-v1`，Step 数为 2；临时记录已清理。模型选项默认只含 `demo`。这只验证规则路径；M5.4 的真实 DeepSeek 在线工具回传与质量基线仍待验收，未来 Prompt 版本升级还需旧绑定兼容策略。

## 2026-12-02 · M5.6 制造回答工具证据门槛本地验收

- 按 [M5.6 任务](../tasks/M5_MANUFACTURING_EVIDENCE.md)为外部模型的明确日报、分析命令和现有精确追问增加最终回答策略：核对本轮已完成 Tool 的类型、日期、产线和结果结构，从快照生成业务文字；首次完成、已保存 Model Step 重放和批准恢复都要检查。固定分析命令只接受一份分析 Tool 结果，固定日报命令拒绝夹带分析 Tool 结果，确保审批草稿与 Excel 不分叉。规则演示与普通非制造输入沿用原路径。
- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建通过；后端单元/契约测试 183 项、PostgreSQL 集成测试 36 项、前端 51 项通过；固定规则评估 M3 4/4、M4.2 5/5。Compose 重建 Worker 后，临时规则分析 Run 经队列到待审批，批准后恢复完成，两条 Step 保持不变，并从保存快照生成 Excel；临时记录已清理。
- 离线假外部模型验证了无证据、错工具/范围、损坏快照、多份分析结果、日报夹带分析结果和已保存答案重放；真实 DeepSeek 在线契约及质量基线仍待 M5.4 独立验收。

## 2026-12-02 · M6–M9 路线图拆分

- 按既有 M2 五份任务和 M4 三个工作包补齐切片编号，保留任务文件原名；M0–M5 共 17 个切片，其中 16 个已完成或完成本地验收，M5.4 的真实模型在线验收仍待完成。
- 在 [开发计划](DEVELOPMENT_PLAN.md#里程碑与交付切片计数)中新增 M6 可配置平台 3 项、M7 制造数据与知识库 4 项、M8 企业治理 4 项、M9 生产运行准备 2 项，并同步 [任务清单](../tasks/TODO.md)及 `AGENTS.md` 当前阶段说明。合计 M0–M9 十个阶段、30 个交付切片；M6–M9 的 13 项仍属范围规划，具体验收在启动各切片时定义。
- 本次仅修改规划文档，按文档 Diff 和计数核对验收；没有执行应用测试，也不把未来规划写成已实现功能。

## 2026-12-02 · M6.1 Agent 与 Prompt 版本配置本地验收

- 按 [M6.1 任务](../tasks/M6_AGENT_PROMPT_VERSIONS.md)新增租户内 Agent、不可变 Prompt 和可发布 Agent 版本，Run 固定版本引用，Worker 读取对应指令。停用后的旧 Run 仍可恢复；管理员管理 API 已接入，页面留给 M6.3。
- `make migrate`、`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建及 Compose 配置通过。后端普通测试 189 项通过、默认跳过 41 项集成测试；真实 PostgreSQL 41 项通过；前端 51 项通过；规则评估 4/4 与 5/5。完整结果见任务开发报告。
- 首次集成测试发现新 CHECK 对部分 NULL 组合求值为 `UNKNOWN` 并放行非法记录；补齐非空条件、重新迁移后回归通过。真实 DeepSeek 在线质量和 Prompt 评估仍待 M5.4；本轮未发送真实供应商请求。

## 2026-12-02 · M6.2 Tool 注册与只读适配器配置本地验收

- 按 [M6.2 任务](../tasks/M6_TOOL_ADAPTERS.md)将 Tool 配置限定为服务端三个已实现的只读适配器，设计租户内不可变 Tool 版本、Agent 草稿的工具集合绑定和按 Run 固定版本装配 Registry。参数 Schema 来自实际 Pydantic 合同，配置只允许受限超时；不引入任意执行代码、URL 或密钥。
- 新建 Run 需要校验绑定的 Tool 版本仍已发布；旧 Run 继续按原 Agent 版本恢复。迁移前 Agent 版本明确标为 `legacy`，保留三个内置工具。管理入口先用认证 API，管理页面留给 M6.3。制造模拟数据仍跨租户共用，数据范围授权留给 M7.1。
- `make migrate` 升级 PostgreSQL 到 `0010_tool_versions`；`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval` 及前端构建通过。后端普通测试 196 项、真实 PostgreSQL 集成测试 45 项、前端测试 51 项通过；规则评估 M3 4/4、M4.2 5/5。wheel 构建确认新增模块被打包；容器 API/Worker 已启动，临时租户的配置版 `echo` Run 完成，停用后新 Run 返回 422。完整结果与测试数据干扰修正见[任务开发报告](../tasks/M6_TOOL_ADAPTERS.md#开发报告)。

## 2026-12-02 · M6.3 Workflow、Policy 与管理界面本地验收

- 按 [M6.3 任务](../tasks/M6_WORKFLOW_POLICY_ADMIN.md)把代码编译的 LangGraph 审批图与两档服务端审批 Policy 纳入租户不可变版本，并固定到 Agent 版本。新 Run 重验发布状态，旧 Run 与审批恢复使用原固定版本；标准 Policy 允许 `approver/admin`，严格 Policy 只允许 `admin`。
- 新增治理配置 API、发布/停用/绑定审计与 Vue 管理员配置控制室。配置只接受白名单合同快照，不执行任意 Python、SQL、图节点、URL 或自定义权限表达式；非管理员继续看到只读目录。
- `make migrate`、`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建、Compose 配置与 `git diff --check` 通过。后端普通测试 199 项、真实 PostgreSQL 集成测试 47 项、前端 53 项通过；固定规则评估为 M3 4/4 与 M4.2 5/5。
- Compose 中 PostgreSQL、Redis、API、Worker、Web 保持运行。Playwright 在真实管理员页面完成 Agent/Prompt/Tool/Workflow/Policy 的组合与发布，核对发布后禁用态、停用入口、配置审计和 390px 单列布局；临时账号及 Agent 数据已精确清理。完整后端镜像重建因外部依赖下载过慢中止，最终源码通过既有 editable 镜像同步并重启完成运行态验收，不把该中止记录为构建通过。
- 当前只提供一个编译 Workflow 和两档审批 Policy；M7.1 下一步建立制造数据合同与工厂/产线范围授权。真实 DeepSeek 在线质量仍待 M5.4 独立验收。

## 2026-12-03 · M7.1 制造数据合同与范围授权本地验收

- 按 [M7.1 任务](../tasks/M7_MANUFACTURING_DATA_SCOPE.md)建立租户工厂、产线和用户逐产线有效日期。管理员可在租户内读取目录、查询和原子替换授权；新用户默认没有制造数据权限，Prompt、模型、Tool 配置均不能扩大业务数据范围。
- Worker 按 Run 保存的 `tenant_id` 与 `created_by` 加载授权，生产、质量和设备服务在查询前统一校验。未指定产线只计算当日获授权子集；越权产线或日期返回 `ManufacturingAccessDenied`。Tool Step 和 Excel 保存实际工厂/产线范围。
- 开发中发现 `PostgresRunStore.get()` 未恢复 `created_by`，会使有归属 Run 错走历史演示兼容；补回字段并用真实 Worker 路径验证：A 产线授权可完成 A 日报，B 日报明确失败。
- 数据库已升级到 `0012_manufacturing_data_scope`。`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建、Compose 配置和 Diff 检查通过；后端普通测试 204 项、真实 PostgreSQL 集成测试 50 项、前端测试 53 项通过，固定规则评估为 M3 4/4、M4.2 5/5。
- API/Worker 标准镜像已构建并滚动重启，API 健康、Worker 就绪，OpenAPI 暴露 3 个制造范围端点。服务保持运行。M7.2 才接入 MES/ERP 只读测试系统；M5.4 真实 DeepSeek 在线质量仍未验收。

## 2026-12-03 · M7.2 MES / ERP 只读测试系统本地验收

- 按 [M7.2 任务](../tasks/M7_MES_ERP_READONLY.md)把生产、质量和设备 Repository 改为异步只读端口，增加部署固定的严格 HTTP 适配器和独立 FastAPI 制造测试源。ERP 计划与 MES 实绩按业务键对账，所有外部行在领域映射前再次校验租户、工厂、产线和日期范围；连接地址及凭据仅由 Worker 环境读取。
- Tool Step、审批快照和 Excel 保存来源系统、数据集、快照标识、时间及记录数。Compose `test_http` 链路中，日报保存 ERP 计划和 MES 实绩，生产分析保存 ERP 与 MES 生产、质量、设备四类证据；分析进入待审批，批准恢复后从原快照生成含四类来源的 Excel，没有重新访问来源。
- 停止制造测试源后，新日报 Run 以 `ManufacturingSourceUnavailable` 失败，没有 Tool Step 或 demo 数据；来源恢复后 Worker 已切回默认 `MANUFACTURING_SOURCE_MODE=demo`。测试源继续运行用于本地合同检查，但默认业务路径不会访问它。
- 最终质量门禁通过：后端普通测试 220 项通过、50 项跳过，真实 PostgreSQL 集成测试 50 项通过，前端 53 项通过，固定规则评估 M3 4/4、M4.2 5/5；前端生产构建、wheel 包内容、Compose 配置与 Diff 检查通过，API、Worker、Web、PostgreSQL、Redis、Collector 和测试源保持运行。
- 验收首次下载 Excel 返回 500，原因是 API 仍运行旧镜像而 Worker 已写入含 `data_sources` 的新快照；重建 API 后，同一已保存快照成功生成报告。这是部署版本不同步，不是快照数据损坏，也说明滚动发布时应先保证读取方兼容新字段。
- 本切片仅证明本地受控测试系统，不代表真实工厂接入。真实 MES/ERP 的字段、时区、生产日、抽检、返工、单位、迟到数据、密钥管理、TLS 与访问审计仍需单独验收；设备写入和控制继续禁止。

## 2026-12-03 · M7.3 租户知识文档导入本地验收

- 按 [M7.3 任务](../tasks/M7_KNOWLEDGE_IMPORT.md)实现租户文档、不可变版本、随机对象键、解析租约和可追溯片段。独立 knowledge-worker 不复用 Agent Run Worker；文本确定性解析，PDF/Office 只调用部署固定的 MinerU V1 Tasks 服务。
- 上传 API 强制文件名、类型、20 MiB 上限、角色、CSRF 与租户范围；Worker 读取原件后复核 SHA-256。MinerU 客户端校验同源上传/结果 URL、逐文件状态、响应字段、ZIP 路径和输出上限，不把远端正文、凭据或完整 URL 写入用户错误。
- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建、wheel、三个应用镜像、Compose 配置和 Diff 检查通过。后端普通测试 233 项通过、53 项集成按默认配置跳过；真实 PostgreSQL 53 项通过；前端 55 项通过。
- Compose Markdown 在一次尝试后以 `utf8_text_v1` 完成并生成 3 个片段；默认关闭 MinerU 时 PDF 以 `MinerUNotConfigured` 失败，重试后尝试数为 2。首次联调发现 Compose 空 URL 使 Pydantic 配置失败，已归一化为空值并用回归测试修复。
- 本轮没有运行真实 MinerU 模型，因此不宣称 OCR、表格或版面质量通过。M7.4 下一步建立检索、引用和回答评估；文档 ACL、恶意文件扫描和正式对象存储仍待后续治理。

## 2026-12-03 · M7.4 租户知识检索与引用本地验收

- 按 [M7.4 任务](../tasks/M7_KNOWLEDGE_RETRIEVAL.md)增加有界 PostgreSQL 候选读取、确定性词法排序、租户搜索 API、Vue 引用视图和只读 `knowledge_search` Tool。每份文档只读取最近的完成版本；更新的失败或解析中版本不会遮蔽旧完成版本。
- 固定 `知识查询` 命令的交付文字从保存 Tool 快照生成。外部模型路径和 Step 重放都校验 query、唯一快照、引用顺序、字符范围和正文哈希，模型自写事实不能替代证据；无匹配时明确拒答。
- 数据库升级至 `0014_knowledge_search_tool`。`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建、wheel、镜像、Compose 配置和 Diff 检查通过；后端普通测试 245 项通过、真实 PostgreSQL 集成 53 项通过、前端 57 项通过，M7.4 黄金样本 3/3。
- Compose 搜索返回 3 条本租户引用；规则 Run `653346ad-9d86-4388-b92b-ccfbacfbad7d` 保存 `knowledge_search` Step 并完成含 `[K1]`–`[K3]` 的引用回答。当前只证明词法基线和证据边界，不宣称语义 RAG、真实 MinerU 或在线模型质量通过；文档级 ACL 仍待后续设计。

## 2026-12-03 · M8.1 企业身份与账号生命周期本地验收

- 按 [M8.1 任务](../tasks/M8_ENTERPRISE_IDENTITY.md)增加部署固定的 OIDC Authorization Code + PKCE、一次性 state、稳定外部身份绑定、JIT 用户和组白名单角色映射。外部身份只证明主体；租户、制造范围、知识权限、Tool、Policy 和审批继续由 ForgeAgent 服务端执行。
- 管理员可在本租户查看账号、修改角色、启停并撤销会话；邮箱碰撞拒绝自动账号关联，数据库事务保护最后一名活跃管理员。默认 `IDENTITY_MODE=local` 保持原登录行为，真实 IdP、SCIM 和单点注销尚未验收。
- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建、本项目 wheel、Compose 配置、API/Web 镜像和 Diff 检查通过。后端普通测试 258 项通过、真实 PostgreSQL 54 项通过、前端 59 项通过；规则评估为 M3 4/4、M4.2 5/5、M7.4 3/3。
- 浏览器使用临时管理员完成登录和账号页只读验收，确认账号来源、状态、角色与停用入口；退出后已精确删除临时账号，未修改真实管理员。Web 镜像构建还修复了混合 npm registry 导致 npm 10 残缺安装的问题。
- 用户新增的设备文档和操机教程问答已正式规划为 M10.1–M10.3，要求设备型号/资产授权、版本引用、多步教程状态和高风险安全门槛；平台始终不直接控制设备或修改参数。

## 2026-12-03 · M8.2–M8.4 企业治理与交付物本地验收

- 供应商真实 Token 按 Run Step 幂等进入租户月度账本；规则模型不估算 Token。预算在外部调用前检查，未知价格保持空值；Langfuse v3 是不含业务正文、失败不影响 Run 的可选镜像。
- Excel 首次合格下载签发不可变 Report v1，保存对象键、摘要、大小、审批、来源 Step 和签发身份；后续复用原字节，交付时重新授权并校验摘要。
- 治理事件按租户串行写入 SHA-256 链，数据库触发器拒绝更新和删除，API 重算哈希与前后链接。管理员页面支持预算、保留期、legal hold、链状态和 CSV 导出。
- 本地单元测试与 M8 PostgreSQL 集成测试通过；真实 DeepSeek、Langfuse 和生产对象存储仍未在线验收。下一项为 M9.1 部署与入口安全。

## 2026-12-03 · M9 生产运行准备本地验收

- M9.1 增加 Redis 原子登录限流、成功清除、故障关闭、生产配置失败启动、Trusted Host、HTTPS redirect 和数据库/OIDC/DeepSeek/MES/MinerU/Langfuse 的 `*_FILE` 密钥读取。生产参考拓扑只暴露 TLS Web 入口；本地一次性证书验证了 HTTPS、HSTS 和 HTTP 308，不冒充 CA 证书验收。
- M9.2 增加 PostgreSQL 与知识/报告对象备份、摘要清单、一次性隔离恢复、Worker/Redis/PostgreSQL 故障演练、只读容量探针和证据型发布门禁。实际备份的数据库 dump 为 211,491 字节；恢复验证 36 张表和 80 条 Run 后删除隔离库。故障 Run 在 Redis 消息丢失后由 PostgreSQL 扫描完成，数据库暂停/恢复时 `/ready` 为 503/200。
- 本机容量基线 100/100 成功，p50/p95/p99 为 55.829/140.856/145.772 ms；只用于同机回归，不是生产容量承诺。发布门禁使用真实 deployment、restore、recovery、capacity JSON 通过。
- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建、Wheel、Compose 配置和镜像构建通过：后端普通测试 264 项、PostgreSQL 集成 55 项、前端 60 项，规则评估 4/4、5/5、3/3。真实公网入口、云备份、正式告警和外部供应商仍待部署环境验收。

## 2026-12-03 · M10.1 设备知识模型与文档归属

- 按 [M10 任务](../tasks/M10_EQUIPMENT_TUTOR_QA.md)新增租户设备资产和设备文档元数据。资产绑定制造产线；文档保存厂商、型号、类型、类别、语言、业务版本、有效期和批准状态，并以复合外键阻止跨租户或错产线关系。
- 设备知识采用“上传解析不等于发布”：管理员显式批准后，只有当前有效且 Run 创建者仍有对应产线授权的文档可进入 API 与 `knowledge_search` Tool。批准后的文档禁止追加或重试版本，修订需新建草稿重新批准。普通 M7 文档保持原行为。
- Vue 知识页增加资产登记、设备文档表单、状态/有效期展示和批准入口；非管理员不显示设备管理控件。M10.2 操机教程和 M10.3 高风险学习门槛没有提前实现，系统仍不能控制设备。
- 全量验证通过：后端 264 个单测、56 个 PostgreSQL 集成测试，前端 62 个测试；Ruff、Mypy、ESLint、TypeScript、三组 12 个确定性评估、Wheel、迁移 `0017`、Compose 配置和四个应用镜像重建均通过。
- Compose 实测设备 Markdown 由独立 Worker 解析完成：发布前 0 命中，发布后授权用户 1 命中；无授权 Viewer 检索和资产均为 0、详情 404；批准后追加版本返回 409。临时账号、文档、资产、对象与两个验收租户已清理，复核残留租户为 0。真实 MinerU、外部模型和真实设备系统仍未验收。
