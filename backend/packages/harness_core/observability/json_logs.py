"""仅输出白名单字段的结构化日志；原始消息和异常文本不进入日志。"""

import json
import logging
import re
import sys
from datetime import UTC, datetime

from opentelemetry import trace

_event_pattern = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_uuid_pattern = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)
_label_pattern = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_id_fields = ("run_id", "tenant_id", "user_id")
_label_fields = ("attempt", "status", "error_type")
_handler: logging.Handler | None = None


class JsonLogFormatter(logging.Formatter):
    """日志只保留预先约定的事件名、标识与错误类型。"""

    def __init__(self, service_name: str) -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        candidate = getattr(record, "event_name", None)
        event = (
            candidate
            if isinstance(candidate, str) and _event_pattern.fullmatch(candidate)
            else "log_event"
        )
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "event": event,
        }
        for key in _id_fields:
            value = getattr(record, key, None)
            if isinstance(value, str) and _uuid_pattern.fullmatch(value):
                payload[key] = value.lower()
        for key in _label_fields:
            value = getattr(record, key, None)
            if isinstance(value, str) and _label_pattern.fullmatch(value):
                payload[key] = value
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            payload["trace_id"] = f"{context.trace_id:032x}"
            payload["span_id"] = f"{context.span_id:016x}"
        if record.exc_info is not None and record.exc_info[0] is not None:
            payload["error_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_json_logging(service_name: str) -> None:
    """用唯一 JSON handler 承接应用日志，避免已有纯文本 handler 泄漏正文。"""

    global _handler
    root = logging.getLogger()
    if _handler is None:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonLogFormatter(service_name))
        _handler = handler
    else:
        _handler.setFormatter(JsonLogFormatter(service_name))
    root.handlers[:] = [_handler]
    # Uvicorn 默认 access handler 会打印完整 URL（包括查询串）；统一走白名单格式器。
    for name in (
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
        "forgeagent_api",
        "forgeagent_worker",
        "harness_core",
        "platform_services",
        "domain_services",
    ):
        application_logger = logging.getLogger(name)
        application_logger.handlers.clear()
        application_logger.propagate = True
    root.setLevel(logging.INFO)
