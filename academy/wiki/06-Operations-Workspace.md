# 第 06 课：从单个 Run 到运营工作台

[课程地图](Course-Map.md) · [上一课：Context Builder](05-Context-Builder.md) · [返回首页](Home.md)

> 源码基线是完整 M4 提交 [`6c5a8cc`](https://github.com/toupil111/ForgeAgent/commit/6c5a8cc)。第 00–04 课的实验使用 M4.1 课程分支；本课须运行 M4 代码。ForgeAgent 当前仍是本地模拟环境，没有正式登录、租户隔离或主管授权。

## 学完要能回答

1. 为什么全局待办需要在服务端筛选，然后分页？
2. 点击“复核记录”后，页面为什么还要重新读取 Run？
3. 报告列表出现一条记录，是否意味着 Excel 已保存或已正式签发？
4. 配置页中的 Tool 名称和参数 Schema 来自哪里？`configured` 又能证明什么？

前置知识：[第 03 课](03-Approval-and-Recovery.md)的审批状态和[第 04 课](04-Session-not-Memory.md)的 Session/Run 关系。练习需要 Python 3.11+、Node.js 20.19+、npm 和 Docker Desktop。

## 准备可复现的 M4 环境

尚未克隆仓库时，先按[课程地图](Course-Map.md)获取代码。已有仓库先保存未提交的修改，再在根目录运行。固定在实现提交，可以避免以后分支继续更新时实验结果漂移；该提交早于本课文档，实验期间继续在 GitHub 的课程分支阅读课文：

```bash
git fetch origin codex/m4-workspace-completion
git switch --detach 6c5a8cc
git rev-parse --short HEAD
test -f .env || cp .env.example .env
make install
make compose-up
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

预期 `git rev-parse` 输出 `6c5a8cc`，最后一条返回包含 `"status":"ready"` 的 JSON。浏览器打开 `http://127.0.0.1:18080`。从 M4.1 切换过来时必须运行 `make install`，让本地 Python 安装包含 M4 新增包；只有此前已在同一 M4 提交执行过安装，才可跳过。只运行这套容器 Worker，避免另一版本的本机 Worker 领取同一 Redis 队列任务。

## 先预测，再看数据流

想象两个不同会话各有一条待审批的生产分析。你在全局待办里批准其中一条。请先写下三个预测：另一条会不会消失？批准前后报告列表分别有什么？在配置页看到 `configured`，能否推断 Worker 健康？

```mermaid
flowchart LR
    DB[(runs / approvals / run_steps)] --> Query[PostgresOperationsStore]
    Query --> List[审批与报告列表 API]
    List --> UI[Vue 运营视图]
    UI -->|复核| Detail[GET /runs/id]
    UI -->|决定| Decide[POST /runs/id/approval]
    Decide --> DB
    UI -->|下载| Download[GET /runs/id/report.xlsx]
    Download -->|重新校验状态与快照| DB
```

这三个视图各有一个明确边界：

| 视图 | 读什么 | 不能据此推断什么 |
| --- | --- | --- |
| 审批 | 已保存的 Run 与 Approval；服务端先按状态筛选，再以创建时间和 Run ID 倒序分页 | 列表项是某一时刻的快照，不能代替决定时的状态校验 |
| 报告 | 已完成、审批可交付、具有有效且有数据的分析 Tool 快照的 Run | 列表不是持久 Report 表，也不是正式签发记录 |
| 配置 | 当前装配的规则演示 Agent 和三个只读 Tool 的声明 | `configured` 不代表 Worker 在线，也不代表可修改配置 |

对照[只读查询实现](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/packages/platform_services/workspace/queries.py)、[运营 API](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/apps/api/forgeagent_api/operations.py)和[Vue 视图](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/frontend/src/views/OperationsView.vue)：`/operations` 是 API 内部路径，经容器 Web 的同源代理后，浏览器访问的是 `/api/operations`。

## 实验一：全局待办与筛选游标

在页面的“工作台”新建两个会话，分别输入 `生产分析 2026-12-01 A`。等两轮均显示“等待审批”，记下两个完整 Run ID。打开顶部“审批”，保持“待处理”筛选；按 Run ID 找到两条记录，历史待办较多时点击“加载更多”。点击其中一条“复核记录”，观察保存的模型草稿和 Tool 步骤，再先不要批准。

在项目根目录运行以下命令。`limit=1` 故意让两个待办分成两页；如果本地还有其他待办，继续翻页并用 Run ID 辨认：

```bash
COURSE_APPROVAL_PAGE=$(curl -fsS 'http://127.0.0.1:18080/api/operations/approvals?status=pending&limit=1')
printf '%s\n' "$COURSE_APPROVAL_PAGE" | python3 -m json.tool
COURSE_APPROVAL_CURSOR=$(printf '%s\n' "$COURSE_APPROVAL_PAGE" | python3 -c 'import json,sys; print(json.load(sys.stdin)["next_cursor"])')
curl -fsS -G --data-urlencode 'status=pending' --data-urlencode 'limit=1' --data-urlencode "cursor=${COURSE_APPROVAL_CURSOR}" 'http://127.0.0.1:18080/api/operations/approvals' | python3 -m json.tool
curl -sS -o /dev/null -w '%{http_code}\n' -G --data-urlencode 'status=approved' --data-urlencode 'limit=1' --data-urlencode "cursor=${COURSE_APPROVAL_CURSOR}" 'http://127.0.0.1:18080/api/operations/approvals'
```

预期前两页各有一条 `approval_status=pending`、`status=waiting_approval`；第一条响应的 `next_cursor` 有值。最后一条应打印 **422**：游标绑定 `pending` 筛选，不能拿去请求 `approved`。审批表中即使夹着已批准记录，服务端仍先按 `pending` 筛选再分页；[真实 PostgreSQL 集成测试](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/tests/integration/test_operations_store.py)专门用“两条待审、一条已批”验证了这一点。

列表只帮你找到任务。页面点击“复核记录”时会重新 `GET /runs/{id}`；只有最新 Run 为 `waiting_approval` 且审批为 `pending` 才显示决定按钮。提交决定走原有[审批端点](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/apps/api/forgeagent_api/runs.py)，服务端还会校验当前状态，因此页面按钮本身不是授权边界。

## 实验二：从待审草稿到可下载报告

选择刚才复核的其中一条 Run，把它的 ID 填到同一个终端：

```bash
COURSE_ANALYSIS_RUN_ID='替换为刚才复核的完整 Run ID'
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_ANALYSIS_RUN_ID}" | python3 -m json.tool
curl -sS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:18080/api/runs/${COURSE_ANALYSIS_RUN_ID}/report.xlsx"
```

预期 Run 有一条 `manufacturing_daily_analysis` Tool Step、一个模型草稿 Step，审批为 `pending`；下载返回 **409**。顶部“报告”此时不应出现这条 Run。然后回到“审批”页，按 Run ID 重新找到该条记录并点击“复核记录”，再点击“批准交付”。切换视图会关闭先前打开的复核面板。待办筛选应移除这条 Run，另一条仍在；Worker 完成后，“报告”视图出现新条目。若刚批准完仍看到 `queued` 或 `running`，等 Worker 处理后刷新。

```bash
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_ANALYSIS_RUN_ID}" | python3 -m json.tool
curl -fsS 'http://127.0.0.1:18080/api/operations/reports?limit=50' | python3 -c 'import json,sys; d=json.load(sys.stdin); [print(i["run_id"], i["status"], i["approval_status"], i["download_url"]) for i in d["items"]]'
curl -sS -o /dev/null -w '%{http_code} %{content_type}\n' "http://127.0.0.1:18080/api/runs/${COURSE_ANALYSIS_RUN_ID}/report.xlsx"
```

预期 Run 最终为 `completed`、审批为 `approved`；报告列表包含该 Run，下载为 **200** 和 XLSX MIME 类型。报告条目的 `download_url` 指向原有 `/api/runs/{id}/report.xlsx`。它根据保存的分析快照即时生成文件；列表和下载请求之间若状态改变，下载端点仍会独立复核。旧 M2 历史 Run 若没有审批记录，可能以 `approval_status=null` 出现在报告列表，这只是历史演示兼容，不表示主管批准。

阅读[下载端点](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/apps/api/forgeagent_api/runs.py)后，再回答：如果用户直接猜出一条待审批 Run 的下载 URL，页面隐藏按钮能阻止请求吗？实际阻止它的是哪一处服务端判断？

## 实验三：配置目录是运行能力说明

打开顶部“配置”，展开三个 Tool 的参数 Schema。再运行：

```bash
curl -fsS http://127.0.0.1:18080/api/operations/catalog | python3 -c 'import json,sys; d=json.load(sys.stdin); print("Agent:", d["agents"][0]["id"], d["agents"][0]["status"]); [print("Tool:", t["name"], "只读:", t["read_only"], "必填:", t["input_schema"].get("required", [])) for t in d["tools"]]'
```

预期是 `manufacturing_demo`、`configured`，以及 `echo`、`production_daily_kpis`、`manufacturing_daily_analysis` 三个只读 Tool。`echo` 的必填参数为 `text`，两个制造 Tool 的必填参数为 `production_date`。[目录构造代码](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/apps/api/forgeagent_api/demo_catalog.py)直接从真实 Tool 类读取名称和 Pydantic 参数 Schema；描述文字由 API 层编写。目录只展示已装配能力，没有配置写入、真实 LLM 选择或版本发布接口。Agent 只支持固定命令与受限的“那昨天呢？”跨轮规则。

## 自检与参考答案

<details><summary>1. 为什么审批页换筛选条件后要从第一页开始？</summary>

分页游标编码了筛选状态；跨筛选复用会返回 422。页面切换筛选时清空旧条目、游标与复核选择，再请求新条件的第一页。

</details>

<details><summary>2. 批准后报告列表没立即出现，是不是批准失败？</summary>

不一定。批准决定先保存，Run 可短暂为 `queued/running`；Worker 完成后才满足报告列表的 `completed` 条件。读取 Run 详情和事件，区分“决定已记录”和“执行已完成”。

</details>

<details><summary>3. 报告列表与 Excel 文件各保存在哪里？</summary>

列表是对 `runs`、`approvals` 和已保存 `run_steps` 的只读投影；当前没有持久 Report 实体。下载端点校验 Run、审批与分析快照，再在内存中生成 Excel 响应。

</details>

<details><summary>4. 页面上显示“批准交付”就等于有主管授权吗？</summary>

不等于。M4 没有正式用户身份、租户与业务数据范围校验；当前决定只用于本地演示。未来授权须由服务端在列表、详情、审批写入和下载各入口执行。

</details>

## 证据、验证范围与后续

这节课依据[M4 收尾报告](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/tasks/M4_COMPLETION.md)：该次集成执行了 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建，并在真实容器验证审批前下载 409、批准后报告列表与 XLSX 下载，以及浏览器三视图。具体资格和错误游标见[运营查询测试](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/tests/integration/test_operations_store.py)与[API 测试](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/backend/tests/unit/test_operations_api.py)。本课写作时再次读取本地 `/api/ready`、审批/报告列表、目录与两个错误参数响应；上面创建两轮并批准的操作是**供你复现的练习**，不是本课写作时新执行的浏览器验收。

在学习笔记中画一条“发现待办 → 复核 Run → 保存决定 → Worker 完成 → 列出报告 → 下载重新校验”的路径，并给每一步标出负责的模块。下一阶段要设计正式身份与租户边界、配置治理和报告留存；这些在 M4 尚未实现，详见[开发计划](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/docs/DEVELOPMENT_PLAN.md)。
