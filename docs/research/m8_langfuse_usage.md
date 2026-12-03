# Langfuse v3 用量导出研究

访问日期：2026-12-03

官方 Langfuse Python SDK v3 基于 OpenTelemetry；缺少 public/secret key 时客户端为 disabled/no-op。Generation 可通过 `start_observation(..., as_type="generation")` 创建并传 `usage_details`、模型身份和 trace context，进程退出前应 `shutdown()`。

ForgeAgent 因此先提交 PostgreSQL 权威用量事件，再 best-effort 导出 Run ID、Step、Provider、模型、Token 和可选成本；不导出 Prompt、上下文、工具结果或回答。Langfuse 异常只记录异常类型。

来源：[Langfuse Python SDK](https://github.com/langfuse/langfuse-python)，官方仓库，访问于 2026-12-03。真实 Langfuse 项目、网络导出和 UI 关联仍需部署凭据后验收。
