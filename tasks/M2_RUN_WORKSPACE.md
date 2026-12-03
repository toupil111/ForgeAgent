# M2 基础 Agent 交互页

状态：Done（M2 基础交互页）

## 背景与目标

M1 已有 Run API、异步 Worker 和 SSE 事件，但前端仍是 M0 环境状态页。按产品学习顺序提前实现基础交互页，让用户在浏览器提交一次模拟 Agent 请求、观察执行和读取结果。当前每次 Run 独立，模型只调用 `echo` 工具；本任务不声称已有多轮对话或真实大模型。

## 范围和验收标准

- [x] 用户输入 1–500 字后可创建 Run；提交中防重复，空输入或过长输入给出明确提示。
- [x] 页面展示用户输入、`queued/running/completed/failed/cancelled` 状态、命名 SSE 事件时间线、最终回答和步骤。
- [x] 可取消进行中的 Run；以服务端响应状态为准，终态时关闭事件连接并查询最终 Run。
- [x] 请求失败、流断线、再次发送和组件卸载能清理连接；旧 Run 事件不污染新 Run。
- [x] 保留 API 健康状态，桌面和手机布局可用，控件具备标签、键盘和焦点反馈。
- [x] Nginx 代理实时转发 SSE；质量检查、前端构建和浏览器端到端演示记录实际结果。

## 实施计划与文件

1. 在 `frontend/src/api/runs.ts` 集中定义 Run 数据契约和 HTTP 方法；在 `frontend/src/composables/useRunWorkspace.ts` 管理提交、事件流、取消、终态刷新与连接清理。
2. 将 `frontend/src/App.vue` 从 M0 状态页改为 ForgeAgent 基础交互页，沿用现有深色工业视觉语言，明确标注“单轮模拟 Agent”。不引入路由或状态管理依赖。
3. 更新 `infra/docker/nginx.conf`，避免 SSE 被代理缓冲；在 `frontend/src/App.test.ts` 验证提交、命名事件、取消、错误及连接清理。
4. 更新 PRD、架构、开发计划、测试策略、README、任务清单与开发报告；编写可跟做的交互页学习练习。

## 依赖、风险与测试

- 依赖现有 `/api` 同源代理，以及 `POST /runs`、`GET /runs/{id}`、取消和命名 SSE 事件。SSE 的 `step_recorded` 只含步骤摘要，完整步骤从 Run 查询获取。
- 事件 ID 全局递增，客户端须按 ID 去重；终态事件之后必须关闭连接，以免浏览器自动重连。取消与完成可能竞态，页面遵从服务端状态。
- 本机和容器 Worker 当前共用队列；验收时需确认处理任务的实例版本一致。当前前端不接 M2 生产 KPI Tool，业务结果在后续切片接入。
- 执行 `make lint`、`make typecheck`、`make test`、`make eval`、`npm run build`，用运行中的 API/Worker 做浏览器端到端检查，并在桌面与手机视口检查布局。

## 开发报告

- 实现：`frontend/src/api/runs.ts` 集中 Run 契约；`frontend/src/composables/useRunWorkspace.ts` 管理创建、命名 SSE、取消、终态查询和旧连接清理；`frontend/src/App.vue` 提供输入、回答、步骤与事件时间线。`infra/docker/nginx.conf` 关闭 API 代理缓冲。
- 验证：`make lint`、`make typecheck` 通过；`make test` 后端 23 项通过、3 项数据库集成测试按条件跳过，前端 7 项通过；`npm run build` 通过。`make eval` 只输出占位说明，尚无真实模型评估。此次没有修改数据库或 Agent 后端，未重复运行 PostgreSQL 集成测试。
- 浏览器：在 Vite `http://localhost:5174` 提交“观察一次模拟运行”，页面显示 `completed`、2 个步骤和 6 条有序事件；桌面与 390px 手机视口截图检查通过，没有明显遮挡或横向溢出。Web 镜像重建后，在容器页 `http://127.0.0.1:18080` 提交“容器页面验证事件流”，同样得到完成状态、2 步骤和 6 事件；Nginx `nginx -t` 通过，容器 API `/ready` 返回 ready。
- 验收时的限制：每个请求是独立的 `DemoModel → echo` Run；快速完成的模拟任务很难人工在页面上点击取消，取消与完成竞态由前端测试覆盖。该任务完成时尚无多轮上下文、真实模型或生产日报 Tool；日报 Tool 后续在 `tasks/M2_PRODUCTION_TOOL.md` 接入。POST 超时但服务端已创建 Run 时仍可能因重试产生重复任务，幂等键与失败恢复留在后续可靠性工作。
