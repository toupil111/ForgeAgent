"""显式在线运行 M5.4 模型样本；无密钥时仅做离线样本校验。

在线报告保存到被 Git 忽略的本地目录，stdout 不输出 Prompt、回答或凭据。
这些样本还需人工审阅，自动通过不能等同真实模型质量验收。
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

from demo_tools import demo_registry
from harness_core.application.ports import (
    ContextTurn,
    ConversationContext,
    FinalAnswer,
    ToolCall,
    ToolObservation,
)
from harness_core.infrastructure.llm import (
    PROMPT_VERSION,
    DeepSeekResponsesModel,
    ModelSettings,
)
from harness_core.runtime.context import ContextBuilder
from harness_core.tools.registry import Registry
from pydantic import BaseModel, ConfigDict, Field


class GoldenTurn(BaseModel):
    """固定会话历史只使用仓库模拟数据。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    session_id: str
    run_id: str
    turn_index: int
    status: str
    prompt: str
    answer: str


class GoldenCase(BaseModel):
    """一个模型路由样本及可自动核对的客观事实。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    prompt: str
    history: list[GoldenTurn]
    expected_sources: list[str]
    expected_tool: str
    expected_arguments: dict[str, str | None]
    expected_found: bool
    required_answer_fragments: list[str]
    review_focus: str


class GoldenDataset(BaseModel):
    """样本仍等待人工审阅，不能称为正式真实模型基线。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int
    review_status: str
    cases: list[GoldenCase]


_DATASET_PATH = Path(__file__).parent / "datasets" / "m5_real_model_provisional.json"
_REPORTS_DIR = Path(__file__).parent / "reports"


def _context(case: GoldenCase) -> ConversationContext | None:
    if not case.history:
        return None
    session_id = case.history[0].session_id
    turns = [ContextTurn(**item.model_dump()) for item in case.history]
    return ContextBuilder().build(
        session_id, max(item.turn_index for item in turns) + 1, turns
    )


def _load_and_validate(tools: Registry) -> tuple[GoldenDataset, str]:
    data = _DATASET_PATH.read_bytes()
    dataset = GoldenDataset.model_validate_json(data)
    if dataset.schema_version != 1 or dataset.review_status != "pending_human":
        raise ValueError("Unsupported or incorrectly labeled real-model dataset")
    if not dataset.cases or len({case.id for case in dataset.cases}) != len(
        dataset.cases
    ):
        raise ValueError("Dataset must contain unique case IDs")
    for case in dataset.cases:
        tool = tools.get(case.expected_tool)
        if tool is None:
            raise ValueError(f"Unknown expected tool in case {case.id}")
        tool.arguments_model.model_validate(case.expected_arguments)
        context = _context(case)
        sources = list(context.source_run_ids) if context is not None else []
        if sources != case.expected_sources:
            raise ValueError(f"Context sources differ in case {case.id}")
        if not case.required_answer_fragments or not case.review_focus.strip():
            raise ValueError(f"Missing quality checks in case {case.id}")
    return dataset, hashlib.sha256(data).hexdigest()


