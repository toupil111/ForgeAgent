"""TraceContext 往返与结构化日志白名单。"""

import json
import logging

from harness_core.observability import (
    JsonLogFormatter,
    configure_json_logging,
    configure_tracing,
    current_traceparent,
    get_tracer,
    link_from_traceparent,
)
from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags


def test_traceparent_roundtrip_and_invalid_origin() -> None:
    source = SpanContext(
        trace_id=0x1234,
        span_id=0x5678,
        is_remote=False,
        trace_flags=TraceFlags(1),
    )
    with trace.use_span(NonRecordingSpan(source)):
        saved = current_traceparent()
    assert saved == "00-00000000000000000000000000001234-0000000000005678-01"
    link = link_from_traceparent(saved)
    assert link is not None
    assert link.context.trace_id == source.trace_id
    assert link.context.span_id == source.span_id
    assert link_from_traceparent(None) is None
    assert link_from_traceparent("00-" + "0" * 32 + "-" + "0" * 16 + "-01") is None
    assert link_from_traceparent("attacker-controlled-traceparent") is None


def test_configured_sdk_generates_origin_without_exporter() -> None:
    configure_tracing("forgeagent-test")
    configure_tracing("forgeagent-test")  # 应用工厂重复构造不能替换全局 Provider。
    with get_tracer("forgeagent.test").start_as_current_span(
        "run.created", record_exception=False, set_status_on_exception=False
    ):
        origin = current_traceparent()
    assert origin is not None
    assert link_from_traceparent(origin) is not None


def test_json_log_formatter_excludes_message_and_exception_text() -> None:
    record = logging.LogRecord(
        name="forgeagent.worker",
        level=logging.ERROR,
        pathname="worker.py",
        lineno=1,
        msg="Prompt and password should never be emitted",
        args=(),
        exc_info=(ValueError, ValueError("secret token"), None),
    )
    record.run_id = "e447b9d4-85eb-432a-bddb-978bc5ac5b7e"
    record.tenant_id = "a31219d0-8b4c-42f5-a8ac-7a01df8b6fed"
    record.cookie = "session-secret"
    payload = json.loads(JsonLogFormatter("forgeagent-worker").format(record))
    assert payload["event"] == "log_event"
    assert payload["run_id"] == "e447b9d4-85eb-432a-bddb-978bc5ac5b7e"
    assert payload["tenant_id"] == "a31219d0-8b4c-42f5-a8ac-7a01df8b6fed"
    assert payload["error_type"] == "ValueError"
    assert payload["service"] == "forgeagent-worker"
    assert "password" not in json.dumps(payload)
    assert "secret" not in json.dumps(payload)
    assert "cookie" not in payload


def test_uvicorn_access_log_uses_safe_json_handler() -> None:
    """默认访问日志可能携带用户查询串，不能保留 Uvicorn 的纯文本 handler。"""
    root = logging.getLogger()
    original_root_handlers = root.handlers[:]
    original_root_level = root.level
    access = logging.getLogger("uvicorn.access")
    original_handlers = access.handlers[:]
    original_propagate = access.propagate
    try:
        access.addHandler(logging.StreamHandler())
        access.propagate = False
        configure_json_logging("forgeagent-api")
        assert access.handlers == []
        assert access.propagate is True
    finally:
        root.handlers[:] = original_root_handlers
        root.setLevel(original_root_level)
        access.handlers[:] = original_handlers
        access.propagate = original_propagate
