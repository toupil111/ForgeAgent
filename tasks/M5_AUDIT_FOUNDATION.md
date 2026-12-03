# M5.1 Run 审计基础

状态：Done（本地演示）

## 背景与目标

M4 已能审批和即时生成 Excel，但审批决定与文件交付缺少独立的、可按 Run 查询的审计记录。M5 先补上这条证据链，再设计正式身份、租户与更广的治理能力。本切片仍限本地模拟环境，不能把演示审核者当作已认证用户。

## 范围与验收

1. PostgreSQL 新增 `audit_events`，记录 Run ID、动作、时间、可空的演示 actor 和最小详情。只提供追加与查询应用接口；不保存 Prompt、Excel 正文或凭据。
2. 首次成功保存批准或拒绝决定时，在同一数据库事务写入一条 `approval_decided` 审计事件；同一决定幂等重试不重复记录，相反决定仍返回 409。
3. 每次符合门槛且已生成的 Excel 响应，在返回文件前写入 `report_generated` 事件，记录文件字节数与 SHA-256。待审批、无数据或损坏快照不得留下成功生成事件；审计写入失败时不交付文件。
4. 提供 `GET /runs/{run_id}/audit` 的倒序分页查询；不存在的 Run 返回 404。工作台选中 Run 后可查看并刷新对应审计、继续加载旧记录；切换 Run 不显示上一条的迟到结果。该端点与现有业务接口一样仅供本地演示，正式身份及租户授权另列后续任务。
5. 单元、真实 PostgreSQL 集成、HTTP 与前端状态测试验证事务、幂等、门槛、分页和失败路径。文档说明审计事件证明的是“服务端生成并准备返回文件”，不能证明浏览器实际收到文件。

## 文件与依赖

- 数据库：`backend/migrations/versions/0005_audit_events.py`；运行包：`backend/packages/platform_services/audit/`，`backend/pyproject.toml`。
- 审批事务：`backend/packages/harness_core/infrastructure/postgres_runs.py`；下载及审计 API：`backend/apps/api/forgeagent_api/`。
- 前端：`frontend/src/api/runs.ts`、选中 Run 的工作台视图与状态；测试覆盖切换与刷新。
- 测试：`backend/tests/unit/` 与 `backend/tests/integration/` 的相关契约和 PostgreSQL 路径。
- 文档：`docs/DATABASE.md`、`docs/ARCHITECTURE.md`、`docs/ADR.md`、`docs/DEVELOPMENT_PLAN.md`、`docs/DEVELOPMENT_LOG.md`、`tasks/TODO.md` 与 README。

## 风险与验证计划

- 审批决定和审计必须同事务；下载生成与审计写入之间不能返回未记录的文件。审计写入可能成功而客户端断线，因此动作命名为 `report_generated`。
- 既有 Run 不会补造历史审计记录；迁移不改已有审批和报告数据。新表有 Run 外键及 `(run_id, id)` 索引。
- 检查 `git diff`、`make migrate`、`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`，并用本地容器/HTTP 验证一次批准和一次下载。

## 开发报告

### 任务与修改

- 完成 `0005_audit_events` 迁移、`PostgresAuditStore`、审批事务内的审计插入、报告生成后的摘要记录，以及 `GET /runs/{id}/audit`。
- 工作台选中 Run 后读取、刷新、分页显示审计；切换 Run 会丢弃旧请求结果。审批 actor 明确标为演示标识，报告事件展示字节数与完整 SHA-256。
- 更新 PRD、架构、数据库、ADR-008、API 协议、测试策略和 [动手练习](../docs/learning/m5_audit_foundation_lab.md)。设计决定是把首次审批决定与既有业务状态放在同一事务，报告在生成后先写审计再返回文件。

### 实际验证

- `make install` 成功；`make migrate` 升级到 `0005_audit_events`；`make lint` 和 `make typecheck` 通过；`make test` 后端 **119 通过、27 个集成测试按默认配置跳过**，前端 **32 通过**；`make test-integration` 在真实 PostgreSQL 上 **27/27 通过**。
- `make eval` 的 M3 固定规则样本 **4/4**、M4.2 上下文样本 **5/5** 通过；这些结果不衡量真实模型质量。`npm run build`、完整 Compose 镜像重建与 `git diff --check` 通过。
- 容器 API/Worker 使用会话 `cb36916a-782c-4bcc-a88b-6bd228335d3a` 创建分析 Run `d7dbb539-53c2-488e-9ddd-86a0ebec98e3`：待审批时审计为空且下载为 409；首次批准后完成，同决定重试 `accepted=false`；两次 HTTP 下载对应两条 `report_generated` 和一条 `approval_decided`。逐次核对响应字节数与 SHA-256，工作簿含来源 Run ID。
- Playwright 在容器页面实际打开该 Run，390px 视口审计面板显示三条记录且页面无横向溢出；再由浏览器下载第三份 XLSX、点击“刷新”，出现第三条报告生成记录。浏览器保存的文件为 6,844 字节，其摘要与最新审计 ID 59 一致。
- 教学文档的相对链接和 Bash 示例语法已核对；其中“先预测、再观察、最后自检”的步骤基于本轮真实 API 与浏览器结果。

### 追踪与后续

- 实现分支：`codex/m5-audit-foundation`；实现提交：`74c8b39`。开发日志见 [M5.1 条目](../docs/DEVELOPMENT_LOG.md)。
- 当前 actor 没有可信认证，审计查询没有租户范围；审计表随 Run 级联删除且数据库账户可更新或删除。`report_generated` 证明服务端生成并准备返回文件，不能证明客户端收到。正式身份、租户授权、留存和不可变存储须进入后续独立任务。
