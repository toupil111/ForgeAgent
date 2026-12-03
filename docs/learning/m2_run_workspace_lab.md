# M2 学习练习：从浏览器追踪一次模拟 Agent Run

对应任务：`tasks/M2_RUN_WORKSPACE.md`。这份练习围绕基础交互页和 M1 Run API；请先完成 `docs/learning/m1_agent_loop_lab.md`。下面的“观察一次模拟运行”仍走 `echo` 工具，每次提交都是独立的单轮任务。生产日报 Tool 的练习见 [m2_production_tool_lab.md](m2_production_tool_lab.md)。

## 学习目标

完成后，你应能解释浏览器如何创建 Run、接收命名 SSE 事件、查询最终步骤；能说明取消为何以服务端状态为准；能区分页面临时状态与 PostgreSQL 中的任务记录。

## 练习一：打开可运行的页面

在仓库根目录启动完整本地应用：

```bash
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

预期：Compose 启动 PostgreSQL、Redis、API、Worker 和 Web；`/api/ready` 返回 `ready`。打开 `http://127.0.0.1:18080`，确认页面显示 API 连接状态、输入框和发送操作。若刚修改过前端源码，需重新构建 Web 镜像才能在容器页面看到新版本。对照阅读 `frontend/src/App.vue` 和 `infra/docker/nginx.conf`，找出页面与同源 `/api` 代理的关系。

## 练习二：让一次 Run 走完整条链路

在页面输入“观察一次模拟运行”，发送后记下 Run ID。观察状态、事件、步骤与最终回答。预期最终状态为 `completed`，工具步骤和模型步骤各一条；最终回答是“演示工具返回：观察一次模拟运行”。事件顺序应为 `run_queued`、`run_started`、`tool_started`、两次 `step_recorded`、`run_completed`。这些事件的 ID 全局递增，不要求针对当前 Run 从 1 开始或连续。

用页面显示的 Run ID 查询服务端记录，把下方的 `实际RunID` 替换为该 ID：

```bash
curl -fsS "http://127.0.0.1:18000/runs/实际RunID" | python3 -m json.tool
```

预期：`status` 为 `completed`，`steps` 有两项，`result` 与页面回答一致。对照 `frontend/src/api/runs.ts`、`frontend/src/composables/useRunWorkspace.ts` 和 `backend/apps/api/forgeagent_api/runs.py`：页面的 `step_recorded` 事件仅说明某步骤已记录，完整步骤来自 `GET /runs/{id}`。

## 练习三：检查输入、取消与连接边界

运行下面的命令生成一段超长输入，复制结果粘贴到页面：

```bash
python3 -c 'print("测" * 501)'
cd frontend && npm run test
```

预期：超过 500 字的内容无法成功创建 Run；前端测试检查创建、终态刷新、取消与连接清理。再输入正常内容并尝试在任务完成前取消。由于 `echo` 执行很快，取消请求到达时 Run 可能已经是 `completed`：页面应展示服务端返回的真实状态，不应凭按钮点击就显示 `cancelled`。稳定的排队取消练习见 `docs/learning/m1_agent_loop_lab.md`。

刷新浏览器，观察页面不会恢复此前的聊天记录。数据库仍保留 Run；页面当前只管理正在查看的这一次任务，没有会话列表或多轮上下文接口。

## 自检与参考答案

1. **为什么收到终态事件后还要查询 Run？** SSE 事件只含执行摘要；完整步骤和最终结果以服务端 Run 记录为准。
2. **为什么终态要关闭 EventSource？** 服务端正常结束 SSE 后浏览器可能自动重连，导致不必要的重复请求。
3. **为何取消按钮点下后未必显示 cancelled？** Worker 可能先完成，服务端状态转换按数据库顺序决定；页面应遵从取消接口与最终查询返回的状态。
4. **这个页面能处理任意生产 KPI 问题吗？** 目前只能用 `生产日报 YYYY-MM-DD [产线ID]` 的固定演示命令查询模拟数据；普通文字仍走 `echo`。这不代表真实模型已能理解任意生产问题。

完成后记录一次 Run ID、最终状态、步骤数、事件顺序，以及你观察到的一处 UI 与服务端数据的对应关系。勿把演示页面开放到公网：当前 Run API 尚无登录和租户隔离。
