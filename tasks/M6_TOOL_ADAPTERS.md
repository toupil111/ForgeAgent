# M6.2 Tool 注册与只读适配器配置

状态：Implemented（本地与 PostgreSQL 验收完成；真实 DeepSeek 在线质量仍待 M5.4）

## 背景与范围

M6.1 已让 Run 固定 Agent 与 Prompt 版本，但 Worker 仍硬编码注册三个只读 Tool。M6.2 让租户管理员为服务端已实现的适配器发布 Tool 版本，并把受控版本绑定到 Agent 草稿版本。Worker 依据 Run 固定的 Agent 版本装配 Registry；制造服务仍负责查询和计算。管理页面留在 M6.3。

## 验收标准

1. 管理员能查看可用的内置只读适配器，为本租户创建、发布、停用不可变的 Tool 版本，并配置受限超时。参数 Schema 由服务端适配器生成并在发布和装配时核对；不接受任意代码、URL、命令或密钥。
2. 管理员能在 Agent 草稿版本绑定同租户已发布的 Tool 版本；发布后绑定不可变。新 Run 只能选 Agent 版本中仍可供新建的工具配置，执行时使用 Run 固定的工具版本。既有 M6.1 版本及无 Agent 版本的 Run 保留原有三个内置 Tool 行为。
3. Registry 向模型声明的工具与可调用的工具相同。未知工具、非法参数、越租户配置、禁用后新建和适配器故障安全失败；停用后旧 Run 的重放和审批恢复仍使用原版本。
4. 认证、管理员角色、CSRF、数据库约束和恢复路径均有对应验证；文档与开发报告记录实际结果和边界。当前制造模拟数据尚未按租户拆分，Tool 配置范围不等于业务数据行级授权。

## 实施计划

| 区域 | 文件与依赖 |
| --- | --- |
| 数据库与服务 | 新增 `0010` 迁移、`platform_services/configuration/tool_repository.py`，并扩展 Agent 配置仓库：租户 Tool 版本、Agent 版本绑定、状态与 Run 新建资格。依赖 M6.1 的 Agent/Run 外键。 |
| API | 新增 `forgeagent_api/tool_configs.py`，扩展 `agent_configs.py` 及 `main.py`：管理员配置和草稿绑定入口。 |
| 执行 | 在 Worker 中按 Run 固定版本加载只读适配器及超时，构造单一 Registry 供模型声明和 Agent Loop 调用；旧版本使用固定内置回退。 |
| 证据 | 增加关键 HTTP、PostgreSQL 和 Worker 测试；更新 PRD、ARCHITECTURE、DATABASE、ADR、DEVELOPMENT_PLAN、开发日志及 API 说明。 |

## 风险与测试

- Tool 停用与 Run 新建存在竞态：创建事务锁住状态，数据库 INSERT 再核对；已有 Run 只读固定配置。
- 历史 Agent 版本没有 Tool 绑定，迁移须明确标注兼容策略，不能让新草稿隐式绕过受控 Registry。
- 配置的 JSON Schema 必须与代码实现一致；超时不得超过适配器上限，适配器异常不得把数据或凭据写进 Run 错误。
- 执行 `make migrate`、`make lint`、`make typecheck`、`make test`、`make eval`、`make test-integration`，并检查 Diff。

## 开发报告

### 实际修改

- 迁移 `0010_tool_versions` 新增租户内不可变 Tool 版本、Agent 版本绑定及 `tool_policy`。迁移前 Agent 版本标为 `legacy`；之后创建的 Agent 草稿自动绑定当前可用的三个内置只读适配器版本，管理员可在发布前替换为 1–3 个已发布版本。发布后集合不可更改。
- 参数 Schema 与描述由已编译适配器生成，并在 Tool 发布、Agent 发布、新 Run 选择和 Worker 装配时对照代码合同。超时限制为 0.1–10 秒；配置不能提供任意 URL、代码、命令或凭据。新 Run 的 API/事务检查和数据库触发器共同拒绝已停用或跨租户的版本；旧 Run 保留原 Tool 版本和超时用于执行及审批恢复。
- 新增管理员 Tool 配置 API 与 Agent 草稿工具绑定 API。Worker 只把 Run 固定集合装入 Registry，外部模型声明也从同一 Registry 生成。工具配置漂移在领取后以通用错误结束 Run，适配器执行异常只记录错误类型。规则模型若选择未绑定的工具，会按未知工具失败。
- 把制造工具的参数模型移到共享合同，保持发布配置与实际校验一致；更新产品、架构、数据库、ADR-015、API、README、路线图和开发日志。

