"""DeepSeek Responses 的离线契约与恢复边界，不发起外部网络请求。"""

import asyncio
import json
from collections.abc import Mapping

import httpx
import pytest
from forgeagent_worker.main import _build_loop
from forgeagent_worker.manufacturing_demo import ManufacturingDemoModel
from harness_core.adapters.demo import EchoTool
from harness_core.application.model_binding import ModelBinding
from harness_core.application.ports import (
    ContextTurn,
    ConversationContext,
    FinalAnswer,
    ToolCall,
    ToolObservation,
)
from harness_core.infrastructure.llm import (
    DeepSeekResponsesModel,
    ModelInputError,
    ModelResponseError,
    ModelSettings,
    ModelTransportError,
)
from harness_core.runtime.agent_loop import AgentLoop
from harness_core.tools.registry import Registry
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel, ValidationError
from shared_kernel.config import Settings

_FAKE_KEY = "test-only-secret-key"
_PRIVATE_PROMPT = "private prompt for a simulated shift"


def _message(text: str = "演示回答") -> dict[str, object]:
    return {
        "status": "completed",
        "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
    }


def _tool_call(
    name: str = "echo", arguments: str = '{"text":"hello"}', call_id: str = "call_123"
) -> dict[str, object]:
    return {
        "type": "function_call",
        "name": name,
        "arguments": arguments,
        "call_id": call_id,
    }


def _registry() -> Registry:
    tools = Registry()
    tools.register(EchoTool())
    return tools


class MemoryStore:
    """只保存验证工具调用和失败状态所需的 Run 行为。"""

    def __init__(self) -> None:
        self.status = "queued"
        self.steps: list[tuple[int, str, str, Mapping[str, object]]] = []
        self.events: list[str] = []
        self.result: str | None = None

    async def claim(self, run_id: str) -> bool:
        if self.status != "queued":
            return False
        self.status = "running"
        return True

    async def is_cancelled(self, run_id: str) -> bool:
        return self.status == "cancelled"

    async def append_event(self, run_id: str, kind: str, payload: Mapping[str, object]) -> None:
        self.events.append(kind)

    async def record_step(
        self,
        run_id: str,
        sequence: int,
        kind: str,
        status: str,
        payload: Mapping[str, object],
    ) -> None:
        self.steps.append((sequence, kind, status, payload))

    async def finish(self, run_id: str, status: str, result: str | None = None) -> bool:
        self.status = status
        self.result = result
        return True


def test_response_request_uses_registered_tools_and_observability_excludes_content() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {"type": "reasoning", "summary": [{"text": "private reasoning"}]},
                    {"type": "message", "content": [{"type": "output_text", "text": "  完成  "}]},
                ],
                "usage": {"input_tokens": 21, "output_tokens": 7, "total_tokens": 28},
            },
        )

    context = ConversationContext(
        session_id="session-1",
        turns=(ContextTurn("session-1", "old-run", 1, "completed", "昨天", "已处理"),),
        used_chars=5,
        omitted_turns=0,
    )
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    model = DeepSeekResponsesModel(
        _FAKE_KEY,
        "deepseek-flash",
        _registry(),
        transport=httpx.MockTransport(handler),
    )
    with provider.get_tracer(__name__).start_as_current_span("test-model-request"):
        decision = asyncio.run(model.decide(_PRIVATE_PROMPT, [], context=context))

    assert isinstance(decision, FinalAnswer)
    assert decision.text == "完成"
    assert decision.usage is not None
    assert (decision.usage.input_tokens, decision.usage.output_tokens) == (21, 7)
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == "https://api.deepseek.com/responses"
    assert request.headers["Authorization"] == f"Bearer {_FAKE_KEY}"
    payload = json.loads(request.content)
    assert payload["model"] == "deepseek-flash"
    assert payload["max_output_tokens"] == 2048
    assert [item["role"] for item in payload["input"]] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert payload["input"][-1]["content"] == _PRIVATE_PROMPT
    assert payload["tools"] == [
        {
            "type": "function",
            "name": "echo",
            "description": EchoTool.description,
            "parameters": EchoTool.arguments_model.model_json_schema(),
        }
    ]
    assert "previous_response_id" not in payload
    assert "store" not in payload
    attributes = exporter.get_finished_spans()[0].attributes
    assert attributes["model.provider"] == "deepseek"
    assert attributes["model.name"] == "deepseek-flash"
    assert attributes["model.usage.input_tokens"] == 21
    assert attributes["model.usage.output_tokens"] == 7
    assert _FAKE_KEY not in str(attributes)
    assert _PRIVATE_PROMPT not in str(attributes)
    assert "private reasoning" not in str(attributes)


