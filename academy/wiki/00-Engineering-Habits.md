# 第 00 课：把“做完了”变成可核查的证据

[课程地图](Course-Map.md) · [下一课：Agent Run 生命周期](01-Run-Lifecycle.md)

预计 20 分钟。学完这一课，你应该能为一项小功能说清楚：**需求是什么、代码在哪、测试证明了什么、实际运行又证明了什么**。

> **版本说明**：本课研究 M0 引入的健康检查，源码固定在提交 [`2ffb91f`](https://github.com/toupil111/ForgeAgent/commit/2ffb91f)。动手命令面向当前 M4.1 容器版本；不要把 M0 当时的功能范围当作当前产品范围。课程共用环境见[课程地图](Course-Map.md)。

## 先预测，再看代码

ForgeAgent 有两个入口：`/health` 和 `/ready`。如果 API 进程还在，但 PostgreSQL 断开，你预计两者分别返回什么？先写下判断和理由，再打开源码。

## 一项需求怎样落到仓库

M0 的可观察需求是：**区分“API 进程能应答”和“API 依赖可用”**。沿着下表找证据：

| 证据 | 打开后看什么 | 它能证明什么 |
| --- | --- | --- |
| [M0 入口源码](https://github.com/toupil111/ForgeAgent/blob/2ffb91f/backend/apps/api/forgeagent_api/main.py) | `health()` 直接构造响应；`ready()` 查询 PostgreSQL 并 ping Redis | 两个检查的语义不同 |
| [M0 健康检查单测](https://github.com/toupil111/ForgeAgent/blob/2ffb91f/backend/tests/unit/test_health.py) | 使用 ASGI 客户端请求 `/health` | `/health` 在测试环境返回 200 和 `ok`；**这个测试没有覆盖 `/ready` 断连** |
| [M0 CI 定义](https://github.com/toupil111/ForgeAgent/blob/2ffb91f/.github/workflows/ci.yml) | Ruff、Mypy、pytest 与前端检查命令 | 仓库配置了哪些检查；配置文件本身不能证明某次 CI 已通过 |
| [M0 提交](https://github.com/toupil111/ForgeAgent/commit/2ffb91f) | 文件差异和提交说明 | 这次变更把哪些源码、测试和配置放在一起 |

这个例子说明“有测试”和“功能被完整验证”是两件事。M0 单测只覆盖 `/health`；`/ready` 的数据库与 Redis 连通性还需要运行中的依赖来观察。日后评审 AI 生成的代码，也应逐项核对它声称的验证范围。

## 动手：给健康检查做一张证据卡

在仓库根目录使用课程地图中的 M4.1 环境。如果服务未启动，依次运行：

```bash
make compose-up
make migrate
make compose-app
```

先看历史提交，再请求当前容器的两个入口：

```bash
git show --stat --oneline 2ffb91f
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/api/health
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/api/ready
curl -fsS http://127.0.0.1:18080/api/ready
```

**预期现象**：依赖正常时，前两个 HTTP 状态码均为 `200`，最后一条响应包含 `"status":"ready"`。`/health` 返回 `ok`，说明进程在应答；它没有检查数据库和 Redis。若 `/ready` 返回 `503`，先检查 `docker compose ps` 中 PostgreSQL、Redis 和 API 的状态，再定位依赖错误。这里不需要故意停掉服务来验证预测。

请在自己的笔记中填写这张卡片，不要只写“通过”：

| 项目 | 你的记录 |
| --- | --- |
| 验收条件 | 例如“依赖可用时 `/ready` 返回 200” |
| 源码位置 | 指向 `ready()` 的固定提交链接 |
| 自动测试覆盖 | 写明 M0 单测实际覆盖了哪个入口 |
| 本机观察 | 记录命令、状态码和运行日期 |
| 尚未证明 | 例如依赖断开时的响应是否经你亲手验证 |

## 自检与参考答案

1. **为什么 `/health` 不能代表可接收任务？** 它只构造响应，没有访问 PostgreSQL 或 Redis；`/ready` 才检查这两个依赖。
2. **CI 文件列出了 pytest，就能写“CI 通过”吗？** 不能。它只表明配置了 pytest；是否通过要看具体运行记录。
3. **单测通过后，还需要运行中的检查吗？** 需要。M0 的单测核对 `/health`；数据库与 Redis 连通性要在实际运行环境中观察。
4. **一条好的开发报告至少要留下什么？** 需求与验收条件、对应源码和提交、实际执行的命令与结果，以及尚未验证的边界。

把自己的预测与观察对照，写出一处你原先以为“已有测试就够了”、现在发现还需要运行证据的地方。

**下一课：**[追踪一次 Agent Run](01-Run-Lifecycle.md)。
