# M4.2 会话上下文与模型接口

状态：Done

## 背景与目标

M4.1 已持久化会话与轮次，但 Worker 只把本轮 `prompt` 交给固定规则模型。M4.2 要让 Model 端口显式接收带来源的历史上下文，演示模型仅对一个受限追问展示跨轮引用，并保留 M1–M3 的独立 Run 行为。

## 验收标准

1. Context Builder 只接纳同一会话、当前轮次之前且已完成的 Run；不读取失败、取消、拒绝、待审批、独立 Run 或 Tool Step。按时间顺序传递历史用户输入与最终回答，并记录来源 Run ID、轮次、使用字数与省略轮数。
2. 选择规则固定且有界：从已完成历史中按轮次倒序取最近最多 4 轮、历史内容最多 1600 个 Unicode 字符，超预算时删除更早的整轮。失败或拒绝轮次不进入候选，但不会切断更早的已完成历史。不截断命令或最终回答，不把字符预算误称为精确 Token 预算。
3. Agent Loop 在首次执行与恢复时向 Model 传同一结构的上下文。默认固定命令路由和审批条件保持；规则演示模型仅在上一轮是明确的 `生产日报` 或 `生产分析` 命令且本轮输入精确为“那昨天呢？”时借用前一轮日期和产线。其他自由文本仍走 `echo`。
4. 跨会话隔离、未完成轮次过滤、预算截断、无会话回退、固定命令回归和上下文追问有自动测试与确定性评估。实验记录区分“模型确实读取历史”与“真实 LLM 理解自然语言”；不发送本地会话到外部服务。

## 文件与依赖顺序

1. `harness_core.runtime.context` 定义无数据库依赖的消息、轮次和构建规则；`platform_services.conversations` 增加 PostgreSQL 历史读取。前者不导入制造业务或 SQLAlchemy。
2. 扩展 Model 端口与 Agent Loop，Worker 读取当前 Run 的 Session/轮次后构建上下文。演示模型只增一个受限追问规则；不改业务 KPI、Tool Registry 或 LangGraph 图。
3. 增加单元、PostgreSQL 集成和评估样本；更新架构、ADR、开发计划及测试策略。保持默认演示模式，不新增依赖或凭据。

## 风险与测试

- 模型上下文来自用户历史输入，不能充当授权；当前没有登录/租户隔离，功能仅限本地演示。
- 1600 字符是可复现的输入上限，不是模型 Token 上限。未来接真实模型时应再按模型 tokenizer 和输出预留预算。
- 已完成轮次仍可能含个人信息；本轮不接外部 LLM，不打印原文到日志。
- 计划执行 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`，并验证一个真实容器两轮实验；只记录实际执行结果。

## 开发报告

### 修改与决定

- `harness_core.application.ports` 增加 `ContextTurn`、`ConversationContext`，`Model.decide` 增加可选的结构化上下文参数。Agent Loop 把它传给模型，并在新 Step 中只保存来源 Run ID、轮次、字数和省略数。
- `harness_core.runtime.context` 实现 4 轮 / 1600 字符的整轮选择；`platform_services.conversations.context` 在 PostgreSQL 用 `session_id`、当前 `turn_index` 和 `completed` 状态查历史。原独立 Run 仍传空上下文。
- Worker 将读取与构建放在领取 Run 后、Agent Loop 前；规则演示模型仅支持最近明确日报/分析命令后的精确“那昨天呢？”追问，日期减一天并继续通过原 Tool Registry 和业务服务。最小日期越界时回退 `echo`。
- `evals/datasets/m4_context_demo.json` 新增 5 条有来源的固定样本，`Makefile` 的 `make eval` 在原 M3 4 条后运行新组。文档更新 PRD、架构、ADR-007、开发计划、测试策略和评估说明；没有新增依赖、数据库迁移或外部模型调用。

### 实际验证

| 命令或场景 | 结果 |
| --- | --- |
| `cd backend && ../.venv/bin/pytest tests/unit/test_context_builder.py tests/unit/test_agent_loop.py tests/unit/test_manufacturing_demo.py -q` | 23 项通过；覆盖预算、来源、Loop 传递、固定命令与精确追问 |
| `cd backend && FORGEAGENT_INTEGRATION=1 ../.venv/bin/pytest tests/integration/test_sessions_store.py -q` | 真实 PostgreSQL 7 项通过；新增查询隔离和两轮 Worker 执行验证 |
| `.venv/bin/mypy backend/apps/worker/forgeagent_worker backend/packages/harness_core backend/packages/platform_services/conversations evals/run_m4_context.py` | 26 个源文件检查通过 |
| `.venv/bin/ruff check`、`.venv/bin/ruff format --check`（本任务后端与评估文件） | 通过；改动文件均已格式化 |
| `make eval` | 首次因本地 editable 安装尚未包含 M4.1 的 `platform_services` 包而在导入阶段失败；执行 `.venv/bin/python -m pip install --no-deps -e backend` 刷新本地安装后，M3 4/4、M4.2 5/5 通过 |
| M4 整合验收 | `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval` 和前端构建通过；完整结果见 [M4 收尾报告](M4_COMPLETION.md) |
| 新版 Compose 真实两轮 | 会话 `79ae9cc7-2aa5-493e-9bea-4150aaa06c86` 的日报 Run `51d13a05-4fa0-41a5-920a-d71f906e61e9` 完成后，追问 Run `22ef85bb-3424-44df-bb2a-2e96ed676f6c` 调用 `production_daily_kpis` 查询 `2026-11-30`，Step 的上下文来源指向前一 Run |

上述整合结果由 M4 收尾任务实际执行，固定样本仍不代表真实 LLM 质量。

### 追踪与限制

- 实现分支：`codex/m4-workspace-completion`；提交由整合任务统一完成，当前无单独 PR。
- 现有 API 无身份和租户隔离，历史只适合本地演示；不把其内容送到外部 LLM。字符预算不是 Token 预算，规则追问不证明真实模型的任意多轮能力。
- 正式模型接入需单独的授权、数据处理与真实模型评估任务。