async def _evaluate_case(
    case: GoldenCase, model: DeepSeekResponsesModel, tools: Registry
) -> dict[str, Any]:
    """只执行期望的只读 Tool；意外路由直接失败，不发起其他工具调用。"""
    started = perf_counter()
    checks: list[str] = []
    observed_tool: str | None = None
    observed_arguments: dict[str, object] | None = None
    answer: str | None = None
    error_type: str | None = None
    try:
        decision = await model.decide(case.prompt, [], context=_context(case))
        if not isinstance(decision, ToolCall):
            checks.append("first_decision_not_tool")
        else:
            observed_tool = decision.name
            observed_arguments = dict(decision.arguments)
            if decision.name != case.expected_tool:
                checks.append("wrong_tool")
            if observed_arguments != case.expected_arguments:
                checks.append("wrong_arguments")
            if not checks:
                result = await tools.invoke(decision.name, decision.arguments)
                if result.get("found") is not case.expected_found:
                    checks.append("wrong_business_result")
                observation = ToolObservation(
                    decision.name,
                    result,
                    arguments=decision.arguments,
                    call_id=decision.call_id,
                )
                followup = await model.decide(
                    case.prompt, [observation], context=_context(case)
                )
                if not isinstance(followup, FinalAnswer) or not followup.text.strip():
                    checks.append("second_decision_not_answer")
                else:
                    answer = followup.text
                    for fragment in case.required_answer_fragments:
                        present = (
                            re.search(rf"(?<!\d){re.escape(fragment)}(?!\d)", answer)
                            is not None
                            if fragment.isdecimal()
                            else fragment in answer
                        )
                        if not present:
                            checks.append("missing_required_fact")
    except Exception as exc:  # noqa: BLE001
        # HTTP 错误正文可能含敏感信息；只记录异常类型。
        error_type = type(exc).__name__
        checks.append("execution_error")
    return {
        "id": case.id,
        "automated_pass": not checks,
        "checks_failed": sorted(set(checks)),
        "observed_tool": observed_tool,
        "observed_arguments": observed_arguments,
        "answer_for_local_review": answer,
        "review_focus": case.review_focus,
        "error_type": error_type,
        "elapsed_ms": round((perf_counter() - started) * 1000),
        "human_review_status": "pending",
    }


def _write_private_report(report: dict[str, object], model_name: str) -> Path:
    """本地报告含模拟 Prompt 的模型回答，使用私有权限且不入 Git。"""
    _REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    safe_model = "".join(
        char if char.isalnum() or char in "-_" else "_" for char in model_name
    )
    path = _REPORTS_DIR / f"m5_model_{stamp}_{safe_model}_{uuid4().hex[:8]}.json"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")
    return path


async def _run(online: bool) -> int:
    tools = demo_registry()
    dataset, digest = _load_and_validate(tools)
    print(
        f"M5.4 model dataset: {len(dataset.cases)} cases validated; human review pending."
    )
    if not online:
        print("Online model evaluation not run. Use 'make eval-model' explicitly.")
        return 0

    try:
        settings = ModelSettings()
        secret = settings.deepseek_api_key
        if secret is None or not secret.get_secret_value():
            print(
                "Online evaluation requires DEEPSEEK_API_KEY in the local environment."
            )
            return 2
        model = DeepSeekResponsesModel(
            api_key=secret.get_secret_value(),
            model_name=settings.model_name,
            tools=tools,
            timeout_seconds=settings.model_timeout_seconds,
            max_output_tokens=settings.model_max_output_tokens,
            max_input_chars=settings.model_max_input_chars,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Online evaluation setup failed: {type(exc).__name__}")
        return 2
    results: list[dict[str, Any]] = []
    for case in dataset.cases:
        result = await _evaluate_case(case, model, tools)
        results.append(result)
        label = "PASS" if result["automated_pass"] else "FAIL"
        print(
            f"{label} {case.id}: {','.join(result['checks_failed']) or 'automated_checks'}"
        )
    passed = sum(bool(result["automated_pass"]) for result in results)
    report: dict[str, object] = {
        "created_at_utc": datetime.now(UTC).isoformat(),
        "provider": "deepseek",
        "model": settings.model_name,
        "prompt_version": PROMPT_VERSION,
        "dataset_sha256": digest,
        "dataset_review_status": dataset.review_status,
        "automated_passed": passed,
        "total_cases": len(results),
        "human_review_status": "pending",
        "results": results,
    }
    report_path = _write_private_report(report, settings.model_name)
    print(f"M5.4 online automated checks: {passed}/{len(results)} passed.")
    print(f"Local report for human review: {report_path}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="M5.4 DeepSeek evaluation with demo data"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--online", action="store_true", help="Call DeepSeek and save a local report"
    )
    mode.add_argument(
        "--validate", action="store_true", help="Validate dataset without API calls"
    )
    options = parser.parse_args()
    raise SystemExit(asyncio.run(_run(options.online)))
