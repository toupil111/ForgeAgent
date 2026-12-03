# M4 运营工作台只读接口

状态：M5.2 本地身份演示。HTTP API 路径以 `/operations` 开头，Vue 和 Compose Web 经同源代理访问 `/api/operations`。所有端点需要有效 Cookie，会话主体由服务端解析；列表仅返回当前租户的数据。身份协议见 [AUTH.md](AUTH.md)。

## 审批列表

`GET /operations/approvals?status=pending&limit=20&cursor=...`

- `status` 可取 `all`、`pending`、`approved`、`rejected`、`cancelled`，默认 `all`。服务端先筛选，再分页。
- `limit` 为 1–50，默认 30。按审批创建时间和 Run ID 倒序。游标绑定租户和筛选状态；切换状态或账号后要重新从第一页请求。
- 返回 `{items, next_cursor}`。条目含 `run_id`、`session_id`、`turn_index`、`prompt`、`status`（Run 状态）、`approval_status`、`actor`、`decided_at`、`created_at`（审批创建时间）和 `updated_at`（Run 更新时间）。旧独立 Run 的会话字段为空。
- 格式错误的游标或无效筛选返回 422。审批决定继续通过 `POST /runs/{id}/approval`，仅本租户 `approver` 与 `admin` 可执行，且需 `X-CSRF-Token`。

## 可下载分析报告列表

`GET /operations/reports?limit=20&cursor=...`

- 按 Run 创建时间和 ID 倒序返回 `{items, next_cursor}`，每页 1–50 条，默认 30。
- 条目含 `run_id`、`session_id`、`turn_index`、`prompt`、`status=completed`、`approval_status`、`created_at`、`updated_at`、`production_date`、`line_id` 与 `download_url`。
- 只有本租户已完成、审批状态为 `approved` 或没有审批记录、且保存了有效有数据的 `manufacturing_daily_analysis` Tool 快照的 Run 会出现。迁移前无归属 Run 不可见；快照坏损或无数据时不进入列表。
- `download_url` 为 `/api/runs/{run_id}/report.xlsx`。列表是现有 Run 快照的只读索引，不是持久 Report 实体，也不是签发记录。下载端点独立复核 Run 状态与快照并即时生成 Excel；列表读取和下载之间的状态变化仍可能使下载返回 409。

## Agent 和 Tool 目录

`GET /operations/catalog` 返回 `{agents, tools}`，要求有效登录。Agent 项包含 `id`、`name`、`description`、`model_mode`、`status`；Tool 项包含 `name`、`description`、`read_only`、`input_schema`。名称和 JSON Schema 从真实 Tool 类读取，目录仅描述本地装配的一个规则演示 Agent 和三个只读工具。M4.2 的跨轮能力限定为同会话上一轮已完成、输入为明确日报或分析命令时解析“那昨天呢？”，不能视为通用自然语言理解。目录中的 `status=configured` 表示软件已装配，不表示 Worker 当前健康。当前没有配置写入、版本切换或真实 LLM 选择接口。

## 当前边界与后续治理

M5.2 已在列表查询、下载与审批写入处加入本地身份和租户范围检查。固定制造模拟数据尚未按租户分离；报告实体、留存、真实业务数据权限与细粒度授权仍需单独建模。前端隐藏按钮不能代替服务端检查。
