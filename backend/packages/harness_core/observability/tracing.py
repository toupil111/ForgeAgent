"""显式 OpenTelemetry Trace：Run 来源与异步尝试用 Link 关联。"""

import logging
import re
from threading import Lock

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Link, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

_lock = Lock()
_provider: TracerProvider | None = None
_traceparent_pattern = re.compile(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}\Z")
logger = logging.getLogger(__name__)


def configure_tracing(
    service_name: str, endpoint: str | None = None, sample_ratio: float = 1.0
) -> None:
    """每个进程只配置一次；禁用导出时仍生成有效 TraceContext。"""

    global _provider
    if not 0.0 <= sample_ratio <= 1.0:
        raise ValueError("Trace sample ratio must be between 0 and 1")
    if _provider is not None:
        return
    with _lock:
        if _provider is not None:
            return
        provider = TracerProvider(
            resource=Resource.create({"service.name": service_name}),
            sampler=ParentBased(TraceIdRatioBased(sample_ratio)),
        )
        if endpoint and endpoint.strip():
            try:
                exporter = OTLPSpanExporter(endpoint=endpoint.strip(), timeout=3)
                provider.add_span_processor(BatchSpanProcessor(exporter))
            except Exception as exc:
                # 导出器初始化失败不阻断本地业务或 Run 创建。
                logger.warning(
                    "otel_exporter_unavailable", extra={"error_type": type(exc).__name__}
                )
        trace.set_tracer_provider(provider)
        _provider = provider


def shutdown_tracing() -> None:
    """进程退出时冲刷有限队列；重复调用安全。"""

    if _provider is not None:
        _provider.shutdown()


def get_tracer(name: str) -> Tracer:
    """调用方负责只把白名单元数据写入 Span 属性。"""

    return trace.get_tracer(name)


def current_traceparent() -> str | None:
    """只序列化当前服务端 Span；没有有效 Span 时不伪造来源。"""

    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None
    return f"00-{context.trace_id:032x}-{context.span_id:016x}-{int(context.trace_flags):02x}"


def link_from_traceparent(value: str | None) -> Link | None:
    """读取数据库里保存的 W3C 来源，损坏/旧数据不影响 Worker 执行。"""

    if not value or _traceparent_pattern.fullmatch(value) is None:
        return None
    extracted = TraceContextTextMapPropagator().extract(
        carrier={"traceparent": value}, context=Context()
    )
    context = trace.get_current_span(extracted).get_span_context()
    return Link(context) if context.is_valid else None
