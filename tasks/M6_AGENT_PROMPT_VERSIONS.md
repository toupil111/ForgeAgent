# M6.1 Agent 与 Prompt 版本配置

状态：Implemented（本地与 PostgreSQL 验收完成；真实 DeepSeek 在线质量仍待 M5.4）

## 背景与范围

当前 Run 固定模型三元组，但 DeepSeek 系统指令仍是代码常量。M6.1 增加租户范围的 Agent 配置、不可变 Prompt 版本和可发布的 Agent 版本。管理员经认证 API 创建和发布版本；工作台管理界面属于 M6.3。内置规则模型保持默认，真实 DeepSeek 在线质量仍按 M5.4 单独验收。

## 验收标准

1. 管理员可创建 Agent、Prompt 版本和 Agent 草稿版本，并发布或停用 Agent 版本。Prompt 内容及 Agent 版本绑定创建后不可改写；停用是单向状态变更。
2. 新 Run 可显式选已发布且属于本租户的 Agent 版本，并在同一创建事务保存版本引用、模型身份和 Prompt 版本。外部模型还须由部署允许并在请求中显式选择。内置默认 Run 保持 `demo-rules-v1`。
3. 禁用或跨租户的版本不得用于新 Run；会话同键同输入同版本重试继续返回旧 Run，同键更换版本冲突。数据库直接写入也不能绕过发布、租户和不可变约束。
4. Worker 按 Run 引用读取不可变 Prompt 内容。发布新版本或停用旧版本后，已创建 Run 的步骤重放与审批恢复继续使用原版本；旧 Run 空引用维持 M5 的安全回退。
5. API、PostgreSQL、Worker 和模型 HTTP 替身测试覆盖以上行为，运行项目质量命令并记录实际结果。

## 实施计划

| 区域 | 文件与依赖 |
| --- | --- |
| 数据模型 | `backend/migrations/versions/0009_agent_prompt_versions.py`：`agents`、`prompt_versions`、`agent_versions`、`runs.agent_version_id`，校验与不可变触发器。依赖 0008。 |
| 配置服务 | `backend/packages/platform_services/configuration/`：租户范围读写、发布状态、创建期解析、执行期加载；`backend/pyproject.toml` 注册包。 |
| API | `backend/apps/api/forgeagent_api/agent_configs.py`、`main.py`、`runs.py`、`sessions.py`：管理员配置入口和显式版本选择。 |
| Run 链路 | `model_binding.py`、Run/Conversation 存储及命令、Worker 和 `responses_model.py`：创建固定、能力领取、重放加载实际指令。 |
| 证据 | 相关单元和集成测试，`docs/PRD.md`、`ARCHITECTURE.md`、`DATABASE.md`、`DEVELOPMENT_PLAN.md`、`ADR.md`、`DEVELOPMENT_LOG.md` 与任务记录。 |

## 风险与验证

- 发布/停用和新建 Run 并发时，创建事务须锁定版本并重验资格；会话重试必须先核对已保存绑定，再检查现行发布状态。
- 旧 Run 没有版本引用，继续使用 M5 固定代码指令；不能把新 Prompt 内容冒充旧版本。
- Prompt 文本由管理员配置，但工具权限、租户隔离、KPI、审批及状态流转仍由服务端代码执行。
- 执行 `make lint`、`make typecheck`、`make test`、`make eval`、`make test-integration`；PostgreSQL 集成测试先运行 `make migrate`。必要时验证前端构建和 Compose 配置。

## 开发报告

### 实际修改

- 新增租户内 Agent、Prompt 版本与 Agent 版本表及 `runs.agent_version_id`。管理员可通过认证 API 创建配置、发布或停用版本。Prompt 正文和版本绑定不能 UPDATE；状态仅允许草稿→发布→停用。已有 Run 的外键保护其版本引用。
- 独立 Run 与会话轮次创建时核对已发布状态、租户与模型选择，保存版本 ID、模型三元组和首事件。数据库 INSERT 触发器再次核对，防止绕过 API 或停用竞态。会话同键重试先查原 Run，再判断新建资格。
- Worker 按 Run 引用加载系统指令，DeepSeek 适配器使用该内容和版本号。停用后的 Run 可继续领取、重放和审批恢复；旧空引用继续使用 M5 内置版本。规则模型配置只引用固定代码规则，不接收可编辑正文。
- 更新 API、README、架构、产品、数据库、ADR-014、路线图和开发日志。管理页面留给 M6.3。

### 实际验证

| 命令或检查 | 结果 |
| --- | --- |
| `make migrate` | PostgreSQL 升至 `0009_agent_prompt_versions`；迁移 SQL 实际执行成功。 |
| `make lint` | Ruff、格式和前端 ESLint 通过。 |
| `make typecheck` | Mypy 83 个源码文件与 Vue TypeScript 通过。 |
| `make test` | 后端 189 项通过、41 项 PostgreSQL 集成测试按默认配置跳过；前端 51 项通过。 |
| `make test-integration` | 真实 PostgreSQL 41 项通过，包含 M6.1 的版本固定、禁用、跨租户、直接 SQL 约束、HTTP 创建与 LangGraph 审批恢复。 |
| `make eval` | 固定规则样本 M3 4/4、M4.2 5/5；不代表真实模型质量。 |
| `npm run build`、`docker compose --profile app config --quiet`、`git diff --check` | 前端构建、Compose 配置和 Diff 空白检查通过。 |
| `python3 -m pip wheel --no-deps --no-build-isolation ./backend` | 本地 wheel 构建通过，检查确认包含新增配置仓库和 API 模块。 |
| `docker compose --profile app build api worker` | 基础镜像元数据拉取长时间无进展，已中止；本轮未验证新容器镜像运行。 |

首次完整集成测试发现迁移 CHECK 在部分 NULL 三元组上返回 SQL `UNKNOWN`，PostgreSQL 因而放行非法记录。收紧非空条件、删除本轮测试产生的单条非法记录，重新执行 0009 迁移后，41 项集成测试通过。此回归由既有非法三元组测试发现。

### 学习与复盘

按 `agent_configs.py` → `configuration/repository.py` → `0009_agent_prompt_versions.py` → `runs.py` / `conversations/repository.py` → Worker → `responses_model.py` 追踪一次版本发布和执行。重点解释三个问题：为什么发布状态只限制新建；为什么会话重试必须先查旧 Run；为什么只存 Prompt 版本号还不足以保证恢复一致。对照集成测试观察 PostgreSQL 的 CHECK、触发器和外键分别负责什么。

### 风险与后续

- M5.4 的真实 DeepSeek 在线工具回传与质量基线仍未验收；本轮使用规则模型和离线 HTTP 替身，没有调用真实供应商或使用聊天中暴露过的密钥。
- Agent 管理界面属于 M6.3；M6.1 通过 API 管理。配置删除权限和正式不可变留存属于 M8.4，当前数据库外键仅保护已被 Run 引用的版本。
- 新的托管外部 Run 需要匹配模型能力的 Worker；没有匹配 Worker 时保持待处理，并由恢复扫描补投。
- 当前运行中的 Compose API/Worker 仍是旧镜像；本轮 Docker 基础镜像元数据拉取受阻，尚未重建并在容器中实测 M6.1。源码本地与真实 PostgreSQL 的验证结果见上表。

追踪分支：`codex/m6-agent-prompt-versions`。
