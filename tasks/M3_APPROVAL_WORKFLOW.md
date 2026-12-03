# M3 报告审批工作流与故障恢复

状态：Done（本地演示审批）

## 目标与边界

有数据的 `生产分析` Run 在生成分析快照和草稿回答后，进入人工审批。批准后完成 Run 并开放 Excel 下载；拒绝后以 `rejected` 终止并保留审计事件。无数据分析、原生产日报和回声任务沿用现有直接完成路径。

这一阶段的审批人是服务端标记的 `local_demo_reviewer`，只供绑定本机的学习环境演示。项目仍无登录、租户和权限系统，不把这个操作称为正式主管授权。Excel 继续由 Run 的 Tool Step 快照即时生成；批准标记由服务端审批记录决定。

## 验收标准

1. LangGraph 用 PostgreSQL Checkpoint 保存审批节点的 `interrupt`，并用相同 Run ID 的 thread 恢复；Harness Core 仍负责 Agent Loop、Tool Registry、Step 和 Event。审批节点在 `interrupt` 前不产生外部副作用。
2. 有数据分析依次出现 `running → waiting_approval → queued/running → completed`，拒绝路径为 `waiting_approval → rejected`。批准前下载返回 409；批准后工作簿写明“本地演示审批已通过”。旧的已完成 Run 不伪造审批记录。
3. 审批决定由 PostgreSQL 条件事务持久化。同一决定重试不创建第二条决定或事件；相反决定、取消后决定返回 409。等待审批时可以取消，取消后无法继续。
4. Worker 重启后可从 PostgreSQL 权威状态和 LangGraph Checkpoint 继续：重复队列消息不重复执行已保存的分析 Step；队列投递失败时扫描待处理 Run；过期的运行租约可由新 Worker 领取，旧 Worker 失去写入权。
5. 当前页面显示草稿分析、审批等待、批准/拒绝按钮和最终状态；按钮明确标为本地演示。审批中的 Run 保持 SSE 连接，批准或拒绝事件在时间线可见。

## 实施计划：文件、依赖和顺序

1. 研究 `docs/research/m3_langgraph_interrupt_checkpoint.md` 核对 API。`backend/pyproject.toml` 加入兼容范围内的 `langgraph`、`langgraph-checkpoint-postgres` 和 `psycopg`；新增 `harness_core/workflows` 图，只编排审批、分支和 Checkpoint，不调用制造业务服务。
2. `backend/migrations/versions/0003_approval_workflow.py` 新增审批表、Run 状态约束和执行租约。`PostgresRunStore` 提供等待审批、决定、取消、恢复扫描与带租约的运行写入；事务内写对应事件。`AgentLoop` 在分析草稿后可延迟终结，恢复时读取已持久 Step 以免重复调用只读 Tool。
3. Worker 只在实际 Tool 结果 `found=true` 时进入审批图；用持久 Checkpoint 判断初次中断、审批恢复和崩溃后的补偿。API 增加审批决定入口，保持 HTTP 请求短暂；下载从服务端审批快照取得标记。前端增加最小审批控件，不在页面计算 KPI 或决定状态迁移。
4. 测试覆盖图中断/恢复及节点重放、PostgreSQL 审批事务和租约竞态、API 决定冲突、Worker 恢复、前端行为以及真实 Compose 端到端。同步 PRD、架构、数据库、ADR、测试策略、README、学习练习与开发日志。

## 关键风险和验证重点

- LangGraph Checkpoint、业务表和 Redis 队列是不同事务边界。Worker 必须按 Run 状态、审批决定和 Checkpoint 补偿中间崩溃窗口；不能把单次入队当作交付保证。
- 恢复时 `interrupt` 所在节点会从开头重跑。这个节点不放 Tool 调用、状态写入或对外发送动作；Tool 当前只读，未来写工具还需业务幂等键。
- 租约过期与活跃 Worker 可能相遇。领取者使用数据库租约令牌，旧执行者的 Step、Event、终态写入必须被拒绝；本地演示仍需验证两 Worker 并发行为。
- 目前没有正式认证、租户隔离、持久报告实体、签发与下载审计。M3 页面和工作簿应明确“本地演示”，不能让用户误以为已经具备生产审批权限。

## 开发报告

### 任务与实现