def test_configured_prompt_content_and_version_are_sent_as_the_saved_binding() -> None:
    """发布版本切换时，适配器只使用调用方传入的固定系统指令。"""
    requests: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=_message())

    for instructions, version in (
        ("旧版本：只读已核实的生产数据。", "prompt-old-v1"),
        ("新版本：说明来源并拒绝缺失数据。", "prompt-new-v2"),
    ):
        model = DeepSeekResponsesModel(
            _FAKE_KEY,
            "deepseek-flash",
            _registry(),
            transport=httpx.MockTransport(handler),
            system_instructions=instructions,
            prompt_version=version,
        )
        assert asyncio.run(model.decide("普通问题", [])) == FinalAnswer("演示回答")
        assert model.prompt_version == version

    assert [payload["input"][0]["content"] for payload in requests] == [  # type: ignore[index]
        "旧版本：只读已核实的生产数据。",
        "新版本：说明来源并拒绝缺失数据。",
    ]


def test_agent_loop_pairs_tool_call_and_output_for_next_stateless_request() -> None:
    requests: list[dict[str, object]] = []
    replies = [
        {"status": "completed", "output": [_tool_call()]},
        _message("工具返回 hello"),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=replies.pop(0))

    tools = _registry()
    store = MemoryStore()
    model = DeepSeekResponsesModel(
        _FAKE_KEY, "deepseek-flash", tools, transport=httpx.MockTransport(handler)
    )
    answer = asyncio.run(AgentLoop(model, tools, store).run("run-1", "hello"))

    assert answer == "工具返回 hello"
    assert store.status == "completed"
    assert store.events == ["tool_started"]
    assert [step[1] for step in store.steps] == ["tool", "model"]
    assert store.steps[0][3]["call_id"] == "call_123"
    assert len(requests) == 2
    second_input = requests[1]["input"]
    assert second_input[-2] == {
        "type": "function_call",
        "call_id": "call_123",
        "name": "echo",
        "arguments": '{"text": "hello"}',
    }
    assert second_input[-1] == {
        "type": "function_call_output",
        "call_id": "call_123",
        "output": '{"text": "hello"}',
    }


@pytest.mark.parametrize("saved_call_id", [None, "call_123"])
def test_saved_tool_step_replays_without_reexecuting_tool(saved_call_id: str | None) -> None:
    requests: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=_message("恢复完成"))

    class CountingEcho(EchoTool):
        calls = 0

        async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
            self.calls += 1
            return await super().execute(arguments)

    tool = CountingEcho()
    tools = Registry()
    tools.register(tool)
    store = MemoryStore()
    store.status = "running"
    model = DeepSeekResponsesModel(
        _FAKE_KEY, "deepseek-flash", tools, transport=httpx.MockTransport(handler)
    )
    saved_payload: dict[str, object] = {
        "name": "echo",
        "arguments": {"text": "hello"},
        "result": {"text": "hello"},
    }
    if saved_call_id is not None:
        saved_payload["call_id"] = saved_call_id
    saved_steps = [
        {
            "sequence": 1,
            "kind": "tool",
            "status": "completed",
            "payload": saved_payload,
        }
    ]
    answer = asyncio.run(
        AgentLoop(model, tools, store).run(
            "run-1", "hello", claimed=True, previous_steps=saved_steps
        )
    )

    assert answer == "恢复完成"
    assert store.status == "completed"
    assert tool.calls == 0
    expected_call_id = saved_call_id or "call_replay_1"
    assert requests[0]["input"][-2]["call_id"] == expected_call_id
    assert requests[0]["input"][-1]["call_id"] == expected_call_id


