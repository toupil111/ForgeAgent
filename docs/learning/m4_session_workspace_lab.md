# M4.1 学习练习：会话顺序、幂等与历史恢复

状态：已核对实现提交 `facae13` 与真实容器链路。对应任务：[M4.1 持久会话工作台](../../tasks/M4_SESSION_WORKSPACE.md)。以下演示行为使用 2026-12-01 的本地模拟数据。

## 学习目标与准备

完成后，你应能解释：Session 与 Run 的关系；为什么同一会话只允许一个活动 Run；客户端幂等键与数据库唯一约束分别保护什么；为什么历史事件装载和 SSE 要去重；页面显示多轮后，模型是否真的读到了前文。

先阅读 [M4.1 需求](../PRD.md#m41-持久会话工作台)、[架构](../ARCHITECTURE.md#m41-会话轮次与历史事件)和以下文件的相关函数：

1. `backend/packages/platform_services/conversations/repository.py`：`create_run` 如何锁会话、分配轮次、检查幂等键。
2. `backend/migrations/versions/0004_sessions.py`：唯一约束与活动 Run 部分索引。
3. `backend/packages/platform_services/conversations/application.py`：为什么先持久化再入 Redis 队列。
4. `backend/apps/api/forgeagent_api/sessions.py` 和 `runs.py`：会话与历史事件的 HTTP 协议。
5. `frontend/src/composables/useRunWorkspace.ts`：如何在切换 Run 时废弃旧请求，以及按事件 ID 去重。

在仓库根目录准备环境：

```bash
make compose-up
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

预期最后一条命令返回 `status=ready`。打开 `http://127.0.0.1:18080`。

## 练习一：区分会话与轮次

创建会话，输入 `生产日报 2026-12-01 A`。记录会话 ID 和 Run ID。待第一轮完成，再输入 `生产日报 2026-12-02 A`。预期同一会话出现第 1、2 轮：第一轮有 A 产线指标，第二轮明确无数据。选择旧轮次，检查保存的输入、结果、Tool Step 和事件；刷新页面，确认仍能回到会话并查看两轮。

用 API 核对轮次顺序，替换下面的占位 ID：

```bash
SESSION_ID=把页面中的完整会话ID放这里
curl -fsS "http://127.0.0.1:18080/api/sessions/${SESSION_ID}/runs" | python3 -m json.tool
```

预期 `items` 按 `turn_index` 从大到小排列，即 2 在 1 前。页面按对话顺序展示时可以重新排序；数据库轮次号才是顺序依据。若超过一页，响应的 `next_before_turn` 用作下一页 `before_turn` 参数。

## 练习二：观察审批阻塞与请求幂等

新建会话，输入 `生产分析 2026-12-01 A`。它会进入 `waiting_approval`。此时在同一会话尝试提交下一轮，预期页面阻止；即使绕过页面，服务端也返回 409。批准或拒绝后待原 Run 到终态，再提交新轮次，预期 `turn_index` 递增。

客户端键可用 API 单独观察。先创建一个新会话，并把返回 ID 填入变量；下面的 UUID 是本次练习固定的重试键，重复发送必须保持原输入：

```bash
curl -fsS -H 'Content-Type: application/json' -d '{"title":"幂等练习"}' http://127.0.0.1:18080/api/sessions
SESSION_ID=把上一条返回的完整会话ID放这里
CLIENT_TURN_ID=ee475070-5a2a-4e8c-9a36-225e67fcd175
curl -fsS -H 'Content-Type: application/json' -d "{\"prompt\":\"生产日报 2026-12-01 A\",\"client_turn_id\":\"${CLIENT_TURN_ID}\"}" "http://127.0.0.1:18080/api/sessions/${SESSION_ID}/runs"
curl -fsS -H 'Content-Type: application/json' -d "{\"prompt\":\"生产日报 2026-12-01 A\",\"client_turn_id\":\"${CLIENT_TURN_ID}\"}" "http://127.0.0.1:18080/api/sessions/${SESSION_ID}/runs"
```

预期两次响应的 Run ID 和 `turn_index` 相同。把第二次的 `prompt` 改掉、继续复用该键，预期 HTTP 409。这个键是提交重试的身份，不代表会话 ID 或 Run ID。另一个客户端键在当前 Run 活动时也会被拒绝；终态后可以创建下一轮。

## 练习三：历史展示不等于模型记忆

在一个会话里先输入 `生产日报 2026-12-01 A`，完成后再输入 `那昨天呢？`。预期第二轮的模拟模型走 `echo` 路径，只回传本轮文字，不会推断前一轮的日期和产线。打开第二轮的 Tool Step 验证工具名。把“页面能展示两轮”和“模型能使用前文”分别写成两个验收条件，说明为什么 M4.2 需要独立设计 Context Builder 与评估样本。

用第二轮的 Run ID 核对服务端保存的步骤与事件：

```bash
SECOND_RUN_ID=把第二轮的完整RunID放这里
curl -fsS "http://127.0.0.1:18080/api/runs/${SECOND_RUN_ID}" | python3 -m json.tool
curl -fsS "http://127.0.0.1:18080/api/runs/${SECOND_RUN_ID}/events/history" | python3 -m json.tool
```

预期工具步骤的 `payload.name` 为 `echo`。第二条命令返回持久事件及 `next_after_id`；若有下一页，可将该值传入 `after_id`。

最后在浏览器网络面板观察 `GET /runs/{id}/events/history` 和 `GET /runs/{id}/events`：前者读取已保存事件，后者订阅未终结 Run。历史加载与新事件流可能读到相同 ID，页面只应显示一条。切换会话时，旧 Run 的迟到事件不应出现在新会话。

## 自检与参考答案

1. **同一会话的下一轮为什么要等上一轮终态？** 当前产品只允许一条活动 Run，避免两条并发输入对审批和轮次顺序产生歧义；数据库部分唯一索引是最终约束。
2. **客户端超时后为何复用 `client_turn_id`？** 原请求可能已在 PostgreSQL 提交，重试同键可取回同一个 Run；换键可能创建新轮次。
3. **Redis 断开后为何仍可能看到 `queued`？** Run 与首事件先提交，队列投递在后；M3 Worker 的恢复扫描会补投久未处理的任务。
4. **为什么事件需要 ID？** 历史分页、SSE 重连和两者的重叠都靠同一游标判定先后与重复。
5. **M4.1 的模型是否理解上下文？** 没有。历史只供页面展示；模型仍按本轮固定命令决策。

把一条会话的两个 Run ID、轮次号、一次幂等重试响应以及“那昨天呢？”的实际 Tool 名写入个人学习笔记。再说明你从源码、数据库约束和页面分别找到了什么证据。

## 命令核对记录

- `make compose-up`、`make migrate`、`make compose-app` 成功；Web 代理 `/api/ready` 返回 200，Alembic 为 `0004_sessions (head)`。
- 本页的创建会话与轮次 curl 请求已在真实容器上用同一 JSON 结构执行。第一次和重复提交的 ID、轮次相同；重复响应的 `status` 可能因 Worker 已执行而从 `queued` 变为 `completed`，判断幂等时应比较 ID 与轮次。
- `GET /sessions/{id}/runs` 的轮次倒序、`GET /runs/{id}` 的 `payload.name=echo`、事件历史首尾 `run_queued/run_completed` 已在真实容器上核对。会话 `c08b4ea5-e6a6-47ae-bc97-e92e97773058` 的第 1 轮保存 6 条事件，第 2 轮“那昨天呢？”走 `echo`。
- 审批阻塞、批准后续轮、切换会话与刷新、旧 Run 历史、Excel 下载已由真实桌面浏览器核对；390px 手机无横向溢出，控制台 0 错误、0 警告。具体 ID 和测试数量见 [M4.1 开发报告](../../tasks/M4_SESSION_WORKSPACE.md)。
- 未逐条按本页顺序执行每一条占位变量命令；使用等价请求与浏览器路径完成核对。固定演示评估 4/4 通过，不代表真实模型上下文质量已评估。
