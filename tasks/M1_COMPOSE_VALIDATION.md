# M1 容器交付验收

状态：Done

## 背景与目标

M1 的本机 API、Worker、PostgreSQL 和 Redis 链路已验证，但完整镜像构建曾因依赖下载缓慢中止。当前旧容器 API 仍只提供 M0 健康检查。目标是验证仓库当前提交能够作为完整 Compose 应用运行。

## 实施计划

1. 从当前源码构建 API、Worker、Web 镜像，并用 `docker compose --profile app up -d` 更新容器。
2. 检查 PostgreSQL、Redis、API、Worker、Web 的运行状态；确认容器 API 提供 Run 接口，Web 代理能访问 API。
3. 验证前暂时停止本机 Worker，避免它与容器 Worker 消费同一 Redis 队列；通过容器 API 创建模拟 Run，检查最终状态、两个步骤和有序事件，再恢复本机 Worker。
4. 如构建或启动失败，只修复实际发现的问题；记录命令、结果、限制与学习要点。

## 文件、依赖与风险

- 首先检查 `docker-compose.yml`、`infra/docker/`、`README.md` 和 M1 任务记录；若需要修复，仅修改相关配置或代码。
- 依赖 Docker Desktop、镜像源和 Python/npm 依赖下载；构建过程可能较慢。
- Compose 更新会重建本地容器；数据库和 Redis 使用具名卷，运行前后需检查服务与数据状态。
- 本机与容器 Worker 共用队列，验收时必须隔离消费者，避免错误归因。

## 验收标准

- [x] 当前源码的 API、Worker、Web 镜像构建完成，完整 Compose 服务正常运行。
- [x] 容器 API `/ready` 可用并提供 `/runs`；Web 代理可访问 API。
- [x] 由容器 Worker 处理的模拟 Run 完成，保存两个步骤及对应事件。
- [x] 实际检查结果、失败与剩余限制写入开发日志和本任务报告。

## 开发报告

- 任务：验证提交 `881fdf1` 的 M1 应用能由完整 Compose 构建、启动和执行。
- 修改：仅更新任务、开发日志、测试说明、README 和学习练习；没有修改运行逻辑或依赖。
- 验证：`docker compose --profile app build --progress plain api worker web` 成功；Python 依赖安装约 50 秒，Web 构建成功且 `npm audit` 报告 0 项漏洞。`docker compose --profile app up -d --no-build` 后，PostgreSQL、Redis、API、Worker、Web 均运行；前三项健康检查通过。容器 API `:18000` 与 Web 代理 `:18080/api` 的 OpenAPI 均有 `/runs` 路由，Web 首页返回 200。
- 端到端：先停止本机 Worker，只保留容器 Worker 消费队列；通过容器 API 创建 Run `fc11f0eb-3520-41bf-975e-28a93ebf41b1`，最终为 `completed`，保存工具和模型两个步骤，SSE 返回 6 条事件。验收后已恢复本机 Worker。
- 项目检查：`make lint`、`make typecheck` 通过；`make test` 后端 8 项通过、3 项集成测试按配置跳过，前端 1 项通过；`git diff --check` 通过。本次未重复执行 `make test-integration`，因为运行逻辑没有变化；并发数据库集成测试已在提交 `881fdf1` 验证。`make eval` 仅输出占位提示，没有执行 AI 质量评估。
- 限制：本机与容器 Worker 现在同时消费同一个 Redis 队列。后续验证新代码时，须暂时停掉旧版本 Worker 或让两者使用同一版本；本次验证不覆盖 Worker 崩溃恢复。
