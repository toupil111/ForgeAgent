# M2 Excel 分析报告与下载交付

状态：Done（M2 本地模拟下载）

## 背景与目标

M2 已能通过固定 `生产分析 YYYY-MM-DD [产线ID]` 命令生成生产、质量、设备摘要与异常提示。下一步让用户把**已完成且有数据**的分析 Run 下载成 Excel 工作簿，作为本地模拟报告。报表必须使用该 Run 保存的 `manufacturing_daily_analysis` Tool 结果，不能重新查询当前业务数据，以免历史报告与当时回答不一致。

## 交付契约与验收标准

- 下载地址：`GET /runs/{run_id}/report.xlsx`，由现有 Web `/api` 代理访问；返回 Excel MIME、附件文件名和 `.xlsx` 内容。文件名只使用受控日期、产线标识和 Run ID，不从自由文本拼接路径。生成过程不落盘，重复请求按同一 Step 快照生成相同业务数据。
- 只允许 `completed` 且包含已完成 `manufacturing_daily_analysis` Tool Step、`found=true` 的 Run 下载。Run 不存在返回 404；未完成或无数据返回 409；已完成但没有分析 Tool 返回 404。损坏的历史快照不能被当成合法报告。
- 工作簿首张表呈现生产、质量、设备摘要、异常提示、缺陷原因与设备明细。报告含生产日期、产线范围、Run ID、模拟数据和“未审批”标记。数量/分钟为数值单元格，日期为日期单元格，比率为 Excel 百分比数值；缺失来源和零分母明确写“无记录”或“无法计算”，不能写成 0%。
- 固定 A 产线样本下载后与 Tool Step 一致：计划 180、实际 170、质量缺陷 9、设备计划运行 960 / 停机 30 分钟、可用率 96.88%，三条低于阈值提示。可重复下载，解压验证是合法 XLSX；动态文本不得被当作公式执行。
- 前端仅对有数据的已完成分析 Run 显示下载入口；无数据说明无法生成报告。原日报、回声、取消和事件展示保持。
- 同步 PRD、架构、测试策略、README、开发计划、任务清单、开发日志和学习练习；记录真实测试及浏览器验收。

## 文件、依赖与实施计划

1. `backend/packages/domain_services/reporting/excel_report.py` 定义快照校验及工作簿生成。引入 `openpyxl` 运行时依赖，负责类型、单元格布局和样式；不导入 Harness Core、FastAPI 或制造 Agent。测试用 `openpyxl` 重新打开生成的字节流，核对结构、值、格式、缺数和公式注入边界。
2. 在 `backend/apps/api/forgeagent_api/runs.py` 增加下载路由。API 从 `PostgresRunStore.get` 的步骤快照选取**已完成的分析 Tool**，调用报表服务并用附件响应交付；用 API 替身测试状态门槛、无分析 Step、无数据和成功下载。现有数据库表及 Worker 不变。
3. `frontend/src/api/runs.ts` 提供下载 URL；`frontend/src/composables/useRunWorkspace.ts` 判断当前 Run 是否有可下载分析结果；`frontend/src/App.vue` 呈现入口和无数据提示。用前端行为测试核对按钮出现条件与 URL。
4. 完成文档和学习练习后执行 `make lint`、`make typecheck`、`make test`、`make eval`、前端构建、必要的集成测试和容器端到端下载；打开真实 XLSX 核对业务内容，再检查 Diff、提交和推送。

## 风险与约束

- 当前 Run API 没有用户身份与租户隔离，下载仅用于绑定本机地址的学习环境；真实报告访问需在后续阶段加入服务端授权。Excel 标记“未审批”只表明当前未接入审批流，不得暗示自动审批。
- 此切片从历史 Tool Step 即时生成文件，不创建文件表或对象存储。若未来需要签发、审批、撤回、留存版本和审计下载，应设计持久化报告实体与存储适配器。
- 报表只展示既有确定性分析结果，不在工作簿重新计算 KPI 或阈值。Excel 的结构化结果仍以 Python 业务服务和 Run Step 为准。
- 新依赖只用于 `.xlsx` 生成，不升级已有依赖。

## 开发报告

- 任务与范围：从已完成分析 Run 的 Tool Step 快照即时生成 XLSX，并通过 API 和当前单轮页面下载。没有新增数据库表、文件存储或审批状态。
- 修改：`domain_services.reporting.excel_report` 使用 Pydantic 校验历史快照，使用 `openpyxl` 生成一张含业务摘要、异常、缺陷原因和设备明细的工作表。FastAPI 下载路由验证 Run/Step/有数据状态并返回附件。Vue 只在当前已完成且有数据的分析 Run 显示下载入口；无数据时给出解释。新增运行依赖 `openpyxl` 和开发类型桩 `types-openpyxl`。
- 关键决策：工作簿直接呈现保存的数值，不重新查询生产、质量或设备仓库，也不重算业务 KPI。日期、数量、分钟和百分比使用 Excel 原生单元格类型，动态文字强制为字符串，报告写明“模拟数据、未审批”和 Run ID。
- 静态与单元验证：`make lint`、`make typecheck` 通过；`make test` 后端 93 项通过、3 项数据库集成测试按默认配置跳过，前端 9 项通过；`make test-integration` 在 PostgreSQL 上 3 项通过；`npm run build`、Python wheel 构建和 `git diff --check` 通过。wheel 包含新增的 `excel_report.py`。
- 容器与端到端：`docker compose --profile app build api web` 和新版容器启动成功，Web `/api/ready` 返回 200。Run `5714b553-2793-4f88-b7e5-a093444f24c2` 的下载接口返回 Excel MIME、附件文件名与合法 XLSX；工作簿中的实际产量 170、缺陷 9、设备计划 960 / 停机 30 分钟、可用率 96.88% 与 Tool Step 一致。无数据分析 Run `fda3ea9c-a1fd-4842-9700-6ac851165049` 下载返回 409；普通日报 Run `7fe7d69e-5461-4b1c-af5e-51f6370fb67e` 返回 404。
- 浏览器验收：Playwright 在容器页面提交分析 Run `6c9bb615-0603-4206-9b14-f0dfc0cb5b63`，页面显示下载入口；点击后实际下载 `forgeagent-analysis-2026-12-01-A-6c9bb615.xlsx`。对该文件执行 ZIP 检查和 `openpyxl` 读取，Run ID、170、9、0.9688 与页面对应，未发现公式单元格。
- 视觉与未执行项：当前打包的 LibreOfficeDev 转 PDF 会丢失中文；独立八种字体对照文件也出现同样问题，属于此预览环境的限制。XLSX 重新读取时中文完整，尚未在目标 Excel/Numbers 应用中人工检查外观。`make eval` 仍只输出占位提示，没有运行真实模型质量评估。
- 后续：M3 增加审批状态与恢复；M4 扩展报告列表。正式交付前还需服务端授权、租户隔离、文件版本留存和下载审计。
