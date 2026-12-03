# M3 学习练习：审批中断、Checkpoint 与恢复

状态：已核对。相关实现提交：`9f33ece`。以下现象基于 2026-12-01 的本地模拟数据和 Compose 环境。

## 学习目标与准备

完成后，你应能解释：Agent Loop 与 LangGraph 图各自做什么；为什么 `interrupt()` 前不能写业务状态；Run、Approval、Checkpoint 和 Redis 队列分别保存什么；同一决定重试、相反决定、取消和 Worker 重启如何影响结果。

先完成 [M2 分析与报表练习](m2_excel_report_lab.md)，阅读 [M3 任务记录](../../tasks/M3_APPROVAL_WORKFLOW.md)、[研究笔记](../research/m3_langgraph_interrupt_checkpoint.md) 和以下源码：

1. `backend/packages/harness_core/runtime/agent_loop.py`：分析草稿何时延迟终结；恢复如何使用已保存 Step。
2. `backend/packages/harness_core/workflows/approval.py`：`prepare → approval → approved/rejected`，尤其是 `interrupt()` 前的代码。
3. `backend/packages/harness_core/infrastructure/postgres_runs.py`：审批条件事务、租约、心跳和恢复扫描。
4. `backend/apps/worker/forgeagent_worker/main.py`：图与 Run 状态如何对账，如何恢复。
5. `backend/apps/api/forgeagent_api/runs.py`：决定 API 与 Excel 下载门槛。

以下命令在仓库根目录执行；数据是固定模拟样本。先启动 PostgreSQL、Redis，迁移到最新版本，再启动容器应用：

```bash
make compose-up
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

本机和容器 Worker 共用 Redis。练习时只运行这一套容器 Worker，并确认它使用 M3 镜像。

## 练习一：观察中断点与四份状态

打开 `http://127.0.0.1:18080`，输入 `生产分析 2026-12-01 A`。预期先看到生产、质量、设备 Tool 的已保存分析与模型草稿，然后状态停在“等待审批”；记录完整 Run ID。将其写入环境变量：

```bash
APPROVAL_RUN_ID=把页面中的完整RunID放这里
curl -fsS "http://127.0.0.1:18080/api/runs/${APPROVAL_RUN_ID}" | python3 -m json.tool
```

在 JSON 中找到 `status=waiting_approval`、`approval.status=pending`、工具 Step 和模型草稿 Step。页面的 Excel 下载入口此时不应出现。检查下载响应：

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:18080/api/runs/${APPROVAL_RUN_ID}/report.xlsx"
```

预期是 409。再用数据库只读查询把业务状态和图检查点分开看：

```bash
docker compose exec -T postgres psql -U forgeagent -d forgeagent -c "SELECT id, status, result IS NOT NULL AS has_draft FROM runs WHERE id = '${APPROVAL_RUN_ID}'"
docker compose exec -T postgres psql -U forgeagent -d forgeagent -c "SELECT run_id, status, actor, decided_at FROM approvals WHERE run_id = '${APPROVAL_RUN_ID}'"
docker compose exec -T postgres psql -U forgeagent -d forgeagent -c "SELECT thread_id, count(*) AS saved_checkpoints FROM checkpoints WHERE thread_id = '${APPROVAL_RUN_ID}' GROUP BY thread_id"
```

预期业务表已有待审批记录，`checkpoints` 中存在同一 Run ID 的图恢复点。`run_events` 是给页面续读的审计线索，Redis 只交接 ID；它们都不能替代审批记录。思考：如果只写 `waiting_approval` 而 Checkpoint 尚未落盘，批准请求会遇到什么问题？

## 练习二：跨 Worker 重启恢复并检查幂等

先停 Worker，在页面选择“本地演示批准”：

```bash
docker compose --profile app stop worker
```

批准 API 应先把决定持久化，Run 暂时为 `queued`。用上面的 GET 再查一次，预期 `approval.status=approved`，但尚未 `completed`。随后重启 Worker：

```bash
docker compose --profile app start worker
curl -fsS "http://127.0.0.1:18080/api/runs/${APPROVAL_RUN_ID}" | python3 -m json.tool
```

若刚启动时仍为 `queued/running`，稍后再查；最终应为 `completed`。检查 Tool Step 仍只有本次原有分析记录，`run_events` 中有 `approval_requested`、`approval_decided` 和 `run_completed`。这说明恢复的是同一 Run 和同一图线程，而不是重新创建一次分析。用相同决定重试，再用相反决定试一次：

```bash
curl -sS -H 'Content-Type: application/json' -d '{"decision":"approved"}' "http://127.0.0.1:18080/api/runs/${APPROVAL_RUN_ID}/approval" | python3 -m json.tool
curl -sS -o /dev/null -w '%{http_code}\n' -H 'Content-Type: application/json' -d '{"decision":"rejected"}' "http://127.0.0.1:18080/api/runs/${APPROVAL_RUN_ID}/approval"
```

预期相同决定返回既有结果且 `accepted=false`，相反决定返回 409。核对事件列表中只有一条 `approval_decided`。最后下载 Excel：

```bash
curl -fsS -o /tmp/forgeagent-m3-approved.xlsx "http://127.0.0.1:18080/api/runs/${APPROVAL_RUN_ID}/report.xlsx"
.venv/bin/python - <<'PY'
from openpyxl import load_workbook

