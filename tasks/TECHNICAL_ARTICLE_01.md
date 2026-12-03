# 技术专题首篇：Agent Loop 与 Harness 的可控执行

状态：Done

## 需求与验收

用户希望读到按技术知识点组织的架构文章，解释设计原因、组件关系、源码与取舍，而非按 M 阶段操作的课程。本轮只交付一篇，以 `docs/learning/production_agent_harness_mindmap_and_prompt.md` 中的 Agent Runtime / Loop 为主题，并把它放在 GitHub 仓库 Markdown 的首要阅读入口。

1. 正文从 ForgeAgent 的平台/制造边界引入 Agent Loop，再解释 Model 决策、Registry、业务 Tool、RunStore 和 Worker 的数据流、状态记录、失败与取消；至少一张有助于理解的图。
2. 每个“已实现”判断都有当前源码、测试或 ADR 依据；说明演示模型、只读工具、协作式取消、等待超时与正式 Policy 的边界。未来能力明确标为规划。
3. 采用技术博客结构：问题、设计约束、架构与数据流、关键源码、设计取舍、验证证据、适用边界。少量验证命令放文末；不写“先预测、跟着做、自检答案”。
4. GitHub 阅读入口先展示本文；原七篇保持原路径并标为可选动手实验，避免旧链接失效。本轮不按里程碑重写其余文章。

## 文件、依赖和风险

- 新文章：`academy/wiki/Knowledge-01-Agent-Loop-and-Harness.md`；证据笔记：`docs/knowledge/agent_loop_harness_evidence.md`。
- 导航：`academy/wiki/README.md`、`Home.md`、`_Sidebar.md`、根 `README.md`、`docs/LEARNING_PATH.md`；写作边界：`docs/CONTENT_WORKFLOW.md`；任务和开发记录。
- 依据实现提交 `74c8b39`、初始 Agent Loop 提交 `0495ac1`，以及当前相关源码、测试与 ADR。主要风险是把 M1 的历史能力、当前 M5.1 能力和未来蓝图混写；引用版本要在正文说清。

## 验证计划

- 用 `git show` 核对代码摘录与固定提交；检查文中所有相对链接、Mermaid 与 Markdown 代码块。
- 运行与正文事实直接相关的 Agent Loop / Registry 测试；记录实际数量。文档修改完成后检查 `git diff --check`，并在 GitHub 上打开新文章和首页，确认可直接阅读。
- 不因文档改动重复全仓应用测试；以前的 M5.1 检查结果只能按历史证据引用。

## 开发报告

- 已完成[知识点 01 技术文章](../academy/wiki/Knowledge-01-Agent-Loop-and-Harness.md)和[源码证据笔记](../docs/knowledge/agent_loop_harness_evidence.md)。文章按技术问题组织，解释 Hybrid Runtime 中 Agent Loop、Registry、Worker、业务服务和持久状态的边界；原七篇实验课保留为可选资料。
- 对照实现提交 `74c8b39` 与最初 Loop 提交 `0495ac1` 核对正文。审阅指出的审批草稿/图中断时序、Model 端口没有 Tool Schema、RunStore 数据流和超时范围已修正；再次事实审核无剩余问题，文章状态标为 `reviewed`。
- 2026-12-01 本地定向运行：`cd backend && ../.venv/bin/pytest -q tests/unit/test_agent_loop.py tests/unit/test_manufacturing_demo.py`，**19 passed**；`cd backend && FORGEAGENT_INTEGRATION=1 ../.venv/bin/pytest -q tests/integration/test_run_store.py`，真实 PostgreSQL 上 **3 passed**。另核对两段代码摘录与 `74c8b39` 完全一致、所有本轮导航的相对链接和固定提交路径可解析，`git diff --check` 通过。本轮文档修改未重跑全仓应用测试。
- 内容提交：`49ba23f`，已推送到 `origin/codex/architecture-knowledge-series`。已登录的 GitHub 浏览器实际打开仓库内 `academy/wiki/Home.md`，确认首要入口指向本文；从首页进入 `Knowledge-01-Agent-Loop-and-Harness.md` 后，确认完整 Markdown 正文可阅读。未来若继续写专题，沿 Harness 知识体系选具体问题独立成篇；本轮没有批量生成文章。

## 2026-12-02 · GitHub 阅读入口复核

- 用户请求将文章推到 GitHub Wiki；本轮沿用已推送的 `academy/wiki/` 仓库 Markdown 阅读入口。
- 发布复核发现文章基线 `74c8b39` 之后已交付 M5.2 本地身份与租户边界、M5.3 OpenTelemetry 链路。已在文章和专题首页标注版本范围并更新现行状态；原有代码摘录、历史测试数字及固定源码链接已核对，本轮没有重新运行应用测试。
- 验证计划：检查 `git diff --check`、相对链接、相关提交存在性和 GitHub 页面渲染；推送后记录远端可访问的文章链接。
