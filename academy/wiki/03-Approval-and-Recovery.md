# 第 03 课：审批为什么需要中断与恢复

[上一课：业务服务与 Tool](02-Business-Service-and-Tool.md) · [课程地图](Course-Map.md) · [下一课：会话不等于记忆](04-Session-not-Memory.md)

> 本课操作的是当前 **M4.1 本地演示版**。`生产分析 2026-12-01 A` 使用模拟制造数据和固定命令路由；页面上的审批没有登录、主管身份或租户权限，不能用于正式签发。

## 学完能做什么

你应能画出“分析草稿 → 等待审批 → 批准或拒绝 → 继续执行”的路径；指出 Run、Approval、LangGraph Checkpoint 和 Redis 各保存什么；解释为什么 Worker 重启后仍使用同一 Run，以及为什么审批图的 `interrupt()` 前不能产生业务副作用。

**最小准备**：至少完成第 01、02 课；本机有 Docker Desktop，并已按仓库 [README 的本地启动说明](https://github.com/toupil111/ForgeAgent/blob/facae13/README.md) 安装依赖。在仓库根目录运行以下命令。确认只运行这一套容器 Worker；另一台或本机 Worker 若共享 Redis，会抢走演示任务。

```bash
make compose-up
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

最后一条应返回 `"status":"ready"`。当前数据库迁移目标是 `0004_sessions`；M3 的审批表由较早的 `0003_approval_workflow` 引入。

## 先预测，再动手

有数据的分析 Tool 已完成，页面已经有一份草稿。如果这时下载 Excel，应得到文件还是 HTTP 409？如果 Worker 停在审批后重启，批准请求应新建一个 Run，还是恢复原 Run？先写下你的判断与理由，最后用事件和步骤验证。

## 四份状态各司其职

| 位置 | 保存什么 | 本课要观察的事实 |
| --- | --- | --- |
| `runs` 与 `approvals` | Run 的业务状态、唯一审批决定、决定时间 | `waiting_approval` 对应 `pending`；决定先写入数据库 |
| LangGraph Checkpoint | 审批图的执行位置和中断信息 | 同一 Run ID 作为图的 `thread_id`，恢复时继续该线程 |
| `run_steps` 与 `run_events` | 已完成的 Tool/模型步骤、供界面续读的事件 | 恢复时不应再创建一份相同的分析步骤 |
| Redis | 待 Worker 领取的 Run ID | 队列消息可能丢失或重复，不能替代数据库状态 |

审批图只编排 `prepare → approval(interrupt) → approved/rejected`。Agent Loop 负责调用只读分析 Tool，业务服务负责确定性计算；图不计算 KPI，也不判定审批人权限。源码中的 [`_approval`](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/packages/harness_core/workflows/approval.py#L44) 在 `interrupt()` 前没有 Tool 调用或数据库写入；恢复会重新进入这个节点，若前面有副作用就可能重复。[`ApprovalWorkflow.resume`](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/packages/harness_core/workflows/approval.py#L119) 使用同一个 Run ID 对应的线程恢复。

业务状态由 [`PostgresRunStore.request_approval` 和 `decide_approval`](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/packages/harness_core/infrastructure/postgres_runs.py#L146) 持久化；[Worker](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/apps/worker/forgeagent_worker/main.py#L114) 对照 Run、决定和 Checkpoint，并扫描久未处理的任务。数据库约束见 [M3 迁移](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/migrations/versions/0003_approval_workflow.py)。请先看各函数入口和状态写入条件，再进行实验。

## 实验一：草稿不是已交付报告

打开 `http://127.0.0.1:18080`，创建一个新会话，输入 `生产分析 2026-12-01 A`。等待状态显示“等待审批”，从右侧执行记录复制完整 Run ID，替换下面引号中的提示文字：

```bash
RUN_ID='把页面右侧的完整 Run ID 填在这里'
curl -fsS "http://127.0.0.1:18080/api/runs/${RUN_ID}" | python3 -m json.tool
curl -sS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:18080/api/runs/${RUN_ID}/report.xlsx"
```

预期第一条 JSON 中有 `status=waiting_approval`、`approval.status=pending`、一条分析 Tool Step 和一条模型草稿 Step；下载返回 **409**。草稿是待审核内容，服务端尚未允许交付，前端隐藏按钮只是界面提示；真正门槛在 [下载 API](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/apps/api/forgeagent_api/runs.py#L55)。

用只读 SQL 查图的恢复点，和业务表的审批记录对照：

```bash
docker compose exec -T postgres psql -U forgeagent -d forgeagent -c "SELECT run_id, status FROM approvals WHERE run_id = '${RUN_ID}'"
docker compose exec -T postgres psql -U forgeagent -d forgeagent -c "SELECT thread_id, count(*) AS checkpoints FROM checkpoints WHERE thread_id = '${RUN_ID}' GROUP BY thread_id"
```

预期 `approvals` 有一条 `pending`，`checkpoints` 有相同 ID 的记录。前者回答“业务上批准了吗”，后者回答“图从哪里继续”；不能把 Checkpoint 当作授权凭据。

## 实验二：在同一个 Run 上恢复

只在你自己的本地 Compose 环境做这一步。先停止容器 Worker，再到页面点“批准交付”（面板标注本地演示）：

```bash
docker compose --profile app stop worker
```

批准请求会先写数据库。此时重新执行上面的 `GET /runs/${RUN_ID}`，预期审批为 `approved`，Run 暂时为 `queued`。然后重启 Worker：

```bash
docker compose --profile app start worker
curl -fsS "http://127.0.0.1:18080/api/runs/${RUN_ID}" | python3 -m json.tool
curl -fsS "http://127.0.0.1:18080/api/runs/${RUN_ID}/events/history" | python3 -m json.tool
```

若 Worker 刚启动，Run 可能短暂显示 `queued/running`；稍后再查，预期终态为 `completed`，原 Run ID 不变，Tool/模型步骤仍各一条。事件中应能找到 `approval_requested`、`approval_decided` 和 `run_completed`。这条路径在 [M3 恢复练习记录](https://github.com/toupil111/ForgeAgent/blob/4248b23/docs/learning/m3_approval_workflow_lab.md) 中曾用真实 PostgreSQL 和跨 Worker 重启验证；它不是只靠内存测试推断出来的。

用同一决定重试，再尝试相反决定：

```bash
curl -fsS -H 'Content-Type: application/json' -d '{"decision":"approved"}' "http://127.0.0.1:18080/api/runs/${RUN_ID}/approval"
curl -sS -o /dev/null -w '%{http_code}\n' -H 'Content-Type: application/json' -d '{"decision":"rejected"}' "http://127.0.0.1:18080/api/runs/${RUN_ID}/approval"
```

预期相同决定返回 `accepted=false`，相反决定返回 **409**；`approval_decided` 事件仍只有一条。现在可在页面下载 Excel。若想核对文件，请从本机下载并读取工作簿文本：

```bash
curl -fsS -o /tmp/forgeagent-course-approved.xlsx "http://127.0.0.1:18080/api/runs/${RUN_ID}/report.xlsx"
.venv/bin/python - <<'PY'
from openpyxl import load_workbook

sheet = load_workbook('/tmp/forgeagent-course-approved.xlsx', read_only=True).active
values = [str(value) for row in sheet.iter_rows(values_only=True) for value in row if value is not None]
print(any('本地演示审批已通过' in value for value in values))
PY
```

预期打印 `True`。工作簿的批准标记取自服务端保存的审批决定；它只代表本地演示流程，不能当作主管签发。

## 实验三：拒绝是什么状态

再创建一个新会话，输入同样的 `生产分析 2026-12-01 A`，待审批时点“拒绝交付”。预期 Run 最终为 `rejected`，事件包含 `approval_decided` 与 `run_rejected`，下载返回 409。拒绝是业务决定，**不是**模型或 Worker 执行失败；它与 `failed` 的排障含义不同。无数据的 `生产分析 2026-12-02 A`、普通 `生产日报` 和普通回声输入都不需要进入审批图。

## 自检：先回答，再展开参考

<details><summary>1. 为什么图的 interrupt 前不能发消息或调用 Tool？</summary>

恢复时中断节点会重新执行前置代码，副作用可能重复。M3 把 Tool 调用放在图外的 Agent Loop，图节点在中断前保持无副作用。

</details>

<details><summary>2. 为什么只存 Checkpoint 仍不够？</summary>

Checkpoint 保存图的位置和状态，业务是否批准要看 `approvals`，Run 的交付状态要看 `runs`。它们不在同一事务中，Worker 负责对账和补偿。

</details>

<details><summary>3. 队列消息重复或丢失时，怎样避免重复交付？</summary>

Run ID 先持久化；Worker 按数据库状态和租约领取，丢消息由恢复扫描补投。相同步骤重复写入被识别，旧租约持有者不能提交后续状态。当前 Tool 只读；将来写外部系统时仍需业务幂等键。

</details>

## 版本与验证依据

| 类别 | 可核对的证据 |
| --- | --- |
| 历史实现 | [M3 审批工作流 `9f33ece`](https://github.com/toupil111/ForgeAgent/commit/9f33ece)、[跨 Worker 重启练习核对 `4248b23`](https://github.com/toupil111/ForgeAgent/commit/4248b23)；[审批图单元测试](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/tests/unit/test_approval_workflow.py)与[真实 PostgreSQL 集成测试](https://github.com/toupil111/ForgeAgent/blob/9f33ece/backend/tests/integration/test_approval_workflow_postgres.py) |
| 当前运行基线 | [M4.1 实现 `facae13`](https://github.com/toupil111/ForgeAgent/commit/facae13)保留 M3 审批流程；本课命令按这版容器编写。[M4.1 开发报告](https://github.com/toupil111/ForgeAgent/blob/6d4bc4c/tasks/M4_SESSION_WORKSPACE.md)记录浏览器批准、Excel 下载和 19 项 PostgreSQL 集成测试通过 |
| 本课实际复核 | 当前 Web 代理 `/api/ready` 返回 `ready`；已批准的演示 Run 具有 `approval.status=approved`、2 个步骤，SQL 查到同 ID 的 5 条 Checkpoint；实际下载的 XLSX 第 2 行包含“本地演示审批已通过” |
| 能力边界 | `make eval` 仅覆盖 4 个固定规则样本，不衡量真实 LLM 质量；正式身份/租户授权、持久报告签发与下载审计尚未实现 |
