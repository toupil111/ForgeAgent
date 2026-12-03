# M6.3 Workflow、Policy 与管理界面

状态：Implemented（本地、PostgreSQL、Compose 与浏览器验收完成；真实 DeepSeek 在线质量仍待 M5.4）

## 背景与范围

M6.1–M6.2 已把 Agent、Prompt 和只读 Tool 变成租户内可发布版本，但审批图、审批角色与配置发布仍主要固定在代码和 `/docs` 操作中。M6.3 将服务端已实现的审批 Workflow 与 Policy 合同纳入不可变版本，固定到 Agent 版本，并提供管理员可实际使用的配置控制台。

本切片不允许管理员提交任意 Python、图节点、SQL、Prompt 权限规则或外部地址。Workflow 与 Policy 只能引用服务端目录中已编译的合同；Policy 可选择标准审批角色或更严格的仅管理员审批。制造计算、Run 状态机、租户边界和审批决定仍由服务端代码执行。

## 验收标准

1. 管理员可查看内置 Workflow/Policy 合同，创建、发布、停用本租户版本，并在 Agent 草稿发布前固定一组 Workflow 与 Policy。发布后的 Agent 治理绑定不可改写。
2. 新 Run 只能选择治理版本仍可用于新建的 Agent；旧 Run、审批中断和故障恢复继续使用创建时固定的 Agent、Workflow 与 Policy 版本。迁移前 Agent 版本保留原审批行为。
3. 服务端 Policy 决定有数据的制造分析是否进入审批，并校验当前用户角色是否能提交决定。标准 Policy 允许 `approver/admin`，严格 Policy 只允许 `admin`；Prompt 和浏览器状态不能放宽权限。
4. 配置发布、停用和 Agent 绑定写入最小配置审计。审计按租户读取，不保存 Prompt 正文、密钥或业务数据；正式不可变留存仍归 M8.4。
5. 管理员在 Vue 控制台完成 Agent/Prompt/Tool/Workflow/Policy 的创建、绑定和发布，看到加载、空、错误和成功状态；非管理员继续看到只读运行目录。桌面与移动视口均可操作。
6. 单元、真实 PostgreSQL、HTTP、Worker 审批恢复和前端测试覆盖配置校验、租户越界、角色收紧、版本固定和错误恢复；执行项目质量命令并记录实际结果。

## 实施计划

| 区域 | 文件与依赖 |
| --- | --- |
| 数据库 | 新增 `0011`：Workflow/Policy 版本、Agent 治理绑定、配置审计和数据库约束；依赖 `0010` 的 Agent/Tool 版本。 |
| 配置服务 | 新增服务端治理目录与 PostgreSQL Store；扩展 Agent 创建、发布、新 Run 解析和详情查询。 |
| Runtime 与权限 | Worker 按 Run 的 Agent 版本加载并验证治理合同；审批 API 按保存 Policy 校验角色。LangGraph 图仍由代码实现。 |
| 管理 API | 新增 Governance 目录、版本、绑定和审计路由；现有 Agent/Tool 发布操作补最小审计 actor。 |
| 前端 | 新增配置 API 与管理员控制台，采用“Policy Intelligence Room”方向：安静的深色操作面、版本轨道和发布工作区；非管理员保留只读目录。 |
| 证据 | 后端单元/集成、前端组件测试、质量命令、迁移、构建、Compose 与浏览器响应式验收；同步正式文档。 |

## 风险与测试

