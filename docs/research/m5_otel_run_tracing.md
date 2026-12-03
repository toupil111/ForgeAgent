# M5.3 研究：API 到 Worker 的 OpenTelemetry 关联

访问日期：2026-12-02。任务：[M5.3 OpenTelemetry 运行链路基础](../../tasks/M5_OBSERVABILITY_FOUNDATION.md)。

## 问题与版本

ForgeAgent 的 API 把 Run ID 写入 PostgreSQL 后投递 Redis，Worker 可能在数秒后领取，也可能在等待人工审批数小时后恢复。如何让这些执行尝试可按 Run ID 追踪，同时不把等待时间误记为一次连续执行，也不导出 Prompt 与凭据？

项目的 Python 要求为 `>=3.11`，目前本地安装的 `opentelemetry-api` 是传递依赖 `1.45.2`，尚未安装 SDK 或 OTLP 导出器。PyPI 于 2026-12-01 发布的 `opentelemetry-api`、`opentelemetry-sdk` 与 `opentelemetry-exporter-otlp-proto-http` 最新版本均为 **1.45.3**；SDK 1.45.3 精确依赖 API 1.45.3，HTTP 导出器 1.45.3 要求 SDK `~=1.45.3`，SDK 支持 Python `>=3.10`。因此实施时应给 SDK 与导出器使用匹配版本，并在安装后重新运行本仓库的测试。[API 版本](https://pypi.org/pypi/opentelemetry-api/1.45.3/json)、[SDK 依赖](https://pypi.org/pypi/opentelemetry-sdk/1.45.3/json)、[HTTP 导出器依赖](https://pypi.org/pypi/opentelemetry-exporter-otlp-proto-http/1.45.3/json)。

## 已核对的行为

| 问题 | 官方资料与结论 | ForgeAgent 用法 |
| --- | --- | --- |
| 谁创建 Trace？ | [Python 手动埋点文档](https://opentelemetry.io/docs/languages/python/instrumentation/)用 `TracerProvider` 初始化 SDK，并以 `Resource` 的 `service.name` 标识服务；[Python OTLP 文档](https://opentelemetry.io/docs/languages/python/exporters/)示例用 `BatchSpanProcessor` 与 HTTP `OTLPSpanExporter` 导出。 | API、Worker 在各自进程设置不同 `service.name`。即使没有导出端点，也要初始化 SDK Provider，才能为新 Run 生成有效起始 SpanContext；仅 API 包的默认 no-op tracer 不足以生成它。只在配置端点时装配导出器。 |
| 跨长时间等待如何关联？ | [OTel 概述的 Span Links](https://opentelemetry.io/docs/specs/otel/overview/#links-between-spans)明确提到跨 Trace、长时间异步处理；[Trace API 规范](https://opentelemetry.io/docs/specs/otel/trace/api/#link)要求 Link 指向 SpanContext，并建议已知关系在创建 Span 时加入以便采样决策。Python [`Tracer.start_as_current_span`](https://github.com/open-telemetry/opentelemetry-python/blob/main/opentelemetry-api/src/opentelemetry/trace/__init__.py)接受 `context` 和 `links`，[`Link`](https://github.com/open-telemetry/opentelemetry-python/blob/main/docs/api/trace.rst)持有 SpanContext。 | 新 Run 创建时存服务端起始上下文。Worker 每次领取、重试或审批恢复都创建**新的根跨度**，在创建时用 `Link(origin)` 关联；再以子跨度记录 Model 决策和 Tool 执行。Run ID 始终作为搜索键。不要让审批等待跨越一个未结束的父 Span。 |
| 怎样跨进程保存上下文？ | [Python TraceContext 传播](https://opentelemetry.io/docs/languages/python/instrumentation/#change-the-default-propagation-format)使用 W3C `traceparent`；[`SpanContext`](https://github.com/open-telemetry/opentelemetry-python/blob/main/opentelemetry-api/src/opentelemetry/trace/span.py)保存 Trace ID、Span ID 与 TraceFlags。 | 可在 Run 的可空字段中保存服务端生成的 `traceparent`，由 Worker 解析后构造 Link；旧 Run 的 NULL 字段按 Run ID 记录无 Link 尝试。不要接受浏览器传来的 `traceparent` 作为可信起始上下文，也不要把追踪字段用于授权或状态机。 |
| 导出失败是否影响业务？ | [Python SDK `BatchSpanProcessor` 实现](https://github.com/open-telemetry/opentelemetry-python/blob/main/opentelemetry-sdk/src/opentelemetry/sdk/_shared_internal/__init__.py)在后台批量导出时捕获 exporter 异常，队列有容量上限；[SDK 文档](https://github.com/open-telemetry/opentelemetry-python/blob/main/docs/sdk/trace.export.rst)列出其队列和批量参数。 | 网络故障应只影响观测，不能回滚 Run；测试需验证 Collector 不可用时业务完成。应用启动或导出器构造配置错误仍要单独处理，不可仅凭后台异常处理推断启动必然成功。 |
| 哪些内容会泄露？ | Python [`start_as_current_span`](https://github.com/open-telemetry/opentelemetry-python/blob/main/opentelemetry-api/src/opentelemetry/trace/__init__.py)默认 `record_exception=True`、`set_status_on_exception=True`；自动异常事件可能带异常信息。 | 业务跨度建议设 `record_exception=False` 与 `set_status_on_exception=False`，只记录允许的 ID、操作名、耗时、结果和错误**类型**；Prompt、工具参数/结果、Cookie、CSRF、邮箱、报告内容及原始异常字符串不进跨度或结构化日志。首版用显式手动埋点，避免自动框架埋点在未审查字段范围内采集信息。 |

## 最小本地实验

在当前 `opentelemetry-api 1.45.2` 环境下，不安装新包，使用 `TraceContextTextMapPropagator` 把固定有效 `SpanContext` 写入内存字典，再提取并创建 `Link`：得到 `traceparent=00-00000000000000000000000000000001-0000000000000002-01`，提取后的 Trace ID、Span ID 均与源相同，`Link.context.is_valid=True`。这是 **API 格式实验**，没有运行 SDK、导出器或 ForgeAgent Worker，不能当成 M5.3 链路验收。

## 实施期发现：FastAPI 默认遥测边界

2026-12-02 的 Compose 联调解析到 FastAPI `0.165.0`。在尚未显式配置 FastAPI 遥测时，本地 Collector 实际收到框架生成的 HTTP 跨度，其中 `url.query` 含普通查询参数；携带客户端 `traceparent` 的请求还会让子跨度继承客户端 Trace ID。安装包中的 `TelemetryConfig` 提供 `tracing`、`logs`、`metrics` 和 `operation_spans` 开关，默认异常日志可包含异常消息与堆栈。因此 ForgeAgent 显式关闭框架默认遥测，改用只写 HTTP 方法、路由模板和状态码的项目跨度。创建 Run 时再开启独立服务端 Trace，以 Link 关联 HTTP 跨度。这个调整来自真实导出记录与隐私约束，不能只通过检查手写跨度的属性来判断整条链路安全。

## 实施建议与待验证项

1. 对齐 1.45.3 的 SDK 与 OTLP HTTP 导出器版本；Provider 在 API 与 Worker 进程各初始化一次，并在进程退出时关闭。未配置 OTLP 时保留有效本地 Trace 上下文但不外发。
2. 由服务端 API 创建 Run 的跨度生成起始上下文，并与 Run 在同一事务保存；Redis 仍仅传 Run ID。Worker 每次尝试建立独立根跨度及起始 Link，记录有限的 `run.id`、`tenant.id`、尝试类型、最终状态。审批决定在新的 API 请求跨度中记录，并以 Run ID 关联；是否也链接 Run 起点由真实 Trace 检索体验验证。
3. 先用内存导出器单测核对 Link、跨度树和字段白名单，再用本地 Collector 验证真实 HTTP/Worker 路径、故障与关闭时 flush。当前研究没有安装 SDK 或运行 Collector，因此这些行为仍待 M5.3 实施验证。
4. 对采样做明确选择：若源 Span 未采样，其 Link 仍有 ID，但下游是否导出取决于 Worker 的采样器；不要把“记录了 Run ID”误写成“所有尝试都能在 Collector 中找到”。首版本地演示可全采样，正式环境再设计采样与留存。
