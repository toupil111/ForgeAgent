# ForgeAgent AI 工程开发素养规范

版本：v0.1

## 1. 目标

ForgeAgent 是长期建设的企业级 Agent 平台。项目需要让代码、模型输出、工具调用、运行成本和架构决策可追溯、可验证、可恢复。

每项工作都应能回答：

- 这段代码对应什么需求？
- 本次修改了哪些文件？
- 为什么采用这个方案？
- 如何证明功能正确？
- 出错后如何定位和恢复？
- 运行后如何观察质量、延迟和成本？

## 2. 固定开发循环

需求或 Issue → 验收标准 → 阅读项目规则和文档 → 检查 Git 状态 → AI 输出计划 → 小批量修改 → 检查 Diff → Lint、类型检查和测试 → 人工检查 → Commit 或 Pull Request → 更新文档和开发记录。

AI 生成的代码必须经过人工理解和项目验证。模型声称“已完成”不能作为验收依据。

## 3. 任务管理

每项开发任务都要有 Issue 或任务记录，包含背景、范围、涉及模块、验收标准、测试方案、风险和依赖。

统一使用以下状态：Backlog、Todo、In Progress、In Review、Testing、Done、Blocked。

验收标准必须可观察。例如 Tool Calling 模块需要具体到能注册工具、校验参数、处理超时、记录调用结果并通过对应测试。

## 4. Git 规范

`main` 保存稳定代码。新功能使用 `feature/<issue-number>-<short-name>`，缺陷修复使用 `fix/<issue-number>-<short-name>`，文档变更使用 `docs/<short-name>`。

提交前检查 `git status` 和 `git diff`。提交信息使用 Conventional Commits，例如 `feat: add tool registry`、`fix: handle tool timeout`、`test: add tool schema cases`、`docs: update architecture decision`。

共享分支回退优先使用 `git revert`。每个提交应表达一个完整、可理解的变更。

## 5. AI Coding 规范

开发前：

1. 阅读 `AGENTS.md`。
2. 阅读相关 Issue、PRD、架构文档和 ADR。
3. 检查分支和工作区状态。
4. 分析现有实现和调用关系。
5. 输出实施计划、涉及文件、风险和测试方案。
6. 对不明确的业务规则提出问题。

开发中：遵循目录边界和编码风格，只修改任务需要的文件，不擅自升级依赖，不删除现有功能和测试，不写入密钥、生产数据或敏感信息，复杂修改拆成可检查的小批次。

开发后：检查 Diff，执行格式检查、类型检查、相关测试，必要时执行集成测试、E2E 测试和 AI 评估，并记录实际执行的命令和结果。

不得把未执行的测试写成“通过”。

## 6. 测试分层

| 层级 | ForgeAgent 重点 |
| --- | --- |
| 静态检查 | Ruff、Mypy、前端类型检查 |
| 单元测试 | Tool Schema、Policy、KPI、状态机 |
| 集成测试 | FastAPI、PostgreSQL、Redis、LangGraph |
| E2E 测试 | 发起任务、执行工具、审批、交付报告 |
| AI 评估 | 工具选择、参数、检索、引用、回答质量 |
| 安全测试 | 越权调用、敏感信息、Prompt Injection |

第一阶段采用 pytest、Ruff、Mypy，前端采用 Vitest 和 Playwright。工具引入时记录用途和维护成本。

## 7. AI 评估和黄金数据集

Agent 系统需要验证工具选择、参数正确性、检索相关性、回答依据、任务完成、延迟和 Token 成本。

使用 `evals/` 保存黄金样本。每条样本记录问题、期望工具、期望上下文、验收标准和评估结果。修改 Prompt、Embedding、切片策略、Rerank 或工具路由后，重新运行相关样本并记录变化。

## 8. 可观测性

一次 Agent Run 至少关联 Trace ID、Session ID、User ID、Run ID、Agent、Workflow、Prompt 和模型版本、工具调用、知识库版本、步骤时间、重试次数、Token、成本、最终状态和人工反馈。

使用结构化日志、OpenTelemetry 和 Langfuse。日志不得写入 API Key、密码和未经处理的敏感信息。

## 9. 安全和权限

- 密钥使用环境变量或密钥管理服务。
- Tool Registry 只暴露注册且获授权的工具。
- 权限判断由服务端 Policy 执行。
- 数据库、文件系统和外部 API 遵循最小权限原则。
- 生产数据访问需要租户、用户和数据范围隔离。
- 高风险写操作需要参数范围校验、幂等键、审计记录和人工审批。
- Agent 可以查询和分析制造数据，设备写入能力必须经过独立控制系统和授权流程。

## 10. 文档和决策记录

`README.md` 说明项目用途和启动方式。`docs/PRD.md` 说明产品范围。`docs/ARCHITECTURE.md` 说明模块边界。`docs/DATABASE.md` 说明数据模型。`docs/DEVELOPMENT_PLAN.md` 说明里程碑。`docs/ADR.md` 记录架构决定。`docs/DEVELOPMENT_LOG.md` 记录进展。`CHANGELOG.md` 记录版本变化。

架构变化时追加 ADR，保留决策原因和影响。

## 11. 学习习惯

每次学习和开发保持一个小闭环：阅读真实问题或模块，写下理解和验收条件，让 AI 解释方案，自己检查代码和 Diff，运行最小验证，把结论写入文档或开发日志。

优先培养判断能力，先能读懂任务、识别风险、解释测试结果和追踪一次变更。

## 12. 开发报告模板

```markdown
# 开发报告
## 任务
- Issue：
- 目标：
- 验收标准：
## 修改
- 完成功能：
- 修改文件：
- 关键决策：
## 验证
- 执行命令：
- 结果：
- 未执行的检查及原因：
## 追踪
- Commit：
- PR：
- 相关文档：
## 风险和后续
- 未解决问题：
- 潜在风险：
- 后续任务：
```
