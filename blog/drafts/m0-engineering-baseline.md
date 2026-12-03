---
title: "ForgeAgent M0：先建立可验证的工程骨架"
status: draft
related_commit: "2ffb91f"
source_files:
  - backend/apps/api/forgeagent_api/main.py
  - backend/apps/api/forgeagent_api/config.py
  - frontend/src/App.vue
  - docker-compose.yml
  - .github/workflows/ci.yml
test_files:
  - backend/tests/unit/test_health.py
  - frontend/src/App.test.ts
---

# ForgeAgent M0：先建立可验证的工程骨架

ForgeAgent 的目标是企业级智能生产运营 Agent 平台，制造业是第一个业务域。项目要实现自研 Harness Core 和 LangGraph 工作流，但 M0 的任务只是建立能运行、能测试、能继续扩展的工程起点。这个边界很重要：当前仓库有 API、前端和基础设施，尚无可执行的 Agent Loop。

## 第一个问题：进程启动和依赖可用是两回事

FastAPI 提供两个接口。`/health` 返回 API 进程状态；`/ready` 尝试连接 PostgreSQL 并执行 `SELECT 1`，随后检查 Redis `PING`。依赖不可用时，`/ready` 返回 503。实现位于 `backend/apps/api/forgeagent_api/main.py`。

```mermaid
flowchart LR
  Browser[Vue 页面] --> Nginx[Nginx /api 代理]
  Nginx --> API[FastAPI]
  API --> PG[(PostgreSQL)]
  API --> Redis[(Redis)]
```

这个分离让开发者能判断：页面连接失败时，是 API 进程没有启动，还是数据库和缓存尚未就绪。当前前端只展示 API 连接状态，不包含 Agent 对话或生产业务页面。

## 第二个问题：先约定边界，再写运行时

M0 建立了 `backend/packages/harness_core/` 和状态枚举，留出未来 Agent Loop、工具注册和策略执行的位置。`backend/migrations/versions/0001_baseline.py` 是空基线迁移，用来确认迁移机制可以运行；它没有创建业务表。业务实体、权限判断和 LangGraph 工作流将在后续里程碑实现。

## 如何复现与验证

在项目根目录准备 Python 3.11+、Node.js 20.19+、npm 和 Docker Desktop：

```bash
cp .env.example .env
make install
make compose-app
make migrate
make lint
make typecheck
make test
```

完整应用页面为 `http://127.0.0.1:18080`。`http://127.0.0.1:18080/api/ready` 可用于检查容器中的 API 和依赖。Compose 将 PostgreSQL 和 Redis 映射到本机 `15432`、`16379` 端口，避免与常见的本机服务端口冲突。

M0 开发日志记录：后端 2 项 pytest、前端 1 项 Vitest 通过，Ruff、Mypy、ESLint、vue-tsc 和前端构建通过；容器版 `/api/ready` 返回 200。这些是提交 `2ffb91f` 时的本地验证记录，不代表任何后续提交或 GitHub Actions 已通过。可以从 `docs/DEVELOPMENT_LOG.md` 和对应测试文件核对。

## 下一步

M1 才会实现 Harness Core 的最小执行闭环。届时需要用测试证明一次 Run 如何经过模型调用、工具选择、结果回传和状态变化，再写关于 Agent 运行时的教程。

## 项目资料

- `docs/PRD.md`：产品范围。
- `docs/ARCHITECTURE.md`：平台和业务边界。
- `docs/DEVELOPMENT_PLAN.md`：M0–M5 里程碑。
- `docs/DEVELOPMENT_LOG.md`：M0 本地验证记录。
- Git 提交 `2ffb91f`：M0 工程骨架。
