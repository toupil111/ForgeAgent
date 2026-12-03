# M5.2 本地身份与租户授权

状态：Done（本地开发切片）

## 需求与边界

M5.1 的所有业务接口仍可匿名访问；会话、Run 和审计没有可信用户与租户归属。本切片为本地开发环境建立可验证的身份与租户边界，防止一个登录用户读取或操作另一租户的数据。身份来自服务端校验的本地账户和会话，不能取自客户端自报的用户或租户 Header。它不等同企业 SSO 或生产部署认证。

## 验收标准

1. 管理者通过交互式本地命令创建租户及首个管理员账号，密码不写入仓库、命令参数或日志。登录后服务端签发随机、HttpOnly、SameSite Cookie 会话；登出撤销；过期或无效会话返回 401。状态修改请求校验 CSRF Token。
2. 数据库为新 Session 和 Run 写入不可变的租户与创建者归属。迁移前无归属记录保留但对所有新登录用户不可见；不得自动认领旧数据。会话创建和新增轮次在事务内保持租户一致。
3. 会话/Run/审批/报告/审计/事件历史/SSE/运营列表的服务端查询都按租户范围处理。跨租户或旧 ID 返回 404，列表不出现外部项；同租户但角色不足返回 403。`viewer` 只读，`operator` 可创建和取消，`approver` 可做审批，`admin` 可执行全部操作。
4. 审批审计记录登录用户 ID；报告生成审计记录请求用户 ID。浏览器的 EventSource 和文件下载继续使用同源 Cookie，不在 URL 传凭据。
5. 前端提供登录/登出和当前租户/角色显示；退出后清理当前页面和本地选择；401 时回到登录界面，不能留下上一用户的会话内容。
6. 单元、HTTP、真实 PostgreSQL 集成测试覆盖认证、CSRF、角色、两租户隔离、旧数据、列表分页、审批/取消/下载/审计与 SSE；再运行 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`，记录实际结果。

## 实施计划

1. `0006_identity_tenants` 迁移建立 `tenants`、`users`、`auth_sessions`，并给 `sessions`、`runs` 加 nullable 的归属字段与约束/索引。保留现有数据，NULL 代表历史无归属且一律拒绝通过新 API 访问。
2. `platform_services.identity` 实现密码校验、会话令牌哈希、身份读取和交互式账号初始化；`forgeagent_api/auth.py` 实现登录、当前主体与登出。API 依赖统一处理 Cookie、CSRF、角色。
3. 会话、Run 与运营仓库接收显式租户范围；API 每个数据入口按主体调用，Worker 仍通过内部存储端口处理已授权创建的 Run。SSE 在建立连接前授权，并在长连接中检查会话有效性。
4. 前端统一状态修改 Header 与登录态，登录成功后装载工作台；角色控制按钮仅改善界面，服务端仍执行权限。更新 README、PRD、架构、数据库、ADR、API 文档和开发日志。

## 依赖与风险

- 无新第三方身份服务；使用现有 PostgreSQL，密码使用 Python 标准库 `scrypt`，随机 Cookie 令牌只在数据库保存 SHA-256 摘要。部署前仍需 TLS、企业身份源、凭据轮换、速率限制和运维策略。
- Cookie 适配现有同源 SSE 与 XLSX 下载；CSRF Token 只用于状态修改。开发代理或 Nginx 必须继续保持同源 `/api` 路径。
- 角色与租户检查不能只放在前端或模型 Prompt。所有列表过滤与创建归属必须在 SQL/事务中完成；Run 的租户归属一旦写入不允许 API 修改。
- M5.1 以前的本地演示记录不会自动迁移到新租户。测试需要明确建立新租户数据，不能把历史匿名数据当作新用户的资产。

## 开发报告

### 任务与实际修改

- 建立 `0006_identity_tenants` 迁移及 `platform_services.identity`：交互式管理员初始化、scrypt 密码摘要、随机 Cookie 令牌的数据库摘要、会话过期与撤销。
- `forgeagent_api.auth` 为业务路由提供可信主体、CSRF 与四种角色；Session、Run、审批、审计、事件、SSE、报告和运营列表按服务端租户范围查询。带 ID 的写接口先确认本租户可见，再检查角色，使外租户 ID 返回 404。
- 前端增加登录、退出、租户及角色展示；401、切换账号和多标签返回焦点时清理旧工作台。两处 Excel 下载改用同源认证请求，使下载端的 401 也能清除旧内容。
- 更新 PRD、架构、数据库、ADR、API、README、测试策略及[动手练习](../docs/learning/m5_identity_tenancy_lab.md)。M5.3 的运行观测另见 [任务计划](M5_OBSERVABILITY_FOUNDATION.md)。

### 验证记录

| 实际命令或检查 | 结果 |
| --- | --- |
| `make migrate` | PostgreSQL 迁移到 `0006_identity_tenants`，重复执行无错误 |
| `make lint` | Ruff 检查、格式检查和前端 ESLint 通过 |
| `make typecheck` | Mypy 68 个源码文件、Vue TypeScript 检查通过 |
| `make test` | 后端 123 通过；默认跳过 32 个数据库测试；前端 47 通过 |
| `make test-integration` | 真实 PostgreSQL 32/32 通过，含两租户分页、跨租户游标、审批/报告/审计和 SSE 登出 |
| `make eval` | M3 固定规则 4/4、M4.2 上下文固定规则 5/5 通过；不代表真实模型评估 |
| `cd frontend && npm run build` | 类型检查和 Vite 生产构建通过 |
| `docker compose --profile app up -d --build` 与 Web 重建 | API、Worker、Web 容器启动；`/ready` 为 200，匿名 `/auth/me` 与 `/operations/catalog` 为 401 |
| Playwright 本地容器页面 | 桌面与 390px 手机视口均显示登录入口；手机标题换行已调整并重新截图核对 |
| `git diff --check` | 无空白错误 |

集成测试通过 HTTP 与真实 PostgreSQL 验证登录后创建、租户归属、审批、Excel 下载和审计；本次浏览器手工核对聚焦匿名登录页，未使用真实账号在页面内重复执行完整业务流程。固定演示评估只检查规则路由及上下文，不测认证或真实 LLM。

### 关键决策与后续风险

- 历史 `tenant_id/created_by=NULL` 记录保留并对所有新账号隐藏。数据库约束允许这类旧行；内部存储端口仍可为旧测试显式创建无归属数据。三个公开创建入口已由真实 PostgreSQL 测试直接断言写入认证主体归属。当前 API 不提供修改租户归属的路径。
- 固定制造样本仍由全部租户共用；本切片隔离平台记录，不代表真实 MES 数据权限。登录限流、企业 SSO、TLS、账号治理、细粒度 ABAC 与审计留存仍待后续设计。
- 实现提交为 `bb9fbe9`，位于 `codex/m5-identity-tenancy` 分支；本报告的提交号补录在后续文档提交中。
