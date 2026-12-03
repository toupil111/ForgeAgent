# M7.2 MES / ERP 只读测试系统接入

状态：Completed（本地测试系统验收）

## 背景与范围

M7.1 已让生产、质量和设备查询在普通 Python 业务服务读取数据前强制执行用户的租户、工厂、产线和日期范围，但数据仍来自进程内固定样本。M7.2 建立第一个真实网络边界：Worker 只能按部署配置连接一个本地受控测试系统，从 ERP 读取计划、从 MES 读取生产实绩、质量和设备记录，再映射为现有领域模型。

本切片不连接真实工厂、不提供设备写入、不让管理员或模型提交任意 URL、凭据、SQL 或字段映射。默认继续使用内存演示来源；只有 Worker 显式启用 `test_http` 模式并提供服务端地址与凭据时才发出请求。测试源作为独立 FastAPI 进程和 Compose profile 运行，用于验证网络、认证、超时、字段合同和故障行为，不能当成生产 MES/ERP。

## 验收标准

1. 独立测试源提供只读 ERP 计划、MES 生产实绩、质量和设备端点，使用 Worker 专用令牌认证；没有写接口，健康检查不返回凭据或业务数据。
2. Worker 的来源模式、固定基址、超时和凭据只来自部署环境。API、Vue、Prompt、Tool 参数和数据库配置不能设置目标 URL或凭据；默认 `demo` 模式不发网络请求。
3. 外部适配器只接收 M7.1 已授权的查询对象，请求只包含该租户、日期和获授权工厂/产线。返回行再次按租户、日期和范围校验，测试源越界返回不能进入业务计算。
4. ERP 计划与 MES 实绩按工厂、产线、生产日和班次一一对账后映射为 `ProductionRecord`；重复键、缺计划、缺实绩、非法数值、未知字段和越界行安全失败。质量与设备记录同样经过严格合同映射。
5. 网络、认证、超时、HTTP 状态、损坏 JSON、合同错误和来源对账错误使用受控异常分类；Run、日志、Trace 和用户结果不保存令牌、原始响应正文或完整请求 URL。
6. Tool Step 保存使用的数据源、快照标识、生成时间和记录数；生产分析合并三类来源证据，Excel 展示保存快照中的来源信息，审批恢复不重新查询外部系统。
7. 单元测试覆盖字段映射、授权二次校验、ERP/MES 对账、错误分类、默认无网络和 Tool 证据；Compose 中实际运行测试源与 Worker，完成授权日报和分析，并验证测试源不可用时 Run 受控失败。
8. 同步 README、PRD、架构、ADR、开发计划、目录、API/数据合同、任务清单和开发报告；执行项目质量命令、集成测试、评估、前端构建、镜像与 Compose 验证。

## 实施计划

| 区域 | 文件与依赖 |
| --- | --- |
| 来源合同 | 在 `domain_services/manufacturing/` 增加来源证据与记录批次；生产、质量、设备仓库改为异步只读端口，业务计算仍保持确定性。 |
| HTTP 适配器 | 在 `packages/adapters/manufacturing_http/` 使用现有 `httpx` 实现严格响应模型、范围二次校验、ERP/MES 合并和受控错误；不新增动态 URL 管理。 |
| 测试系统 | 新增独立 `forgeagent_manufacturing_source` FastAPI app、固定测试数据和只读认证端点，并用单独 Compose profile 暴露本机端口。 |
| Worker | 增加 Worker-only 来源配置；按 Run 范围选择内存仓库或 HTTP 仓库。Tool 输出增加来源证据，旧已保存 Step 保持兼容。 |
| 报告 | 从分析 Tool 快照读取来源证据并写入 Excel；不在下载时重新访问 MES/ERP。 |
| 证据 | 添加映射/故障单测、真实 PostgreSQL 回归、测试源 HTTP 契约和 Compose 运行验证；同步正式文档与开发日志。 |

## 依赖、风险与测试