### 实际验证

| 命令或检查 | 结果 |
| --- | --- |
| `make migrate` | PostgreSQL 从 `0009_agent_prompt_versions` 升至 `0010_tool_versions`。 |
| `make lint` | Ruff、格式和前端 ESLint 通过。 |
| `make typecheck` | Mypy 87 个源码文件与 Vue TypeScript 通过。 |
| `make test` | 后端 196 项通过、45 项 PostgreSQL 集成测试按默认配置跳过；前端 51 项通过。 |
| `make test-integration` | 真实 PostgreSQL 45 项通过，包含管理员 HTTP 到数据库的发布/绑定、租户越界、非法 Schema、状态约束、新 Run 拒绝、旧 Run 固定配置与最新发布版本选择。 |
| `make eval` | 固定规则样本 M3 4/4、M4.2 5/5；不能代表真实模型质量。 |
| `npm run build`、`docker compose --profile app config --quiet`、`git diff --check` | 前端构建、Compose 配置与 Diff 空白检查通过。 |
| `python3 -m pip wheel --no-deps --no-build-isolation --wheel-dir /tmp/forgeagent-m62-wheels ./backend` | wheel 构建通过，确认包含新 Tool 合同、配置仓库和 API 模块。 |
| `docker compose --profile app build --pull=false api worker`、本地镜像源码覆盖、`docker compose --profile app up -d --no-build --no-deps api worker` | API 与 Worker 镜像构建、最终源码装入本地镜像并启动；`/ready` 返回 200，OpenAPI 包含新 Tool 配置路由，Worker 记录 `worker_ready`。 |
| 容器 HTTP 与 Worker 真实队列链路 | 临时租户经登录、创建 Tool 版本、绑定/发布 Agent、创建规则 Run，Worker 只执行 `echo` 并完成；停用该 Tool 后新 Run 返回 422。临时租户、用户、配置和 Run 已清理。 |

首次全量集成测试在恢复扫描用例发现先前测试失败留下的外部模型排队 Run。该用例原先要求全局扫描结果与本测试的 ID 完全相等；改为只断言本用例创建的 ID 后，44 项全量集成测试通过。没有删除这些既存测试数据。
最终复核还发现新 Agent 草稿曾优先检查 revision 0，即使该版本已停用。已改为选择并校验各适配器最新的已发布版本，增加回归测试后，全量集成测试为 45 项通过。标准 Compose 构建先于这处修正完成；随后用该镜像作为本地依赖基础覆盖最终 `backend/` 源码，启动 API/Worker 做容器链路验证。仓库中的 Dockerfile 未修改，今后标准构建仍会从最终源码重新安装依赖。

### 学习与复盘

沿 `tool_catalog.py` → `tool_repository.py` → `0010_tool_versions.py` → `agent_configs.py` → `worker/main.py` → `Registry.invoke` 追踪一次工具发布和执行。重点解释：为什么模型声明与 Registry 必须同源；为什么 Agent 版本需要固定工具集合；为什么停用只阻止新 Run；为什么参数 Schema 要与实际 Pydantic 合同核对。对照集成测试观察 API、事务锁、触发器和运行时复核各自负责的边界。

### 风险与后续

- 当前只支持三个代码内置的只读适配器，制造模拟数据仍跨租户共用；M7.1 才实施工厂和产线数据范围授权。M6.3 增加管理界面、Workflow 和 Policy 配置。
- 后续若修改已发布适配器的参数 Schema 或描述，需保留原代码合同或制定显式迁移；当前 Worker 遇到合同漂移会安全失败，不能把数据库版本号理解为可以自动运行旧代码。
- 直接拥有数据库写权限的进程可绕过应用层发布校验写入伪造的 JSON Schema；Worker 仍会在执行前拒绝装载。正式配置审计、数据库角色和留存策略归 M8.4。
- 本轮未调用真实 DeepSeek；M5.4 在线契约及质量验收仍独立待办。仅有规则评估和离线适配器测试不能代替在线证据。

追踪分支：`codex/m6-tool-adapters`。
