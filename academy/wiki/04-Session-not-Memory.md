# 第 4 课：会话历史为什么不等于模型记忆

[课程地图](Course-Map.md) · [上一课：审批与恢复](03-Approval-and-Recovery.md) · [下一课：Context Builder](05-Context-Builder.md)

> 本课以 M4.1 实现提交 [`facae13`](https://github.com/toupil111/ForgeAgent/commit/facae13) 为源码基线。下方操作针对当前 M4.1 本地容器。Session 能保存多轮 Run；当前模拟模型仍只读取本轮固定命令。

## 学完要能回答

1. Session、Run、Step、Event 分别记录什么？
2. 浏览器展示了两轮，为什么第二轮仍可能完全不理解第一轮？
3. 网络超时后重试，怎样避免创建重复轮次？
4. 历史事件和实时 SSE 都收到同一事件时，页面怎样避免显示两次？

前置条件：完成[第 1 课](01-Run-Lifecycle.md)，了解一次 Run 的状态和事件；按[课程地图](Course-Map.md)启动 M4.1 容器。

## 先预测现象

在同一会话连续发送 `生产日报 2026-12-01 A` 和 `那昨天呢？`。先写下你的预测：第二轮会自动查询哪一天的日报，还是原样回传这句话？刷新浏览器后，你预计两轮还在吗？

把预测与下面的源码和实验结果对照。**页面保存历史**与**模型把历史纳入输入**是两条独立需求，不能凭聊天界面推断模型已有记忆。

## 从代码看数据流

```mermaid
flowchart LR
    UI[Vue 会话工作台] --> API[Session API]
    API --> Session[(sessions)]
    API --> Run[(runs: session_id / turn_index)]
    API --> Queue[Redis: Run ID]
    Queue --> Worker[Worker]
    Worker --> Model[固定规则模拟模型: 本轮 prompt]
    Worker --> Event[(run_steps / run_events)]
    Event --> UI
```

- [`0004_sessions` 迁移](https://github.com/toupil111/ForgeAgent/blob/facae13/backend/migrations/versions/0004_sessions.py) 为 Run 增加 `session_id`、`turn_index`、`client_turn_id`。旧 Run 的这些字段可为空。
- [会话仓库 `create_run`](https://github.com/toupil111/ForgeAgent/blob/facae13/backend/packages/platform_services/conversations/repository.py) 锁定 Session，先查客户端键，再确认当前没有活动 Run，最后分配轮次并在同一事务写入 Run 与首事件。
- [会话应用命令](https://github.com/toupil111/ForgeAgent/blob/facae13/backend/packages/platform_services/conversations/application.py) 在数据库提交后投递 Redis。投递失败时，已经保存的 `queued` Run 由 Worker 恢复扫描补投。
- [前端会话状态](https://github.com/toupil111/ForgeAgent/blob/facae13/frontend/src/composables/useSessionWorkspace.ts) 恢复选中会话、读取轮次，并在切换时废弃旧响应；[Run 状态](https://github.com/toupil111/ForgeAgent/blob/facae13/frontend/src/composables/useRunWorkspace.ts) 从数据库读取历史事件，再接 SSE，按事件 ID 去重。
- [模拟模型](https://github.com/toupil111/ForgeAgent/blob/facae13/backend/apps/worker/forgeagent_worker/manufacturing_demo.py) 按当前输入匹配固定命令。检查它的接口和调用处：没有读取 `sessions` 或前一轮 `runs` 的逻辑。

这里的数据库约束解决的是**顺序和重试**：`(session_id, turn_index)` 与 `(session_id, client_turn_id)` 唯一，部分唯一索引限制同一会话同时有一个 `queued/running/waiting_approval` Run。它们不会自动给模型添加上下文。

## 动手一：观察两轮历史与模型边界

打开 `http://127.0.0.1:18080`，创建会话并发送 `生产日报 2026-12-01 A`。第一轮完成后发送 `那昨天呢？`。选中第二轮，展开 Tool Step；随后刷新页面，再切回第一轮检查其步骤和事件。

预期结果：第一轮返回 A 产线计划 180、实际 170、一次合格 161、停机 30 分钟；第二轮 Tool 名是 `echo`，回答只是本轮文字。刷新后两轮仍可选择，旧轮的步骤与事件来自服务端。这个实验同时说明：**历史持久化已实现，跨轮理解尚未实现**。

如果想直接查看 API，先从页面执行记录中复制第二轮完整 Run ID，再在同一个终端运行：

```bash
COURSE_SECOND_RUN_ID=替换为第二轮完整RunID
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_SECOND_RUN_ID}" | python3 -m json.tool
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_SECOND_RUN_ID}/events/history" | python3 -m json.tool
```

在第一条响应中找 `steps` 的工具项，预期 `payload.name` 为 `echo`。第二条响应含有已保存事件及 `next_after_id`。事件 ID 是续读游标；历史分页与 SSE 交接时可能拿到相同事件，所以前端按 ID 合并。

## 动手二：用同一个客户端键重试

下面命令在项目根目录、**同一个终端**运行，只创建本地演示会话和 Run。用 Python 标准库生成 UUID，无需额外安装 `jq`。

```bash
COURSE_SESSION_ID=$(curl -fsS -H 'Content-Type: application/json' -d '{"title":"M4 幂等练习"}' http://127.0.0.1:18080/api/sessions | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
COURSE_TURN_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
COURSE_RUN_URL="http://127.0.0.1:18080/api/sessions/${COURSE_SESSION_ID}/runs"
COURSE_BODY="{\"prompt\":\"生产日报 2026-12-01 A\",\"client_turn_id\":\"${COURSE_TURN_ID}\"}"
curl -fsS -H 'Content-Type: application/json' -d "$COURSE_BODY" "$COURSE_RUN_URL" | python3 -m json.tool
curl -fsS -H 'Content-Type: application/json' -d "$COURSE_BODY" "$COURSE_RUN_URL" | python3 -m json.tool
```

预期两次响应的 `id` 和 `turn_index` 相同。`status` 可以不同：Worker 可能在两次请求之间把 Run 从 `queued` 推进到 `completed`。如果保留 `client_turn_id` 却改写 `prompt`，服务端返回 409；若使用新键且前一轮仍活动，服务端也返回 409。两种冲突原因不同，应结合请求内容判断。

## 自检与答案

1. **一条 Session 是否等于一个 Run？** 否。Session 组织多轮；每轮有独立 Run ID、状态、步骤与事件。
2. **为什么刷新后还能看见历史？** 会话和 Run 保存在 PostgreSQL；浏览器本地只记住当前选中的会话 ID，打开时再从 API 加载权威记录。
3. **为什么 `那昨天呢？` 不会查询前一轮的日期？** 当前模型接口只拿本轮输入，尚无 Context Builder 选取并注入历史。
4. **重复提交时该比较哪些字段？** 比较 Run `id`、`session_id` 和 `turn_index`；`status` 是持续变化的运行状态。
5. **一次会话可以同时等待两份审批吗？** 当前约束不允许；`waiting_approval` 属于活动状态，下一轮须等待该轮到终态。

## 证据与下一步

[M4.1 开发报告](https://github.com/toupil111/ForgeAgent/blob/6d4bc4c/tasks/M4_SESSION_WORKSPACE.md)记录了真实 PostgreSQL 集成测试 19 项、前端测试 23 项，以及容器 API 和浏览器验收。测试见[会话存储测试](https://github.com/toupil111/ForgeAgent/blob/facae13/backend/tests/integration/test_sessions_store.py)与[前端状态测试](https://github.com/toupil111/ForgeAgent/blob/facae13/frontend/src/composables/useSessionWorkspace.test.ts)。这些证据验证了本地模拟链路；`make eval` 的 4 个样本只核对固定命令与审批门槛，**没有评估真实模型的上下文质量**。

请在学习笔记中先写出一个你希望 Context Builder 回答的跨轮问题和可观察的验收条件。随后进入[第 05 课](05-Context-Builder.md)，对照 M4.1 与完整 M4 的实际结果，核查哪些历史被选择、怎样限制长度、怎样标注来源。