- 依赖 M7.1 的 `ManufacturingDataScope`；适配器不得接收未经授权的日期或产线字符串。
- 外部 I/O 需要异步端口，避免同步 HTTP 阻塞 Worker 事件循环。迁移现有内存仓库和服务调用时必须保留所有 KPI、阈值、审批和报告测试。
- 测试源的数据口径继续采用当前全检演示规则。真实工厂的时区、生产日边界、返工、抽检、单位、主数据和迟到数据必须由业务方确认，不能由本地样本推断。
- 外部请求超时不等于远端已经停止处理；本切片只有 GET，不涉及幂等写入。来源不可用不得自动回退到演示数据，以免把模拟数据伪装成真实结果。
- 执行 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建、wheel、API/Worker/测试源镜像、Compose 配置、真实 HTTP Run 和 `git diff --check`。

## 开发报告

### 实际交付

- 将生产、质量和设备 Repository 统一为异步只读端口，用 `ManufacturingRecordBatch` 同批返回领域记录与来源证据；内存演示仓库继续作为默认实现。
- 新增部署固定的 MES/ERP HTTP 适配器。生产计划与实绩按租户、工厂、产线、生产日和班次对账，质量与设备响应使用严格字段合同；外部行在映射前再次校验 M7.1 授权范围。
- 新增独立 FastAPI 制造测试源和 `test-source` Compose profile，只提供 Bearer Token 保护的 GET 端点。Worker 只有显式选择 `test_http` 时才读取固定地址和凭据，API、Vue、Prompt 与 Tool 参数均不能设置连接信息。
- Tool Step、审批快照和 Excel 保存并展示来源系统、数据集、快照标识、生成时间和记录数；审批恢复与报告下载只读取保存快照，不重新访问来源。
- 来源认证、网络、HTTP、JSON、合同和对账错误映射为受控异常；来源不可用时 Run 失败，不回退到 demo。日志和运行结果不保存令牌、完整 URL、远端正文或请求参数。

### 实际验证

- `make lint`、`make typecheck`、`make test`、`make test-integration` 与 `make eval` 均通过；后端单元测试 220 通过、50 跳过，前端测试 53 通过，PostgreSQL 集成测试 50 通过，M3 评估 4/4、M4.2 评估 5/5。
- 前端生产构建、后端 wheel 构建及包内容检查、Worker 和制造测试源镜像构建均通过；wheel 已包含新增 adapter、domain service 与测试源包。
- Compose 中以 `test_http` 运行真实 HTTP 链路：`生产日报 2026-12-01 A` 完成并保存 `erp / production_plans`、`mes / production_actuals`；`生产分析 2026-12-01 A` 保存 ERP 与 MES 四类证据、进入 `waiting_approval`，批准后完成并生成含四类来源信息的 Excel。
- 停止制造测试源后，新日报 Run 以 `ManufacturingSourceUnavailable` 失败，没有 Tool Step，也没有 demo 来源；随后已恢复测试源，并把 Worker 恢复为默认 `MANUFACTURING_SOURCE_MODE=demo`。
- 验收时发现 API 容器仍为旧镜像，无法读取新增 `data_sources`；重建 API 镜像后，同一已保存分析快照成功生成 7,156 字节 Excel，验证了新旧运行进程的部署顺序和快照读取路径。
- 前端生产构建、`pip wheel --no-deps ./backend`、wheel 包内容检查、`docker compose ... config --quiet` 与 `git diff --check` 最终通过；API、Worker、Web、PostgreSQL、Redis、OpenTelemetry Collector 和制造测试源保持运行且健康，Worker 已恢复默认 `demo` 来源。

### 保留边界

本切片证明本地受控测试系统的网络、认证、映射、授权和失败行为，不代表真实工厂已经接入。正式 MES/ERP 仍需业务方确认字段、时区、生产日、抽检、返工、单位和迟到数据口径，并完成密钥管理、TLS、访问审计及容量验收。任何制造写入或设备控制均不在本适配器范围内。