@pytest.mark.parametrize(
    "response",
    [
        {"status": "incomplete", "output": [_tool_call()]},
        {"status": "completed", "output": [_tool_call(), _tool_call(call_id="call_456")]},
        {"status": "completed", "output": [_tool_call(), _message()["output"][0]]},
        {"status": "completed", "output": [_tool_call(name="missing")]},
        {"status": "completed", "output": [_tool_call(arguments="bad json")]},
        {"status": "completed", "output": [_tool_call(arguments='{"text":""}')]},
        {"status": "completed", "output": [_tool_call(arguments='{"text":"ok","extra":1}')]},
        {"status": "completed", "output": [_tool_call(call_id="invalid id")]},
        {"status": "completed", "output": [_tool_call() | {"status": "incomplete"}]},
        {"status": "completed", "error": {"message": "failure"}, "output": [_tool_call()]},
        {"status": "completed", "output": [_message(" ")["output"][0]]},
        {"status": "completed", "output": [{"type": "web_search_call"}]},
    ],
)
def test_invalid_or_multiple_decisions_are_rejected(response: dict[str, object]) -> None:
    model = DeepSeekResponsesModel(
        _FAKE_KEY,
        "deepseek-flash",
        _registry(),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response)),
    )

    with pytest.raises(ModelResponseError):
        asyncio.run(model.decide("hello", []))


@pytest.mark.parametrize("status_code", [302, 401, 429, 503])
def test_http_errors_do_not_include_provider_body(status_code: int) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status_code,
            headers={"Location": "https://example.invalid/steal"},
            text=f"provider details {_FAKE_KEY} {_PRIVATE_PROMPT}",
        )

    model = DeepSeekResponsesModel(
        _FAKE_KEY,
        "deepseek-flash",
        _registry(),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ModelTransportError) as caught:
        asyncio.run(model.decide(_PRIVATE_PROMPT, []))

    assert len(requests) == 1  # 不跟随供应商重定向转发 Authorization。
    assert _FAKE_KEY not in str(caught.value)
    assert _PRIVATE_PROMPT not in str(caught.value)


def test_success_status_with_invalid_json_is_rejected_without_body() -> None:
    model = DeepSeekResponsesModel(
        _FAKE_KEY,
        "deepseek-flash",
        _registry(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text=f"not-json {_FAKE_KEY} {_PRIVATE_PROMPT}")
        ),
    )
    with pytest.raises(ModelResponseError) as caught:
        asyncio.run(model.decide(_PRIVATE_PROMPT, []))
    assert _FAKE_KEY not in str(caught.value)
    assert _PRIVATE_PROMPT not in str(caught.value)


def test_transport_timeout_becomes_safe_failed_run() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"unsafe {_FAKE_KEY} {_PRIVATE_PROMPT}", request=request)

    tools = _registry()
    store = MemoryStore()
    model = DeepSeekResponsesModel(
        _FAKE_KEY, "deepseek-flash", tools, transport=httpx.MockTransport(handler)
    )
    asyncio.run(AgentLoop(model, tools, store).run("run-1", _PRIVATE_PROMPT))

    assert store.status == "failed"
    assert store.result == "ModelTransportError"
    assert store.steps == [(1, "execution", "failed", {"error": "ModelTransportError"})]
    assert _FAKE_KEY not in str(store.steps)
    assert _PRIVATE_PROMPT not in str(store.steps)


