"""以人工确认的固定样本检查 M4.2 上下文来源与受限追问路由。"""

import asyncio
from pathlib import Path

from forgeagent_worker.manufacturing_demo import ManufacturingDemoModel
from harness_core.application.ports import ContextTurn, ToolCall
from harness_core.runtime.context import ContextBuilder
from pydantic import BaseModel, ConfigDict, TypeAdapter


class GoldenTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    session_id: str
    run_id: str
    turn_index: int
    status: str
    prompt: str
    answer: str


class GoldenCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    session_id: str
    current_turn: int
    prompt: str
    history: list[GoldenTurn]
    expected_sources: list[str]
    expected_tool: str
    expected_arguments: dict[str, str | None]


async def _evaluate(case: GoldenCase) -> list[str]:
    turns = [ContextTurn(**item.model_dump()) for item in case.history]
    context = ContextBuilder().build(case.session_id, case.current_turn, turns)
    decision = await ManufacturingDemoModel().decide(case.prompt, [], context=context)
    errors: list[str] = []
    if list(context.source_run_ids) != case.expected_sources:
        errors.append("context sources differ")
    if not isinstance(decision, ToolCall):
        errors.append("first decision was not a ToolCall")
    elif (
        decision.name != case.expected_tool
        or dict(decision.arguments) != case.expected_arguments
    ):
        errors.append("tool choice or arguments differ")
    return errors


async def _run() -> int:
    path = Path(__file__).parent / "datasets" / "m4_context_demo.json"
    cases = TypeAdapter(list[GoldenCase]).validate_json(path.read_bytes())
    failures = 0
    for case in cases:
        errors = await _evaluate(case)
        if errors:
            failures += 1
            print(f"FAIL {case.id}: {'; '.join(errors)}")
        else:
            print(f"PASS {case.id}: {case.expected_sources} -> {case.expected_tool}")
    print(
        f"M4.2 deterministic context evaluation: {len(cases) - failures}/{len(cases)} passed"
    )
    print(
        "Scope: bounded session history and exact demo follow-up; no real LLM quality evaluation."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run()))
