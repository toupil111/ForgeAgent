---
title: "M5.3 练习：从一条 Run 读懂 Trace 与 Span Link"
status: reviewed
related_commit: f61b204
related_issue: ../../tasks/M5_OBSERVABILITY_FOUNDATION.md
source_files:
  - backend/apps/api/forgeagent_api/main.py
  - backend/apps/api/forgeagent_api/sessions.py
  - backend/apps/worker/forgeagent_worker/main.py
  - backend/packages/harness_core/observability/tracing.py
test_files:
  - backend/tests/unit/test_observability.py
  - backend/tests/unit/test_worker_tracing.py
  - backend/tests/integration/test_tenant_api_boundary.py
---

# M5.3 练习：从一条 Run 读懂 Trace 与 Span Link

本练习基于实现提交 `f61b204`；涉及的制造数据和模型决策均为本地演示。先读 [M5.3 任务](../../tasks/M5_OBSERVABILITY_FOUNDATION.md)和 [架构时序](../ARCHITECTURE.md#m53-api-到-worker-的运行追踪)，再动手验证。

## 学完要能解释

1. HTTP 请求跨度、Run 创建起点和 Worker 执行跨度为什么属于不同的 Trace，以及它们如何用 Link 与 Run ID 关联。
2. `waiting_approval` 到 `completed` 为什么产生两次 Worker 尝试，而不是一个覆盖人工等待时间的长跨度。
3. `run_events`、`audit_events` 与 OpenTelemetry 跨度分别回答什么问题。
4. 为什么日志和跨度只允许记录有限元数据，以及关闭 Collector 时业务应如何表现。

前置知识：完成 [M3 审批练习](m3_approval_workflow_lab.md)和 [M5.2 身份练习](m5_identity_tenancy_lab.md)；本地已完成依赖安装、数据库迁移和交互式管理员初始化。代码入口是 [API HTTP 跨度](../../backend/apps/api/forgeagent_api/main.py)、[会话 Run 创建](../../backend/apps/api/forgeagent_api/sessions.py)、[Worker 尝试](../../backend/apps/worker/forgeagent_worker/main.py)与 [TraceContext 封装](../../backend/packages/harness_core/observability/tracing.py)。

## 先预测一条分析 Run

在笔记里画四个框：`POST /sessions/{id}/runs` 的 HTTP 跨度、Run 创建起点、`Worker initial`、`Worker approval_resume`。预测每个框的 Trace ID 是否相同、两个 Worker 框分别结束于什么状态、它们的 Link 指向哪里。再预测“批准后还未下载 Excel”时 `approval_decided` 和 `report_generated` 各有几条。带着预测做下面的实验。

## 实验一：在本地生成可追踪的 Run

从仓库根目录运行；已有账号时跳过初始化，避免重复创建租户。只保留这一套 Worker，避免本机 Worker 与容器 Worker 争抢任务。

```bash
make compose-up
make migrate
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://otel-collector:4318/v1/traces docker compose --profile app --profile observability up -d --build --wait
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/api/ready
```

预期最后一行是 **200**。还没有本地账号时，在交互式终端执行 `docker compose --profile app exec api python -m platform_services.identity.bootstrap`，按提示输入管理员信息；密码不要放进命令参数、笔记或截图。打开 `http://127.0.0.1:18080` 登录，创建会话并输入固定演示命令 `生产分析 2026-12-01 A`。记下页面显示的完整 Run ID，等待进入待审批，再从“审批”页批准，直到状态为 `completed`。不要在本练习输入真实生产内容。

## 实验二：按 Run ID 找两次执行

只把非敏感的 Run ID 放入终端变量，替换下方占位符：

```bash
LESSON_RUN_ID='替换为页面上的完整 Run ID'
docker compose logs --since 30m worker | rg -F -- "$LESSON_RUN_ID"
docker compose logs --since 30m otel-collector | rg -n -C 12 -F -- "$LESSON_RUN_ID"
```

Collector 使用批量导出，刚完成时可能要等几秒再查看。正常情况下，Worker 的 JSON 日志有 `run_attempt_started` 和 `run_attempt_finished` 两组，`attempt` 分别为 `initial` 与 `approval_resume`；第一组结束于 `waiting_approval`，第二组结束于 `completed`。若发生重试，可能出现更多组。Collector 中搜索同一 `run.id`，找到 `forgeagent.session_run.create`、`forgeagent.queue.enqueue`、两条 `forgeagent.worker.attempt`，以及初次执行的 `forgeagent.model.decide`、`forgeagent.tool.invoke`。两个 Worker 尝试各有自己的 Trace ID；展开它们附近的 `Links`，两条 Link 应指向相同的 Run 创建起点。审批请求另有 `forgeagent.approval.decide`，可用 Run ID 找到。

项目 HTTP 跨度没有 `run.id`。在 `forgeagent.session_run.create` 的 `Links` 中找到指向 HTTP 请求的 Trace ID，再用该 ID 搜索 Collector：

```bash
LESSON_HTTP_TRACE_ID='替换为创建跨度 Link 中的 HTTP Trace ID'
docker compose logs --since 30m otel-collector | rg -n -C 12 -F -- "$LESSON_HTTP_TRACE_ID"
```

应找到 `forgeagent.http.request`，其 `http.route` 为 `/sessions/{session_id}/runs`；它与 Run 创建起点属于两个 Trace。

沿 [会话路由](../../backend/apps/api/forgeagent_api/sessions.py)读 `context=Context()`、`current_traceparent()` 和 `commands.create_run()`，再看 [会话仓库](../../backend/packages/platform_services/conversations/repository.py)如何把 `origin_traceparent` 与 Run 一同写入数据库。`GET /runs/{id}` 不返回此内部字段。最后看 [Worker](../../backend/apps/worker/forgeagent_worker/main.py)如何读取该值、构造 `Link`，并在每次领取时新建根跨度。正常 HTTP 请求跨度只记录方法、路由模板和状态码；异常只额外记录错误类型。浏览器提供的 `traceparent` 不能决定 Run 起点，也不能决定权限。

## 实验三：把运行过程、业务证据和性能轨迹分开

在已登录的同源浏览器标签分别打开以下路径，将 `{Run ID}` 换成刚才的完整 ID；浏览器会携带当前登录 Cookie，无需在终端复制 Cookie 或 CSRF Token：

```text
http://127.0.0.1:18080/api/runs/{Run ID}/events/history
http://127.0.0.1:18080/api/runs/{Run ID}/audit
```

预期事件历史里能找到排队、步骤、待审批、决定和完成等状态变化；实际事件种类以该 Run 的执行结果为准。审计列表在**尚未下载 Excel**时应有一次 `approval_decided`，没有 `report_generated`。回到工作台下载一次 Excel 后刷新审计列表，才应多一条 `report_generated`；它说明服务端生成了附件，不证明浏览器收到或打开文件。Collector 的跨度回答“哪段代码执行、耗时多久、哪次尝试出错”；它既不承担页面续读，也不构成审批的业务证据。可对照 [事件接口](../../backend/apps/api/forgeagent_api/runs.py)和 [审计存储](../../backend/packages/platform_services/audit/repository.py)。

## 实验四：核对隐私边界与故障降级

用公开的测试标记检查 URL 查询内容不会出现在 API 与 Collector 日志中。标记只是演示文本，绝不要用真实密钥做此实验。

```bash
curl -sS -o /dev/null -w '%{http_code}\n' 'http://127.0.0.1:18000/health?note=forgeagent-public-canary'
docker compose logs --since 2m api | rg -F -- 'forgeagent-public-canary'
docker compose logs --since 2m otel-collector | rg -F -- 'forgeagent-public-canary'
```

预期 HTTP 为 **200**；等 Collector 批量导出后，两次 `rg` 都不应找到标记（退出码 1）。[API 入口](../../backend/apps/api/forgeagent_api/main.py)关闭了会采集普通 `url.query` 和异常正文的框架默认遥测，项目跨度只写白名单字段；[JSON 日志格式器](../../backend/packages/harness_core/observability/json_logs.py)不格式化原始消息。这里核对的是这条路径和这个标记，不能替代正式的敏感数据审计。

对照 [M5.3 开发报告](../../tasks/M5_OBSERVABILITY_FOUNDATION.md)核对 Collector 断连验收记录：预期导出失败时 Run 仍可从待审批恢复到 `completed`；只有报告写出实际结果后才能把它当作验证证据。不必为此练习停止共享的本地 Collector；实际 Run 结果与导出是否成功属于两套不同的判断。可运行以下针对性测试，进一步核对损坏的旧 TraceContext、Worker Link、日志白名单和数据库起点字段：

```bash
(cd backend && ../.venv/bin/pytest tests/unit/test_observability.py tests/unit/test_worker_tracing.py -q)
(cd backend && FORGEAGENT_INTEGRATION=1 ../.venv/bin/pytest tests/integration/test_tenant_api_boundary.py -q)
```

第二条需要 PostgreSQL 已启动并完成迁移；测试会创建并清理临时租户。固定规则模型没有真实 LLM Token、成本或 Langfuse 记录，这些不能从现有跨度推断。

## 自检答案与学习记录

1. **四个框的 Trace ID 相同吗？** 不相同。HTTP 请求有自己的服务端跨度；Run 创建起点另开 Trace 并 Link 回 HTTP；首次执行和审批恢复各开新的 Worker Trace，二者的 Link 指向同一个 Run 创建起点。稳定检索键是 Run ID。
2. **为什么不把 Worker 恢复接成一个长父子跨度？** 人工审批等待不属于 Worker 实际执行时间。分开建跨度能分别计算尝试耗时，并显示哪次到达 `waiting_approval`、哪次到达 `completed`。
3. **三类记录有什么不同？** `run_events` 供状态回放和页面续读；`audit_events` 记审批决定或报告生成这类业务动作；Trace/Span 记跨进程执行关系、耗时和错误类型。三者不能互相代替。
4. **Collector 不可用意味着 Run 失败吗？** 不意味着。导出器故障只减少观测数据，业务状态仍由 PostgreSQL 和 Worker 的服务端流程决定。

最后在个人笔记写下一个 Run ID、两个 Worker `attempt` 的最终状态、它们 Link 的共同目标，以及你看到的一项不应进入跨度的内容。只记录演示 ID 与结论，不保存 Cookie、CSRF Token、密码、邮箱或真实业务输入。
