# M5.4 可替换模型适配器与真实模型评估入口

状态：Implemented（离线契约与本地回归已验证；在线模型效果待密钥轮换后验收）

## 背景与目标

M5.3 已能追踪 Worker 的模型决策，但实际 Model 端口仍固定使用 `ManufacturingDemoModel`。本切片为本地演示提供显式启用的 DeepSeek Responses 适配器，让外部模型通过既有 `ToolCall | FinalAnswer` 端口提出决策，执行仍由 Registry、业务服务和现有 Run 状态机控制。默认继续使用规则演示模型。

## 验收标准

1. Worker 通过配置在 `demo` 与 `deepseek` 间选择；DeepSeek 模型名只允许已核对的文本模型。缺密钥、未知模型或不合法配置在启动时明确失败，不把密钥值写入仓库、日志、事件或 Trace。API 与 Web 不接收该密钥。
2. 适配器使用 DeepSeek Responses API，将当前输入、有界的同会话历史和已完成的 Tool Observation 作为无状态请求发送；可调用工具只来自当前 Registry 的显式注册项。模型返回的工具名与参数仍要经过本地验证；多个工具调用、非完整响应和格式错误应安全失败。
3. HTTP 超时、非成功状态和损坏响应不泄露供应商正文；Agent Loop 将失败转为已有的 `failed` Run。取消后的迟到模型决策仍按既有检查处理。观测只记录供应商、模型、Token 用量（若返回）和错误类型，不记录 Prompt、工具结果或凭据。
4. 新增离线契约测试与独立的真实模型评估样本/运行入口，记录模型版本、工具选择和参数检查；未经实际在线运行的样本不能标记为通过。原 `make eval` 保持固定规则回归口径。
5. 同步 README、架构、ADR、开发计划、测试策略、任务清单和开发日志。执行项目质量命令及相关集成验证，逐条记录真实结果与未执行项。

## 文件与依赖计划

| 文件或模块 | 计划修改 |
| --- | --- |
| `backend/packages/harness_core/infrastructure/llm/` | Responses HTTP 适配器、输出解析和受控错误；不导入制造业务。 |
| `backend/packages/harness_core/tools/registry.py`、`backend/apps/worker/forgeagent_worker/main.py` | 将已注册的只读工具 Schema 提供给适配器，Worker 装配所选 Model。 |
| `backend/packages/shared_kernel/config.py`、`.env.example`、`docker-compose.yml` | Worker 专用的提供方、模型、密钥和超时配置；默认规则模型。 |
| `backend/pyproject.toml` | 为 Worker 的异步 HTTP 调用增加运行时依赖，并登记新包；不升级其他依赖。 |
| `backend/tests/unit/`、`evals/` | 用模拟 HTTP 服务覆盖请求、输出、错误和凭据边界；新增真实模型评估样本及命令。 |
| `docs/`、`README.md`、`tasks/TODO.md` | 说明启用、边界、验证证据和后续工作。 |

## 依赖、风险与验证计划

- 依赖已完成的 M4.2 Model/Context 端口、M5.2 服务端授权与 M5.3 观测。先核对 DeepSeek 官方 Responses 契约及模型名，研究证据写入 `docs/research/m5_model_adapter.md`。
- 当前端口只能返回一次一个 `ToolCall` 或一个 `FinalAnswer`。DeepSeek 的并行工具调用不能由请求参数可靠关闭，因此必须本地拒绝多调用。当前没有图片输入路径；视觉模型能力不在本切片范围。
- 显式启用 DeepSeek 会把本地输入、所选历史和 Tool Observation 发给第三方。只用模拟制造数据验收；真实生产数据接入须另做数据出境和权限评审。外部写 Tool 仍不得仅凭模型输出执行。
- 用可注入的模拟 HTTP Transport 运行契约测试；运行 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`。在线 API 验证仅在安全配置了有效密钥后执行，未执行时明确记录。

## 开发报告

### 实际修改

- 新增 Worker 专用 `ModelSettings` 与 `DeepSeekResponsesModel`。仅 `MODEL_PROVIDER=deepseek` 时读取密钥并发送请求；模型名限于 `deepseek-flash` 和 `deepseek-v4-pro`，端点固定为官方 Responses API。API 配置没有密钥字段，Compose 只把模型密钥传给 Worker。
- Registry 只公布显式注册的 Tool Schema；适配器将工具参数解析并用 Pydantic 预校验，真正执行时 Registry 再校验。拒绝未知工具、并行调用、混合终答、损坏参数、非完整输出和重定向。HTTP 错误与超时只返回受控异常，不写入供应商正文。
- `ToolCall` 与 `ToolObservation` 可携带 `call_id` 和参数；Agent Loop 在 Tool Step 保存该标识，并在 Worker 重领后恢复。适配器每轮重建包含 `function_call` / `function_call_output` 配对的无状态请求；旧 Step 没有调用标识时用本地回放标识。Token 用量只有在供应商响应给出时才写入当前模型 Span，正文与密钥不进入属性。
- 新增 4 条待人工审阅的模拟制造评估样本、离线结构校验和显式的 `make eval-model` 在线入口。在线报告写入 Git 忽略的 `evals/reports/`，权限为 `0600`；原 `make eval` 仍只检查确定性规则模型。
- 同步 PRD、架构、ADR、开发计划、测试策略、README、AGENTS、研究笔记、任务清单与开发日志。没有新增数据库迁移；生产、质量、设备计算和审批状态仍由既有服务实现。

### 实际验证

| 命令或检查 | 结果 |
| --- | --- |
| `make lint` | Ruff、格式检查、前端 ESLint 通过；第一次执行发现新测试文件需格式化，修正后重跑通过 |
| `make typecheck` | Mypy 76 个源码文件及前端 TypeScript 通过 |
| `make test` | 后端 156 项通过，默认跳过 32 项数据库测试；前端 47 项通过，其中新增适配器契约测试 26 项 |
| `make test-integration` | 真实 PostgreSQL 集成测试 32 项通过 |
| `make eval` | M3 固定规则 4/4、M4.2 上下文固定规则 5/5 通过；不代表 DeepSeek 效果 |
| `.venv/bin/python evals/run_m5_model.py --validate` | 4 条临时样本结构、工具和上下文来源校验通过；人工审阅待完成 |
| `docker compose config --quiet` | 通过 |
| `docker compose --profile app build worker` | 新 Worker 镜像构建通过；镜像内导入适配器，默认配置为 `demo`，运行时 `httpx` 为 0.29.0 |
| `git diff --check` | 通过 |
| `make eval-model` | 本地尚无新密钥，按预期退出 2，未请求 DeepSeek；没有在线模型准确率或真实 Token 用量结果 |

### 风险与后续

- 以上证明本地适配器契约、原功能回归和镜像打包，但尚未证明供应商账号下真实 Responses 的工具回传、中文路由、回答质量或计费。此前贴在聊天中的密钥没有用于本次开发，也没有写入仓库；在线验收需先轮换并在本地安全配置新密钥。
- 此报告记录 M5.4 交付时的边界：当时模型选择由 Worker 部署配置决定，Run 尚未固定模型。后续 M5.5 已将显式选择保存到 Run，并按绑定过滤 Worker 领取；成本预算、Langfuse 与生产数据外发治理仍待后续任务。
- DeepSeek 官方公告对 `deepseek-v4-pro` 的临时路由有变化，不能把请求名当作独立强推理模型的证明。当前端口仅支持文本输入，视觉能力没有接入。
- 实现提交：`65e4370`；开发分支：`codex/m5-model-adapter`。本报告的提交号补录在后续文档提交中。