sheet = load_workbook('/tmp/forgeagent-m3-approved.xlsx', read_only=True).active
for row in sheet.iter_rows(min_row=1, max_row=5, values_only=True):
    print(row)
PY
```

预期报告包含来源 Run ID、模拟数据和“本地演示审批已通过”。这个标记只说明本地工作流做了决定，不是正式主管签发。

## 练习三：拒绝、取消和无数据

另建一个 `生产分析 2026-12-01 A` Run，在待审批时选择“本地演示拒绝”。预期终态 `rejected`，有 `approval_decided` 和 `run_rejected` 事件，下载返回 409。再建一个分析 Run，在待审批时取消；预期 Run 和待审批记录均为 `cancelled`，之后批准返回 409。输入 `生产分析 2026-12-02 A`，预期无数据说明并直接完成，没有审批记录或下载。普通 `生产日报 2026-12-01 A` 也不进入审批图。

运行实际检查并记录结果：

```bash
make lint
make typecheck
make test
make test-integration
make eval
```

`make eval` 会运行 `evals/datasets/m3_demo_routing.json` 的确定性黄金样本。记录各场景结果，并注明它没有衡量真实模型质量。不要把单元测试中的内存 Checkpoint 结果写成 PostgreSQL 跨进程恢复已经验证；要分别记录实际观察。

## 自检与参考答案

1. **为什么批准前已有草稿，却还不能下载？** 草稿和分析 Tool Step 是待审核内容。`waiting_approval` 表示服务端尚未允许交付。
2. **为什么审批节点 `interrupt()` 前不写数据库？** LangGraph 恢复会从中断节点开头再执行一次，前置副作用可能重复。
3. **Checkpoint 和 Approval 表有什么区别？** 前者保存图执行位置，后者保存业务决定及时间；它们不在同一事务中，需要 Worker 对账。
4. **为什么重复队列消息不会重复交付？** Worker 先按 PostgreSQL 状态与租约条件领取，只有当前持有令牌的执行者可以提交 Step、Event 与终态。
5. **租约能保证外部业务写入只执行一次吗？** 不能。当前 Tool 是只读的；未来对外部系统写入还需独立幂等键和授权。

最后画一条“Run → Tool Step → Checkpoint interrupt → Approval 决定 → Worker resume → Excel 下载”的时序线，写下你观察到的 Run ID、审批事件数，以及一个仍需要正式产品化的限制。

## 命令核对记录

- 已核对：`make migrate` 升级到 `0003_approval_workflow`；与 `make compose-app` 等价的 `docker compose --profile app up -d --build api worker web` 启动五个容器，Web `/api/ready` 返回 200。重复执行完整镜像构建耗时较长，练习时应先核对当前容器版本。
- 已核对：`docker compose exec -T postgres psql ... checkpoints` 的查询格式在实际数据库返回同 Run ID 的 Checkpoint 记录；`GET /runs/{id}` 能看到 `waiting_approval` 与 `approval.status=pending`，此时下载返回 409。
- 已核对：容器 Run `49a84d21-6b43-4f90-8307-2166fa53c179` 在 `docker compose --profile app stop worker` 后通过本页所示 JSON 提交批准，状态留在 `queued`；执行 `docker compose --profile app start worker` 后变为 `completed`，审批为 `approved`，仍只有 2 个 Step。相同决定重试返回 `accepted=false`，相反决定返回 409。
- 已核对：浏览器实际下载 XLSX 后用 `openpyxl` 读取，批准标记、Run ID 和业务数值与工具快照一致；`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval` 实际通过，数量见 [M3 开发报告](../../tasks/M3_APPROVAL_WORKFLOW.md)。
- 未逐项执行：本练习的每一条 `curl` 和 SQL 命令并非都按展示顺序单独运行；相同接口与状态已通过等价的本机、容器和浏览器路径验证。正式审批权限、真实模型与生产数据仍不适用本练习。