def test_invalid_replay_and_input_budget_fail_before_http_request() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_message())

    model = DeepSeekResponsesModel(
        _FAKE_KEY,
        "deepseek-flash",
        _registry(),
        transport=httpx.MockTransport(handler),
        max_input_chars=1000,
    )
    with pytest.raises(ModelInputError):
        asyncio.run(model.decide("x" * 1200, []))
    with pytest.raises(ModelInputError):
        asyncio.run(model.decide("hello", [ToolObservation("echo", {"text": "hello"})]))
    duplicated = ToolObservation(
        "echo", {"text": "hello"}, arguments={"text": "hello"}, call_id="call_1"
    )
    with pytest.raises(ModelInputError):
        asyncio.run(model.decide("hello", [duplicated, duplicated]))
    assert requests == []


def test_model_settings_fail_closed_and_shared_api_settings_have_no_model_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "MODEL_PROVIDER",
        "MODEL_NAME",
        "MODEL_TIMEOUT_SECONDS",
        "MODEL_MAX_OUTPUT_TOKENS",
        "MODEL_MAX_INPUT_CHARS",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    assert "deepseek_api_key" not in Settings.model_fields
    assert ModelSettings(_env_file=None).model_provider == "demo"
    with pytest.raises(ValidationError):
        ModelSettings(_env_file=None, model_provider="deepseek", deepseek_api_key=None)
    with pytest.raises(ValidationError):
        ModelSettings(_env_file=None, model_provider="deepseek", model_name="unknown")
    with pytest.raises(ValidationError):
        ModelSettings(_env_file=None, model_provider="deepseek", model_timeout_seconds=0)
    settings = ModelSettings(_env_file=None, model_provider="deepseek", deepseek_api_key=_FAKE_KEY)
    assert settings.deepseek_api_key is not None
    assert _FAKE_KEY not in repr(settings)


def test_worker_assembles_selected_model_without_changing_registered_tools() -> None:
    demo = _build_loop(  # type: ignore[arg-type]
        MemoryStore(), ModelSettings(_env_file=None, model_provider="demo")
    )
    external = _build_loop(
        MemoryStore(),  # type: ignore[arg-type]
        ModelSettings(_env_file=None, model_provider="deepseek", deepseek_api_key=_FAKE_KEY),
        ModelBinding.for_choice(
            "deepseek-flash", enabled_provider="deepseek", enabled_model_name="deepseek-flash"
        ),
    )

    # 改为外部 Worker 配置，也不能让既存的 demo Run 自动外发。
    still_demo = _build_loop(  # type: ignore[arg-type]
        MemoryStore(),
        ModelSettings(_env_file=None, model_provider="deepseek", deepseek_api_key=_FAKE_KEY),
        ModelBinding.demo(),
    )
    with pytest.raises(ValueError, match="saved model binding"):
        _build_loop(  # type: ignore[arg-type]
            MemoryStore(),
            ModelSettings(_env_file=None, model_provider="demo"),
            ModelBinding.for_choice(
                "deepseek-flash", enabled_provider="deepseek", enabled_model_name="deepseek-flash"
            ),
        )

    assert isinstance(demo.model, ManufacturingDemoModel)
    assert isinstance(external.model, DeepSeekResponsesModel)
    assert isinstance(still_demo.model, ManufacturingDemoModel)
    assert (
        [tool.name for tool in demo.tools.registered_tools()]
        == [tool.name for tool in external.tools.registered_tools()]
        == ["echo", "production_daily_kpis", "manufacturing_daily_analysis"]
    )


def test_successful_tool_response_is_validated_before_execution() -> None:
    model = DeepSeekResponsesModel(
        _FAKE_KEY,
        "deepseek-flash",
        _registry(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"status": "completed", "output": [_tool_call(arguments='{"text":"ok"}')]},
            )
        ),
    )
    decision = asyncio.run(model.decide("ok", []))

    assert decision == ToolCall("echo", {"text": "ok"}, "call_123")
