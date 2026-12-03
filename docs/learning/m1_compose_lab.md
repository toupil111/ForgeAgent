# M1 学习练习：验证容器中的 Agent 链路

对应源码版本：`881fdf1`。本练习基于已完成的 `tasks/M1_COMPOSE_VALIDATION.md`，不需要真实模型或生产数据。

## 学习目标与准备

完成后，你应能解释镜像、容器、健康检查与端到端验证各证明了什么；能说明为什么两个 Worker 共用队列会影响测试结论。先完成 [M1 Agent Loop 练习](m1_agent_loop_lab.md)，并阅读 `docker-compose.yml`、`infra/docker/api.Dockerfile`、`infra/docker/worker.Dockerfile` 和 `backend/apps/worker/forgeagent_worker/main.py`。

在项目根目录执行 `make compose-app`。若数据库尚未迁移，先执行 `make migrate`。镜像首次构建需要下载 Python 和 npm 依赖。

## 练习一：区分构建与运行

```bash
docker compose --profile app ps
curl -fsS http://127.0.0.1:18000/ready
curl -fsS http://127.0.0.1:18080/api/ready
```

预期：`postgres`、`redis`、`api`、`worker`、`web` 都在运行；前三者显示 healthy，两个 `/ready` 都返回 `ready`。`worker` 没有 HTTP 健康检查，所以仅看到 running 不能证明它完成过任务。对照 `docker-compose.yml` 找到服务依赖和 Web 代理目标。

再检查容器 API 是否已包含 M1 接口：

```bash
curl -fsS http://127.0.0.1:18000/openapi.json | python3 -c 'import json,sys; print(sorted(p for p in json.load(sys.stdin)["paths"] if p.startswith("/runs")))'
```

预期：输出包含 `/runs`、`/runs/{run_id}`、取消和事件路由。若只有 `/health`、`/ready`，容器仍是旧镜像。

## 练习二：证明由容器 Worker 执行

先检查本机是否还运行 `make worker`：

```bash
ps -axo pid,command | rg 'forgeagent_worker.main'
docker compose --profile app ps worker
```

如果本机 Worker 正在运行，在启动它的终端按 `Ctrl+C`，验证期间只保留容器 Worker。然后创建 Run，把返回的 `id` 填入下面两条命令：

```bash
curl -fsS -H 'Content-Type: application/json' -d '{"prompt":"容器链路练习"}' http://127.0.0.1:18000/runs
curl -fsS http://127.0.0.1:18000/runs/<id> | python3 -m json.tool
curl -Ns http://127.0.0.1:18000/runs/<id>/events
```

预期：稍等后 Run 为 `completed`，`steps` 有工具和模型两项；事件流有 6 条，顺序为 `run_queued`、`run_started`、`tool_started`、两条 `step_recorded`、`run_completed`。因为此时只有容器 Worker 在消费队列，结果才能归因于它。练习完成后，如需本机开发，在原终端重新运行 `make worker`。

## 自检与参考答案

1. **镜像构建成功能证明 Run 可执行吗？** 不能。构建只证明依赖与源码能打包；Run 还要经过 API、Redis、Worker 和 PostgreSQL。
2. **为什么 API healthy 仍需创建一次 Run？** `/ready` 只检查 API 对 PostgreSQL 和 Redis 的连接，不检查 Worker 是否能消费并完成任务。
3. **两个 Worker 同时运行会怎样？** 它们会竞争同一 Redis 队列。一次 Run 成功无法说明是哪一个 Worker 执行；新旧代码混跑时结果也可能不一致。
4. **Run 的权威状态在哪里？** PostgreSQL 保存 Run、Step 和 Event；Redis 当前只交接 Run ID。可对照 `backend/packages/harness_core/infrastructure/postgres_runs.py` 与 `redis_queue.py`。

完成练习后，记录你实际看到的状态、事件数量和一个没有达到预期的地方。当前 Worker 崩溃后的任务恢复尚未实现，属于后续里程碑。
