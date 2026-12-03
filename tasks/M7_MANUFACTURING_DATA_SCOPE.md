# M7.1 制造数据合同与范围授权

状态：本地验收完成

## 背景与范围

M2 的生产、质量和设备样本目前由 Worker 全局装配，M5.2 只隔离了账号、会话和 Run，M6 的 Tool 版本范围也不等于业务数据行级权限。M7.1 在接入 MES/ERP 前建立制造数据的租户、工厂、产线和有效日期合同，让每次制造查询由普通 Python 业务服务执行确定性授权。

本切片仍使用本地模拟数据，不连接真实工厂系统。工厂和产线目录由服务端建立；管理员只能给本租户用户分配本租户产线与日期区间。Prompt、模型参数、浏览器状态和 Tool 配置都不能扩大范围。

## 验收标准

1. PostgreSQL 保存租户工厂、产线与用户数据授权；外键和约束拒绝跨租户用户/产线、非法日期区间、重复授权及工厂归属错误。
2. 管理员可读取本租户制造目录与用户授权，原子替换某个本租户用户的产线和日期范围；普通用户可读取自己的有效范围，但不能修改或读取其他租户。
3. Worker 按 Run 保存的 `tenant_id` 和 `created_by` 加载授权。生产、质量和设备业务服务在每次查询时校验日期和可选产线；明确请求未授权产线或日期时安全失败，不伪装成“无数据”。未指定产线时只汇总当日已授权产线。
4. 模拟记录带租户、工厂和产线身份；同一用户的生产、质量、设备、异常分析和 Excel 快照使用相同授权范围。Tool 输出记录实际查询的工厂/产线范围，报告继续只使用已保存快照。
5. 迁移为现有本地租户建立演示工厂与 A/B 产线，并给现有用户写入显式演示授权以保持升级可用；新建用户默认没有制造数据权限。旧无归属 Run 仅保留历史兼容，不作为新建入口。
6. 单元、真实 PostgreSQL、HTTP 与 Worker 测试覆盖允许、拒绝、跨租户、日期边界、全部产线子集和授权变更；同步架构、数据库、API、ADR、开发计划与开发报告。

## 实施计划

| 区域 | 文件与依赖 |
| --- | --- |
| 业务合同 | 新增 `domain_services/manufacturing/access.py`；生产、质量、设备记录补租户/工厂身份，业务服务接收必需的授权范围并在查询前校验。 |
| 数据库与存储 | 新增 `0012_manufacturing_data_scope`：工厂、产线、用户授权和跨租户约束；新增 `platform_services/manufacturing_access/repository.py`。 |
| API | 新增管理员目录、租户用户授权查询/替换及当前用户范围 API；复用 Cookie 身份、角色和 CSRF。 |
| Worker | 按 Run 主体加载授权，基于授权范围装配制造业务服务；配置合同验证与审批恢复保持原边界。 |
| 证据 | 新增业务授权单测、PostgreSQL/HTTP 集成测试与 Worker 拒绝测试；执行迁移、质量命令、评估、构建、Compose 与真实运行验证。 |

## 风险与测试

- 授权在 Run 入队后可能被管理员收紧：Worker 每次初始执行读取当前授权；已保存 Tool Step 的审批恢复只重放原快照，不重新扩大范围。正式报告下载的持续授权复核归 M8.3。
- “全部产线”不能解释成租户全部产线，而只能是该用户在该日期有效的授权子集；若子集为空必须拒绝。
- 三类业务来源必须共享同一个范围对象，不能让生产已过滤而质量或设备越界。
- 已发布 Tool 的参数 Schema 不在本切片改动，工厂由授权产线映射确定，避免偷偷改写 M6 已发布合同。未来若支持显式 `factory_id` 参数，必须创建新的 Tool 合同版本。
- 执行 `make migrate`、`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建、Compose 配置与 Diff 检查。

## 开发报告

### 实现结果

- 新增 `0012_manufacturing_data_scope` 迁移，保存租户工厂、产线和用户逐产线有效日期；数据库约束拒绝跨租户、重复授权、错误工厂归属和非法日期区间。升级为已有本地用户写入 DEMO 工厂 A/B 产线授权，新用户保持无制造权限。
- 新增制造范围领域合同和 PostgreSQL Repository。API 提供当前用户范围、本租户目录、用户范围读取与管理员原子替换；继续复用 Cookie 身份、角色、CSRF 和租户边界。
- Worker 从 Run 保存的 `tenant_id` 与 `created_by` 加载当前授权，再以同一范围装配生产、质量和设备服务。修复 `PostgresRunStore.get()` 遗漏 `created_by` 的问题，避免有归属 Run 错走历史演示兼容路径。
- 生产、质量、设备记录带租户、工厂和产线身份；显式越权或无有效范围抛出 `ManufacturingAccessDenied`，未指定产线只汇总指定日期的授权子集。Tool Step 和 Excel 快照记录实际使用的工厂与产线。
- 未改变 M6.2 已发布 Tool 参数 Schema；真实 MES/ERP 连接、字段映射和对账属于 M7.2。

### 实际验证

- 数据库已升级到 `0012_manufacturing_data_scope`。
- `make lint`、`make typecheck`、`make test`、`make eval` 和前端生产构建通过：后端普通测试 204 项通过、默认跳过 50 项数据库测试，前端 53 项通过；固定规则评估 M3 为 4/4、M4.2 为 5/5。这些结果不代表真实 DeepSeek 模型质量。
- `make test-integration` 在真实 PostgreSQL 上 50/50 通过，覆盖制造授权存储、跨租户拒绝、日期边界和既有运行存储回归。
- API 与 Worker 标准 Docker 镜像构建成功并滚动重启；`/ready` 返回 `ready`，Worker 输出 `worker_ready`。OpenAPI 已包含 `/manufacturing/access/me`、`/manufacturing/access/catalog` 和 `/manufacturing/access/users/{user_id}`；Compose 配置与 `git diff --check` 通过。
- 真实 Worker 路径中，只有 A 产线授权的用户请求 A 日报可以完成，请求 B 日报以 `ManufacturingAccessDenied` 失败，确认越权没有伪装成空数据。测试夹具已清理，现有本地用户和租户数据未删除。

### 学习复盘

本切片刻意把三种边界拆开：M6 的 Tool 配置决定“某 Agent 可以调用哪类能力”，M5.2 的租户身份决定“请求属于谁”，M7.1 的制造数据范围决定“业务查询能读取哪些工厂、产线和日期”。真正的授权必须在普通 Python 业务服务读取数据前执行，不能依赖 Prompt，也不能只在 HTTP 路由或 Agent Tool 外层过滤。下一步 M7.2 接真实测试系统时，应复用同一范围对象，并增加来源字段映射、口径对账、超时和错误分类，不能让外部适配器绕过领域授权。
