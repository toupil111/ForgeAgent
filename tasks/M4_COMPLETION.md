# M4 工作台收尾与集成验收

状态：Done

## 目标与验收

在已完成的 M4.1 持久会话之上，完成两组工作：

1. M4.2 为模型决策显式提供可追溯、受预算约束的会话上下文，保持旧独立 Run 的行为；用跨轮、跨会话、超预算和恢复测试证明边界。默认仍使用固定规则演示模型，真实外部模型调用须经独立配置和评估。
2. M4 后续视图提供全局审批、可下载报告和 Agent/Tool 目录。列表以服务端保存的 Run、审批和 Tool 结果为准；配置目录在本地演示版只读。审批动作继续走现有单 Run API，Excel 继续由原下载接口生成。

完整 M4 的验收要同时看到后端契约、前端实际页面、相关测试和容器链路。课程 `codex/course-wiki-v1` 固定在 M4.1 教学基线；新实现另在 `codex/m4-workspace-completion` 开发，以免第 04 课的实验描述失效。

## 文件与依赖

- 上下文：`harness_core/runtime/`、`platform_services/conversations/`、Worker 模型装配、相关单元/集成测试和评估样本。先定义来源与预算，再接入 Agent Loop。
- 全局列表：后端 `operations` API 与只读查询、数据库集成测试；前端 API 客户端、三个工作台视图与交互测试。前后端共用分页和状态字段契约。
- 文档：`tasks/M4_CONTEXT_BUILDER.md`、`tasks/M4_WORKSPACE_LISTS.md`、`tasks/M4_OPERATIONS_VIEWS.md`、架构与 ADR、开发计划、README、学习路径和开发日志按实际完成状态更新。

## 风险与验证计划

- 会话上下文只能取同一会话已完成的先前轮次，并限定长度；不能让其他会话、未审批草稿或失败轮次进入模型输入。测试要覆盖这些条件及 Worker 重启后的结果一致性。
- 全局列表当前没有正式登录或租户边界，只能用于本地演示；配置页不提供无授权写入。报告列表必须和现有下载门槛一致，避免列出不能下载的 Run。
- 集成时执行 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端生产构建和 `git diff --check`；在 Compose 中验证上下文追问、审批与报告列表、下载和配置目录。开发报告只写实际执行的结果。

## 开发报告

### 实现与架构

- `ContextTurn` 和 `ConversationContext` 通过 Model 端口显式传入 Agent Loop。PostgreSQL 适配层只读取同会话较早的已完成 Run；纯 Context Builder 最多取 4 轮、1600 字符，并在 Step 中记录来源 Run ID、轮次和截取信息。默认模型仍为固定规则，仅精确“那昨天呢？”可借最近可用的固定日报或分析命令查询前一天；业务计算仍在 Python 服务。
- 运营 API 从现有 Run、Approval 和 Tool Step 构造审批、可下载报告列表，采用服务端筛选和游标分页；能力目录读取真实 Tool 参数 Schema。Vue 增加审批、报告与只读配置视图，审批前再次读取 Run，下载继续经原服务端门槛。没有新数据库迁移或依赖升级。
- 具体设计与单模块验证分别见 [M4.2](M4_CONTEXT_BUILDER.md)、[运营 API](M4_OPERATIONS_API.md)、[前端视图](M4_OPERATIONS_VIEWS.md)；接口契约见 [OPERATIONS.md](../docs/api/OPERATIONS.md)。

### 实际验证

| 命令或场景 | 结果 |
| --- | --- |
| `make lint` | Ruff 检查与格式、前端 ESLint 全部通过 |
| `make typecheck` | Mypy 60 个 Python 源文件、前端 vue-tsc 通过 |
| `make test` | 后端 116 项通过，23 项集成测试按默认条件跳过；前端 29 项通过 |
| `make test-integration` | 真实 PostgreSQL 上 23 项通过，含上下文、审批、列表分页与报告资格 |
| `make eval` | M3 固定规则样本 4/4、M4.2 上下文样本 5/5 通过；两组均不是对真实 LLM 的质量评估 |
| `npm run build --prefix frontend` | vue-tsc 与 Vite 生产构建通过 |
| `make compose-app` 与 `GET /api/ready` | API、Worker、Web 新镜像构建并启动，PostgreSQL/Redis 健康，Web 代理返回 `ready` |
| 真实容器两轮 | 会话 `79ae9cc7-2aa5-493e-9bea-4150aaa06c86`：首轮日报 Run `51d13a05-4fa0-41a5-920a-d71f906e61e9` 完成；次轮“那昨天呢？”Run `22ef85bb-3424-44df-bb2a-2e96ed676f6c` 用 `production_daily_kpis` 查询 `2026-11-30`，Tool Step 记录首轮 Run ID 来源 |
| 真实容器审批和 Excel | 分析 Run `fafdeb18-64a1-44e5-a3f6-e6bbceaeb008` 出现在待审批列表，批准前下载返回 409；批准后完成并进入报告列表，实际 XLSX 为 6842 字节，`openpyxl` 读到“本地演示审批已通过” |
| 浏览器完整视图 | 新版页面能读取真实报告与只读 Tool 目录；审批页复核 Run `9c6acaf1-6705-4041-b6bd-715863b7a903` 的两步和草稿，页面批准后待办消失、报告入口出现；配置和报告在 `innerWidth=390` 时 `scrollWidth=380`，无横向溢出 |
| `git diff --check` | 通过 |

### 追踪与限制

- 分支：`codex/m4-workspace-completion`。实现提交和 GitHub 课程续篇提交见后续 Git 记录；PR 未创建。
- 当前无登录、租户隔离或正式审批权限；运营列表会暴露本地所有模拟 Run，只能在本机演示。配置页只读；报告仍从 Run 快照即时生成，没有持久 Report 实体。
- 1600 字符不是精确 Token 预算；跨轮规则仅识别一个精确追问，不是外部 LLM 的通用语义理解。真实模型、权限、观测与生产化评估继续 M5 及独立任务。
