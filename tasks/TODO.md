# ForgeAgent 任务清单

## 当前待办

- [x] 初始化本地 Git 仓库
- [x] 创建并绑定 GitHub 远程仓库
- [x] 补齐 PRD、ARCHITECTURE、DATABASE、DEVELOPMENT_PLAN、ADR 草稿
- [x] 建立 Issue 和 Pull Request 模板
- [x] 建立最小 CI 配置
- [x] 验证并完成 M0 工程骨架
- [x] 建立项目教学写作 Skill、内容任务模板和 M0 博客草稿
- [ ] 人工审阅 M0 博客草稿并决定发布渠道
- [x] 实现 M1 后端模拟 Harness Core 最小闭环
- [x] 验证容器版 API/Worker 镜像构建与完整 Compose 启动
- [ ] M5.4：可替换 Model Adapter、DeepSeek Responses 接入与独立评估样本（`M5_MODEL_ADAPTER.md`，进行中）
- [x] 为取消与 Step/Event 并发写入增加严格顺序保障及并发集成测试
- [x] M2 首切片：模拟生产数据查询与确定性日报 KPI
- [x] M2 基础交互页：输入模拟请求，查看 Run 事件与结果并取消任务（`M2_RUN_WORKSPACE.md`）
- [x] M2 生产日报只读 Tool 与演示 Run（`M2_PRODUCTION_TOOL.md`）
- [x] M2 质量、设备与异常分析演示（`M2_OPERATIONAL_ANALYSIS.md`）
- [x] M2 基础 Excel 分析报告下载（`M2_EXCEL_REPORT.md`）
- [x] M3：LangGraph Workflow、审批中断与恢复（`M3_APPROVAL_WORKFLOW.md`，本地演示）
- [x] M4.1：持久会话、轮次和历史工作台（`M4_SESSION_WORKSPACE.md`）
- [x] M4.2：Context Builder、模型接口与上下文评估（`M4_CONTEXT_BUILDER.md`）
- [x] M4.3：全局审批列表、报告列表和只读配置视图（`M4_COMPLETION.md`）
- [x] GitHub 仓库首批 M0–M4.1 工程课程（`WIKI_COURSE_V1.md`）
- [x] GitHub 仓库完整 M4 工程课程续篇：Context Builder 与运营工作台（`WIKI_COURSE_M4.md`）
- [x] M5.1：审批与报告生成的 Run 审计基础（`M5_AUDIT_FOUNDATION.md`，本地演示）
- [x] M5.2：本地身份、租户范围与历史数据归属；会话、Run、审批、报告、SSE 和审计查询使用服务端授权（`M5_IDENTITY_TENANCY.md`）
- [x] M5.3：OpenTelemetry API 到 Worker 的运行链路、结构化日志与本地 Collector 验证（`M5_OBSERVABILITY_FOUNDATION.md`）
- [x] M5.5：新 Run 显式选择并固定模型，Worker 按保存绑定执行与恢复（`M5_RUN_MODEL_BINDING.md`，本地规则路径已验收）
- [x] M5.6：外部模型固定制造命令的最终回答必须有匹配 Tool 证据，并从快照生成文字（`M5_MANUFACTURING_EVIDENCE.md`，本地验收完成）

## 后续里程碑（范围规划，具体任务启动时补验收）

拆分依据与依赖见 [开发计划](../docs/DEVELOPMENT_PLAN.md#里程碑与交付切片计数)。

- [x] M6.1：Agent 与 Prompt 版本配置（`M6_AGENT_PROMPT_VERSIONS.md`，本地验收完成）
- [x] M6.2：Tool 注册与只读适配器配置（`M6_TOOL_ADAPTERS.md`，本地验收完成）
- [x] M6.3：Workflow、Policy 与管理界面（`M6_WORKFLOW_POLICY_ADMIN.md`，本地验收完成）
- [x] M7.1：制造数据合同与范围授权（`M7_MANUFACTURING_DATA_SCOPE.md`，本地验收完成）
- [x] M7.2：MES/ERP 只读接入（`M7_MES_ERP_READONLY.md`，本地测试系统验收完成）
- [x] M7.3：知识文档导入与 MinerU 解析（`M7_KNOWLEDGE_IMPORT.md`，本地验收完成；真实 MinerU 质量待独立验收）
- [x] M7.4：检索、引用与评估（`M7_KNOWLEDGE_RETRIEVAL.md`，本地验收完成；仅词法基线）
- [x] M8.1：企业身份与账号生命周期（`M8_ENTERPRISE_IDENTITY.md`，本地协议替身验收完成）
- [x] M8.2：Langfuse、模型用量与预算（`M8_MODEL_USAGE_BUDGET.md`，本地验收完成；在线 Langfuse 待验收）
- [x] M8.3：持久报告与签发留存（`M8_DURABLE_REPORTS.md`，本地验收完成）
- [x] M8.4：不可变审计与保留策略（`M8_IMMUTABLE_AUDIT.md`，本地验收完成）
- [x] M9.1：部署与入口安全（`M9_DEPLOYMENT_SECURITY.md`，本地验收完成）
- [x] M9.2：恢复与容量验收（`M9_RECOVERY_CAPACITY.md`，本地验收完成）
- [x] M10.1：设备知识模型与文档归属（`M10_EQUIPMENT_TUTOR_QA.md`，本地验收完成）
- [x] M10.2：有引用的操机教程问答（`M10_EQUIPMENT_TUTOR_QA.md`，本地验收完成）
- [x] M10.3：安全门槛与学习验收（`M10_EQUIPMENT_TUTOR_QA.md`，本地验收完成）
