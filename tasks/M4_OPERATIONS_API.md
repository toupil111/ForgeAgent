# M4 运营工作台只读 API

状态：Done

## 背景与范围

M4.1 的页面可以查看单个会话与 Run，但没有全局待审批和报告入口。M4 需要让本地演示工作台按页浏览所有已保存的审批记录、可下载分析报告和当前 Agent/Tool 目录。当前没有正式账号、租户、持久 `reports` 表或可编辑配置；接口仅供本机演示。

## 验收标准

1. `GET /operations/approvals?status=pending|approved|rejected|cancelled|all` 在数据库中先按审批状态过滤，再按审批创建时间与 Run ID 倒序分页。返回 `items` 和 `next_cursor`；游标与筛选条件不一致或格式错误返回 422。条目包含 Run 与审批状态、会话来源和审核记录。
2. `GET /operations/reports` 列出已完成、审批可交付且拥有有效 `manufacturing_daily_analysis` Tool 快照的 Run。旧 M2 无审批的报告保留为 `approval_status=null`；待审批、拒绝、无数据或损坏快照不进入列表。条目带浏览器同源下载路径，实际下载仍经现有端点再次校验。
3. 两个列表的 `limit` 范围为 1–50，默认 30。使用稳定的时间与 ID 排序键；不一次读取所有记录。
4. `GET /operations/catalog` 只读返回当前规则演示 Agent 和三个已实现 Tool 的能力、输入 Schema 与边界；不提供配置写接口，不暗示真实模型或权限功能。
5. 保留现有 Run、会话、审批和报告下载行为。新增测试检查分页、筛选、错误游标、报告资格与 HTTP 契约。

## 文件、依赖和顺序

1. `backend/packages/platform_services/workspace/` 新增 PostgreSQL 查询仓库；`backend/pyproject.toml` 增加打包路径。依赖已有的 `runs`、`approvals`、`run_steps`，无新迁移。
2. `backend/apps/api/forgeagent_api/operations.py` 定义路由；`demo_catalog.py` 从真实 Tool 类读取名称与 Pydantic 输入 Schema；`main.py` 仅装配查询仓库和路由。API 返回的 `/operations` 路径经前端代理变为 `/api/operations`。
3. `docs/api/OPERATIONS.md` 记录接口契约与边界；`backend/tests/unit/test_operations_api.py` 测 HTTP 参数与响应；`backend/tests/integration/test_operations_store.py` 在真实 PostgreSQL 验证资格过滤和分页。完成后检查 Diff，并执行相关测试、`make lint`、`make typecheck`、`make test`、`make eval`；可用时执行集成测试。

## 风险与取舍

- 报告仍是 Run 的即时 Excel 视图，列表不代表已签发或持久化的 Report 实体。历史快照校验失败时隐藏该项，实际下载端点继续独立校验。
- 没有身份和租户权限，列表会暴露所有本地演示数据；不可部署到公开网络。M5 再设计权限、审计和查询索引。
- 当前目录是只读演示清单，描述文字由 API 组合层维护，名称与参数 Schema 从实际 Tool 类读取。Agent/Tool 配置写入、启停和版本治理要有服务端策略与持久化设计，不能让前端表单直接修改运行时。

## 开发报告

### 完成功能与依据

- 新增 `PostgresOperationsStore`，从已有 Run、Approval 和分析 Tool Step 读取全局审批与可下载报告列表。两个列表使用时间与 Run ID 的游标分页；审批先筛选后分页，游标绑定筛选条件。报告按现有 `AnalysisReportSnapshot` 校验历史快照，跳过无数据和损坏项；下载仍由原端点再次校验和即时生成。
- 新增 `/operations/approvals`、`/operations/reports`、`/operations/catalog`。目录从真实 Tool 类读取名称和 Pydantic JSON Schema，只读显示一个规则演示 Agent 与三个工具。M4.2 落地后目录明确写出“那昨天呢？”仅可引用同会话上一个已完成的明确日报或分析命令。目录 `configured` 不表示 Worker 当前健康。
- 修改文件：`backend/apps/api/forgeagent_api/main.py`、`operations.py`、`demo_catalog.py`、`backend/packages/platform_services/workspace/`、`backend/pyproject.toml`、对应两组测试、`docs/api/OPERATIONS.md` 和本任务记录。无需数据库迁移。

### 实际验证

| 命令或场景 | 结果 |
| --- | --- |
| 针对新增文件的 `ruff check` 与 `ruff format --check` | 通过 |
| `.venv/bin/mypy backend/apps backend/packages evals` | 60 个源码文件通过 |
| `.venv/bin/pytest -q backend/tests/unit/test_operations_api.py` | 2 项通过：参数、HTTP 响应、Tool 名称与 JSON Schema、目录说明 |
| `FORGEAGENT_INTEGRATION=1 .venv/bin/pytest -q backend/tests/integration/test_operations_store.py` | 真实 PostgreSQL 上 2 项通过：筛选先于分页、跨筛选游标拒绝、报告资格、损坏快照夹在有效页之间仍能续读 |
| `python3 -m pip wheel --no-deps --no-build-isolation --wheel-dir /tmp/forgeagent-m4-wheel ./backend` | wheel 构建成功；项目虚拟环境缺 setuptools 时改用系统 Python 的 setuptools |
| wheel 安装到 `/tmp/forgeagent-m4-install` 后独立导入 | `forgeagent_api.main` 与 `platform_services.workspace.queries` 从安装目录导入；OpenAPI 包含三个 `/operations` 路径 |
| `git diff --check` | 通过 |

`make lint`、`make typecheck`、`make test`、`make eval` 的最终整体验证由 M4 集成任务统一执行；本报告不将其记为已通过。集成浏览器验收也由主任务完成。

### 追踪、风险与后续

- Commit：待主任务统一提交。PR：未创建。
- 当前列表不作身份或租户过滤，只能用于本地模拟环境。报告没有独立持久化实体；筛选通过后下载前状态变化仍可能导致 409。大规模历史数据需要在 M5 增加租户范围、物化报告实体及合适索引。
