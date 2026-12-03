# ForgeAgent 学习路线

这条路线用于培养 AI 工程判断力。每个阶段通过 ForgeAgent 的文档、任务和小实验巩固。

技术文章先读 [知识点 01：Agent Loop 与 Harness 的可控执行](../academy/wiki/Knowledge-01-Agent-Loop-and-Harness.md)：它围绕一个架构问题解释模块边界、数据流、源码依据和设计取舍，不按 M 阶段排课。此前的 [M0–M4 七篇动手实验](../academy/wiki/Course-Map.md)保留为可选验证材料；第 00–04 课使用 M4.1 基线，第 05–06 课使用完整 M4。公开仓库中的文章与实验以当前可访问的提交为准。

## 阶段一：可追溯开发

学习 Git、分支、Commit、Diff、Revert、Issue、Pull Request、AGENTS.md 和 ADR。

完成标准：能说明一项修改的需求来源、代码变化、验证方式和回退方法。

## 阶段二：代码质量和测试

学习 pytest、Vitest、Playwright、Ruff、Mypy、API 测试和数据库集成测试。

完成标准：能为一个功能写验收标准，选择测试层级，解释测试失败原因。

## 阶段三：Agent 运行和评估

学习 Agent Loop、Tool Calling、Context、Workflow、Checkpoint、Golden Dataset、Langfuse 和 Ragas。

完成标准：能追踪一次 Agent Run，判断工具是否选对，比较策略变化前后的质量。

先做 [M1 Agent Loop 练习](learning/m1_agent_loop_lab.md)，再做 [M3 审批与恢复练习](learning/m3_approval_workflow_lab.md)：亲自观察等待审批、相同决定重试、Worker 重启后的 Checkpoint 恢复，并区分业务审批记录与图执行位置。

接着做 [M4.1 会话与幂等练习](learning/m4_session_workspace_lab.md)：把页面的历史展示与模型实际读取的上下文区分开，观察同一客户端键重试、审批阻塞和刷新后事件恢复。

随后读 [M4.2 Context Builder 任务](../tasks/M4_CONTEXT_BUILDER.md)，亲自对照两个版本：M4.1 的 `那昨天呢？` 只会触发 `echo`，M4.2 则在同会话最近已完成轮次为固定日报或分析命令时按规则查询前一天。记录来源 Run ID、预算与跨会话隔离，再运行 `make eval` 的上下文固定样本。这里评估的是工程规则与数据流，不是真实 LLM 的理解能力。

最后查看 [全局审批、报告和配置视图](../tasks/M4_COMPLETION.md)：从列表进入 Run 复核，解释为什么审批在后端再次检查状态、为什么报告列表不能包含无数据的分析，以及为什么配置目录当前只读。

## 阶段四：自动化交付

学习 GitHub Actions、Docker、数据库迁移、版本号、发布记录和回滚。

完成标准：代码提交后能自动执行检查，发布有版本标记，失败后有恢复路径。

## 阶段五：平台化素养

学习权限、租户隔离、审计、成本控制、OpenTelemetry、模型路由、MCP 和部署扩展。

完成标准：能解释一次请求的权限边界、运行链路、成本来源和故障处理方式。

## 每周节奏

选一个真实模块或工程问题，阅读资料，写一页理解，用最小实验验证一个结论，把结果写入开发日志或 ADR，再复盘错误和未解决问题。
