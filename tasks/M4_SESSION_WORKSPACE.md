# M4.1 持久会话工作台

状态：Done

## 背景与目标

M3 的单轮页面在刷新后丢失当前 Run，也无法回看已完成任务的事件。M4 首个切片建立持久会话、按轮次保存 Run，并让工作台在刷新后恢复所选会话、查看历史执行、继续提交下一轮。已完成 Run 的审批、事件和 Excel 入口仍以服务端记录为准。

当前 `ManufacturingDemoModel` 只按**本轮固定命令**决策；会话历史在此切片用于持久展示和追踪，暂不注入模型。页面要明确写出这一能力边界。后续 M4.2 再设计 Context Builder 与真正利用前文的模型接口；完整审批列表、报告列表和配置视图按后续切片推进。

## 契约与验收

1. `POST /sessions` 创建会话；`GET /sessions` 按最近提交顺序分页列出；`GET /sessions/{id}` 查询；`GET /sessions/{id}/runs` 按轮次分页列出；`POST /sessions/{id}/runs` 使用 `client_turn_id` 幂等创建 Run 并入队。保留旧 `POST /runs` 与已有 Run API。
2. 同一会话同时只能有一条 `queued/running/waiting_approval` Run，由数据库唯一索引兜底。相同 `client_turn_id` 与相同 prompt 重试返回原 Run；同键不同 prompt 返回 409。Redis 投递失败时已提交的 queued Run 保留，由 M3 恢复扫描补投。
3. 每条会话 Run 有单调 `turn_index`；旧 Run 的会话字段为空且仍可通过原 ID 查询。会话创建和 Run/首事件在事务中提交。没有会话删除与正式用户权限，本地演示范围保持。
4. `GET /runs/{id}/events/history` 分页读取已保存事件。工作台从历史事件装载时间线，再对未终结 Run 建立 SSE，并按事件 ID 去重；切换会话或 Run 时旧请求和事件不能覆盖新选择。
5. 桌面与手机界面能创建、切换和恢复会话，按轮次展示消息，选择旧 Run 查看 Tool Step、审批和 Excel 下载。审批中的会话不能继续发新一轮；终态后可继续。页面说明模拟模型仍逐轮独立处理。

## 文件与顺序

1. 新增 `0004_sessions` 迁移和 `platform_services.conversations` 的 PostgreSQL repository；更新 Python 打包清单。设计会话行锁、部分唯一索引、幂等键和分页。
2. 新增 FastAPI 会话路由与应用命令；扩展 Run 查询的会话字段和事件历史接口。单元测试 HTTP 契约，集成测试 PostgreSQL 并发、幂等、审批阻塞和旧数据兼容。
3. 新增前端会话 API/状态管理，扩展单 Run 控件以加载历史；按现有深色制造控制台设计实现会话栏、轮次内容与选中 Run 详情，检查移动端。
4. 更新 PRD、架构、数据库、ADR、测试策略、README、开发日志、学习练习、任务清单；执行 `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建及容器浏览器验收。

## 风险与限制

- 无认证和租户隔离时，任何本地 API 调用可列出所有演示会话；不能部署到公开网络。
- 会话历史不等于模型上下文或记忆。本轮不改变模拟模型的决策来源，不将历史回答拼入 Prompt。
- Redis 与 PostgreSQL 不同事务；创建 Run 后投递失败仍返回已持久 ID，由扫描补投。客户端重试必须复用同一个 `client_turn_id`。
- 历史事件加载和 SSE 连接之间可能有重叠，按事件 ID 去重；切换会话需关闭旧连接并废弃迟到响应。

## 开发报告

### 完成功能与设计依据

- `0004_sessions` 建立 Session 与 Run 轮次字段；会话行锁、两组唯一约束和一个活动 Run 的部分唯一索引共同维护顺序与并发规则。旧独立 Run 的会话字段为空，仍可按 ID 查询。
- `platform_services.conversations` 负责会话分页、幂等轮次创建和先提交数据库再投递 Redis；API 提供会话与历史事件接口。Harness Core 和制造业务服务不导入会话包，Worker 继续按 Run ID 执行。
- Vue 工作台增加会话栏、轮次历史、旧 Run 的步骤与事件、审批和下载入口。前端在切换时废弃迟到请求，历史与 SSE 按事件 ID 去重；活动轮即使未被选中也定期刷新状态。
- 模型仍按本轮固定命令独立处理。M4.1 的多轮是历史与追踪能力，尚不是模型记忆。取舍见 ADR-006。

### 实际验证

| 命令或场景 | 结果 |
| --- | --- |
| `make migrate`、`alembic current` | 成功，当前 `0004_sessions (head)` |
| `make lint` | 首次发现 2 处 Ruff 格式差异，格式化后重跑通过；ESLint 通过 |
| `make typecheck` | Mypy 53 个源文件、前端 vue-tsc 通过 |
| `make test` | 后端 106 项通过，19 项集成测试按默认配置跳过；前端 23 项通过 |
| `make test-integration` | 真实 PostgreSQL 上 19 项通过，包括 5 项会话存储测试 |
| `make eval` | 固定规则演示 4/4 黄金样本通过；不衡量真实模型质量 |
| `npm run build --prefix frontend` | vue-tsc 与 Vite 生产构建通过 |
| `make compose-app`、Web 代理 `/api/ready` | API、Worker、Web 新镜像启动，`ready` 返回 200 |
| 真实容器 HTTP | 会话 `c08b4ea5-e6a6-47ae-bc97-e92e97773058` 的第一轮 `72772b36-bc1c-4fe8-920c-6409e43b77e9` 完成并保存 6 条事件；同键同输入重试返回同一 ID，改写输入返回 409；第二轮为 `turn_index=2`，输入“那昨天呢？”走 `echo` Tool |
| 真实浏览器桌面 | 会话 `86221c1e-501b-4d5a-94da-3cbf9b5dda6a` 的分析 Run `09e69163-70e8-43db-a986-a2ec63b14efb` 在待审批时禁用下一轮；批准后完成，保存 2 步/9 事件。Excel 实际下载并由 openpyxl 读到相同 Run ID 和批准标记。第二轮日报 Run `5e397e74-89ca-4d14-874b-403cabc9d2b6` 完成，保存 2 步/6 事件。切换会话、刷新、重开旧首轮后，步骤、历史事件与下载入口仍可见 |
| 真实浏览器手机 | 390px 视口新会话 `a6cc134d-3d13-4679-ad09-22e9f940c8af` 的 echo Run `fa864938-8177-419b-b065-405b545ad90a` 完成，2 步/6 事件；整页 `scrollWidth=375 < viewport=390`，控制台 0 错误、0 警告 |
| `git diff --check` | 通过 |

以上使用本地模拟数据，不涉及真实生产系统或外部 LLM。

### 追踪与限制

- 修改范围：后端会话迁移、Repository、应用命令、API、Run 查询与历史事件；前端 API、会话/Run 状态管理与页面；对应单元、集成和前端测试；PRD、架构、数据库、ADR、测试策略、README、学习练习和开发日志。
- 实现 Commit：`facae13`（`feat: add durable session workspace`）。PR：未创建。
- 尚无登录、租户隔离、正式审批授权、会话删除或留存策略，接口只在本机演示。历史不注入模型；Context Builder、全局审批与报告列表及配置视图进入后续 M4 切片。