- 目标：有数据的分析 Run 先生成只读业务快照和草稿，在 LangGraph 的 PostgreSQL Checkpoint 处中断；本地演示审核者批准或拒绝后恢复对应分支。无数据分析、日报和回声继续直接完成。
- 修改：新增 `approvals` 表、Run 审批状态和 Worker 租约；新增纯 LangGraph 审批图、决定 API、前端审批控件和已批准的 Excel 标记。Worker 用已保存 Step 恢复 Agent 观察值，用 PostgreSQL advisory lock 串行化同一图线程，用租约心跳与扫描补投遗失的队列消息。
- 关键决策：审批决定先在业务表事务中保存，批准和拒绝均将 Run 入队；Worker 恢复图后写 `completed` 或 `rejected`。图中断节点前不执行外部副作用。当前审核者统一由服务端标为 `local_demo_reviewer`，页面与工作簿均注明本地演示。

### 实际验证

- `make lint`、`make typecheck`、`git diff --check` 通过；`npm run build` 通过。
- `make test`：后端 102 项通过、14 项数据库集成测试按默认配置跳过；前端 13 项通过。`make test-integration`：真实 PostgreSQL 14 项通过，覆盖审批/取消竞态、重复决定、Worker 租约接管、跨 Saver 重建恢复、图锁中旧 Worker 失租，以及图已完成但 Run 未终结的崩溃窗口。
- `make eval`：4/4 个确定性演示黄金样本通过，核对工具路由、参数、真实只读 Tool 结果、审批门槛和答案事实。这不衡量真实 LLM 的质量、延迟或成本。
- 本机 API/Worker：Run `c45483ec-2f7c-4d40-829f-b658386c313f` 进入 `waiting_approval` 且保存 2 个 Step；批准前下载 409，批准后为 `completed`，Excel 标记“本地演示审批已通过”，重复相同决定 `accepted=false`，相反决定 409。拒绝 Run `5043c3d2-2754-42a0-8b3e-dd7a847fdbbd` 最终 `rejected` 且不能下载；取消 Run `eaf35902-e1e3-4195-898f-715ace4ba1d9` 的审批也变为 `cancelled`；无数据 Run `775b2d6b-bbe7-4acd-a5ef-2e7cd3a15a8c` 直接完成、没有审批记录。
- Compose 镜像重建并启动 API、Worker、Web，Web 代理 `/api/ready` 返回 200。容器 Run `b51cabd7-c622-4baa-9295-aa52ada11c58` 由 `waiting_approval` 经批准到 `completed`，仍只有原来 2 个 Step；通过 Web 代理下载的 XLSX 含对应 Run ID 和批准标记。
- 按学习练习在容器 Run `49a84d21-6b43-4f90-8307-2166fa53c179` 停于 `waiting_approval` 后停止 Worker，提交批准时 Run 留在 `queued`、审批为 `approved`；重启 Worker 后它读取原 Checkpoint 并到 `completed`，Step 仍为 2 个。
- Playwright 在本地开发页提交 Run `b72a3682-4e83-4652-bd5f-2b2d8331abf0`，看到待审批草稿和 6 条事件；批准后页面显示完成、9 条事件和下载入口，实际下载 XLSX。用 `openpyxl` 读取该浏览器文件，确认 Run ID、实际产量 170、缺陷 9、设备可用率 0.9688 和批准标记。390px 手机视口无横向溢出；在该视口拒绝 Run `740d9073-d549-4e09-97ab-dd8380484eae` 后页面显示 `rejected` 和 9 条事件，没有下载入口。
- `docs/learning/m3_approval_workflow_lab.md` 的启动、数据库 Checkpoint 查询、审批请求和下载示例已按当前项目核对；`checkpoints` 表对已批准 Run 查询到 5 条记录。上述演示使用同一套本地模拟数据。

### 风险与后续

- 现在没有登录、租户、角色、正式审批授权、报告实体、签发与下载审计；只可在本机学习环境演示。
- `BLPOP` 本身仍无 ACK；补偿扫描以 30 秒安静期识别遗漏或过期 Run，因此依赖故障后的恢复不是即时的。当前只读 Tool 可以安全复算；未来写入外部系统必须设计业务幂等键。
- LangGraph Checkpoint 与业务审批仍是不同事务。已用检查点重建、租约与图锁覆盖关键崩溃窗口；真实生产环境还需要故障注入、长期运行观测及多实例压测。真实 LLM 质量评估尚未开展。