- 发布、停用与新建 Run 并发时，应用事务和数据库触发器都要核对 Agent、Workflow、Policy 状态与租户。
- Policy 只允许收紧审批角色；不能配置为无人审批或让模型文本充当授权。规则模型若使用不兼容治理合同应安全失败。
- 审批恢复必须读取旧 Run 固定的 Agent 治理绑定，即使对应版本后来停用。
- 管理页面包含多步版本操作，须在每次写入后重新读取服务端详情，不能用前端乐观状态伪造发布成功。
- 执行 `make migrate`、`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建与 Compose 验证。

## 开发报告

### 实际修改

- 迁移 `0011_workflow_policy_versions` 新增租户内不可变 Workflow/Policy 版本、Agent 版本治理绑定和最小配置审计。迁移前 Agent 版本标记为 `legacy`；新草稿自动固定当前已发布的服务端编译合同。
- Workflow 仅允许 `manufacturing_approval_v1`；Policy 仅允许标准审批与仅管理员审批两档。配置 JSON 是合同快照，不接受任意 Python、SQL、图节点、外部 URL、密钥或自定义权限表达式。
- Agent 发布后 Tool、Workflow 与 Policy 绑定不可改写。新 Run 会重新检查发布状态；旧 Run、审批恢复和 Worker 重放仍读取创建时固定版本。审批 API 按 Run 固定 Policy 在服务端校验 `approver/admin` 或仅 `admin`，不信任 Prompt 与浏览器状态。
- 新增治理目录、版本、发布、停用、绑定和审计 API；Agent/Tool/Workflow/Policy 的人工发布和停用记录租户范围审计，但不保存 Prompt 正文、密钥或制造业务数据。
- Vue 管理员配置控制室支持 Agent、Prompt、Tool、Workflow、Policy 的创建、组合、发布和状态回读；每次写操作后重新从服务端读取。非管理员继续使用只读配置目录。
- 更新 README、架构、数据库、ADR、API 与开发计划；前端采用 `onecorpus-ui-design` Skill 的 “Policy Intelligence Room” 方向，并为桌面和 390px 视口建立组件及浏览器证据。

### 实际验证

| 命令或检查 | 结果 |
| --- | --- |
| `make migrate` | PostgreSQL 从 `0010_tool_versions` 升至 `0011_workflow_policy_versions`。 |
| `make lint` | Ruff、格式和前端 ESLint 通过。 |
| `make typecheck` | Mypy 与 Vue TypeScript 通过。 |
| `make test` | 后端普通测试 199 项通过、47 项 PostgreSQL 集成测试按默认配置跳过；前端 53 项通过。 |
| `make test-integration` | 真实 PostgreSQL 47 项通过，覆盖租户隔离、状态流转、治理绑定、角色收紧、旧 Run 固定恢复与 Worker 合同复核。 |
| `make eval` | 固定规则样本 M3 4/4、M4.2 5/5；不能代表真实模型质量。 |
| `npm run build`、`docker compose --profile app config --quiet`、`git diff --check` | 前端生产构建、Compose 配置与 Diff 空白检查通过。 |
| Compose 运行态 | PostgreSQL、Redis、API、Worker、Web 正常运行；API healthy、Worker ready，Web 位于 `http://127.0.0.1:18080`。 |
| Playwright 真实浏览器 | 管理员创建 Agent/Prompt/草稿，固定三个 Tool 与 Workflow/Policy 后发布；服务端回读显示绑定禁用、停用入口和 Agent 发布审计。390×844 视口为单列布局，无横向溢出。 |

完整后端镜像重建时外部依赖下载约 35 KB/s，因预计耗时过长而中止；未据此声称重建通过。随后将最终 editable 源码同步到既有 API/Worker 镜像并重启，完成健康检查和真实页面验收。Web 使用最终前端构建重新部署。最终质量命令在开发报告完成后再次执行，以最新结果为准。

浏览器验收使用临时管理员 `codex-m6-verify@forgeagent.local` 和临时 Agent `m63-browser-check`；验收后精确删除该账号、认证会话、Agent、Prompt/Agent 版本及对应发布审计。自动创建的 revision 0 Tool/Workflow/Policy 保留，未删除既有用户、Run 或业务数据。

### 学习与复盘

沿 `governance_catalog.py` → `governance_repository.py` → `0011_workflow_policy_versions.py` → `governance_configs.py` → `runs.py` / `worker/main.py` → `AdminConfigurationView.vue` 追踪一条配置从目录、持久版本、Agent 固定，到 Run 审批授权和页面回读的路径。重点理解：配置为什么只能引用编译合同；为什么新 Run 重验状态而旧 Run保留固定版本；为什么 Policy 必须由服务端执行；为什么发布后只能停用、不能原地改写。

### 风险与后续

- 当前 Workflow 仍只有一个代码实现的 LangGraph 审批图，Policy 也只有两档收紧规则；配置平台没有变成通用低代码执行器，这是刻意的安全边界。
- 最小配置审计仍可由拥有数据库写权限的进程修改，正式不可变链、保留与导出策略留给 M8.4。
- 制造模拟数据仍未按工厂、产线授权；M7.1 必须先建立数据合同与范围校验，再接 MES/ERP 或知识库。
- 本轮未调用真实 DeepSeek。M5.4 在线供应商契约与质量基线仍独立待办，规则模型、离线替身和页面验收都不能替代该证据。

追踪分支：`codex/m6-workflow-policy-admin`。
