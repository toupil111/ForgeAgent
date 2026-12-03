# M5.5 Run 模型选择与固定

状态：Implemented（本地与 Compose 规则路径已验证；外部模型在线验收另见 M5.4）

## 背景

M5.4 的 Worker 按进程环境选择模型。任务排队、步骤重放或审批等待期间若更改 Worker 配置，同一个 Run 可能由另一个模型接手；外部模型也会收到用户输入、所选历史和工具结果，而工作台尚未把这一选择呈现给用户。本切片将模型选择绑定到 Run，默认仍是本地规则演示。M5.4 的在线 DeepSeek 契约与效果验证继续单独标为待验收。

## 验收标准

1. 创建独立 Run 和会话轮次时，默认选择 `demo`；只有部署启用 DeepSeek 且请求明确选择已配置的模型时才接受外部模型。API 返回可用选项及外部传输提示，浏览器在提交前展示选择。请求不能提供密钥、任意端点或任意模型名。
2. PostgreSQL 在 Run 创建事务中保存不可变的 `model_provider`、`model_name` 和 `prompt_version`，与首事件一同提交。会话同键重试返回原 Run 和原绑定；同键换模型应冲突。旧 Run 的三个空字段解释为规则演示模型，不因当前部署配置外发内容。
3. Worker 只领取自身支持的绑定，并以数据库记录装配 Model。步骤重放、租约接管和审批恢复保留同一绑定。不能处理的绑定保持原状态，由有能力的 Worker 扫描补投；不静默换模型，也不把密钥写入 Run、Redis、事件或 API。
4. 租户内 Run 查询可显示提供方、模型和提示版本；跨租户仍不可见。工作台默认规则演示，外部选项明确说明会发送本轮输入、所选历史和工具结果。配置变化后历史 Run 显示原绑定。
5. 单元、HTTP、真实 PostgreSQL 和前端测试覆盖创建、默认值、外部选项、幂等冲突、旧 Run、Worker 配置漂移与恢复。执行 lint、typecheck、test、集成测试、固定规则评估、迁移和 Compose 验证，记录实际结果。

## 文件和依赖计划

| 区域 | 变更 |
| --- | --- |
| `backend/packages/harness_core/application/model_binding.py`、`shared_kernel/config.py` | 共享非密钥模型选择规则与版本；API 只读取非密钥配置。 |
| `backend/migrations/versions/0008_run_model_binding.py`、Run/Conversation 存储 | 新增模型绑定字段、数据库约束、创建与查询、可处理绑定的领取与恢复扫描。 |
| `backend/apps/api/forgeagent_api/runs.py`、`sessions.py` | 模型选项、请求校验、创建时固定绑定、租户可见的安全元数据。 |
| `backend/apps/worker/forgeagent_worker/main.py` | 按已保存绑定装配模型、限制可领取任务；Worker 密钥保持独立。 |
| `frontend/src/` | 工作台显式选择模型、传递会话幂等请求、显示已保存绑定与外部发送范围。 |
| `backend/tests/`、`frontend/src/**/*.test.ts`、`docs/`、`README.md` | 测试与开发报告、架构和数据库记录。 |

## 实施与风险

先定义绑定和迁移，再改创建路径与 Worker 领取，最后接工作台并验证。新字段只保存非敏感模型身份。混合 Worker 共享 Redis 队列时，不支持的 Worker 可能消费掉某条消息；匹配的 Worker 按数据库状态扫描补投，需在真实 PostgreSQL 中验证不会错误执行。默认 `demo` 与旧 Run 均不调用外部模型。外部选择只适用于本地演示数据；任意用户输入本身无法自动证明不敏感，界面必须明确告知发送范围。模型回答缺少工具证据时的交付门槛、Token/成本持久化和 Langfuse 另立任务。

## 开发报告

### 实际修改

- 新增 `ModelBinding`、HTTP 模型选项与请求校验。两个创建入口默认 `demo`；只有部署配置的一个 DeepSeek 模型可显式选择。请求中的密钥和端点字段被拒绝。API 只读取非密钥提供方与模型名，Worker 专用配置仍独自读取凭据。
- 迁移 `0008_run_model_binding` 给 Run 增加提供方、模型名、Prompt 版本；CHECK 限定三元组，UPDATE 触发器拒绝事后改写。独立 Run 和会话 Run 在创建事务中一并保存绑定与首事件。旧三空字段在读取和执行时按本地规则模型解释，数据库不回填。
- 会话同键重试先在数据库锁内比较原输入和绑定，再判断新建资格；部署从 Flash 改为 demo 或 Pro 后，同键仍返回原 Flash Run，新键 Flash 请求返回 422。同键换绑定返回 409。
- Worker 在领取与恢复扫描时过滤能力，并按保存的绑定装配模型。规则 Run 可由任何 Worker 执行；DeepSeek Run 只由相同模型名的 Worker 执行。前端展示选项、发送范围和历史绑定，选择进入会话重试键；部署变更后可刷新选项。
- 更新 README、PRD、架构、数据库、ADR-012、开发计划、项目结构和测试策略。制造 KPI、Tool 授权和审批状态仍由服务端代码处理。

### 实际验证

| 命令或检查 | 结果 |
| --- | --- |
| `make migrate`、`alembic current` | PostgreSQL 已升级并显示 `0008_run_model_binding (head)` |
| `make lint`、`make typecheck` | Ruff/格式/ESLint 通过；Mypy 78 个源码文件和 Vue TypeScript 通过 |
| `make test` | 后端 161 项通过，默认跳过 36 项 PostgreSQL 测试；前端 Vitest 51 项通过 |
| `make test-integration` | 真实 PostgreSQL 36 项通过，包含 API → 数据库存储、配置漂移重试、模型能力领取和不可变约束 |
| `make eval` | 固定规则 M3 4/4、M4.2 5/5；不代表外部模型质量 |
| `npm run build` | 前端生产构建通过 |
| `docker compose --profile app config --quiet`、`git diff --check` | 通过 |
| 完整 Compose 镜像与演示 Run | API、Worker、Web 镜像构建并启动；`/ready` 和 Web 代理 `/api/ready` 返回 200。临时租户的 `demo` 会话 Run 从 `queued` → `waiting_approval` → `running` → `completed`，保存 2 个 Step，创建响应及数据库原始三元组均为 `demo/manufacturing-demo/demo-rules-v1`；临时租户、Run 与图检查点已清理 |

### 学习与复盘

沿着 `model_binding.py` → HTTP 请求 → PostgreSQL 创建事务 → Worker 领取和装配，检查“同一个 Run 在部署变化后仍用原模型”的不变量。先预测旧三空字段、同键换模型、Flash Run 遇到 Pro Worker 的结果，再对照 `test_model_binding.py`、会话/Run 存储集成测试和前端测试。只看模型选择器无法证明绑定生效，需同时核对数据库三元组与 Worker 的领取条件。

### 风险与后续

- M5.4 的真实 DeepSeek Responses 在线工具回传和质量基线未验证；本轮只运行本地规则和离线适配器契约，未使用聊天中提供过的密钥。
- 如果外部 Run 暂时没有匹配 Worker，它保持待处理；Redis 中被不匹配 Worker 消费的 ID 由匹配 Worker 的恢复扫描补投。模型选项接口不检查供应商可达性或 Worker 实时就绪。
- 当前只识别 `demo-rules-v1` 与 `m5.4-v1`。未来升级 Prompt 时需明确旧绑定的读取、执行或迁移策略，否则旧 Run 会保持不可执行；不能把新 Prompt 冒充旧版本。Token/成本持久化、预算和 Langfuse 另立任务。
