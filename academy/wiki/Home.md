# ForgeAgent 架构与技术专题

这里按技术问题阅读 ForgeAgent：为什么需要 Harness、组件怎样协作、关键状态保存在哪里、设计取舍是什么。文章以当前仓库的源码、测试和 ADR 为依据；不要求按开发里程碑顺序阅读。

## 从第一篇开始

[知识点 01：为什么 Agent 需要 Harness——从模型决策到可控执行](Knowledge-01-Agent-Loop-and-Harness.md) 解释平台与制造服务的边界、Agent Loop 和 Tool Registry 的执行路径、Run/Step/Event 的区别，以及超时、取消和恢复为何要由代码控制。文章引用 M5.1 的固定实现提交；随后交付的本地身份、租户范围控制与 OpenTelemetry 链路在文中单独标注。

以后若继续写专题，将参考[生产级 Agent Harness 知识体系](../../docs/learning/production_agent_harness_mindmap_and_prompt.md)中的运行与上下文、工具与执行、安全可靠、观测质量和平台运维。每篇独立说明问题、架构、源码证据与限制，不以 M 编号作为阅读顺序。

## 可选动手实验

此前的七篇实验课保留原路径，便于已有链接继续使用。[实验地图](Course-Map.md)列出全部内容与对应的历史分支；早期实验材料在 [`docs/learning`](../../docs/learning)。它们适合在阅读技术文章后，按需验证具体运行现象。

## 阅读边界

本专题所在的 `codex/m5-observability` 分支有本地模拟 Agent 与制造数据、审批、Run 审计、本地账号与租户范围控制，以及 OpenTelemetry 运行链路。真实 LLM、真实 MES/设备控制、企业身份源、制造数据细粒度授权和 Langfuse 仍待建设。`make eval` 的确定性样本不能证明真实模型质量。项目目标与实现状态分别见[开发计划](../../docs/DEVELOPMENT_PLAN.md)、[架构文档](../../docs/ARCHITECTURE.md)和[AI 工程实践](../../AI_ENGINEERING_PRACTICES.md)。
