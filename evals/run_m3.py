"""Run a deterministic golden set for M3 demo routing and approval gating.

This checks the simulated model and real registered read-only Tools. It does
not measure real LLM quality, permissions, or PostgreSQL recovery.
"""

import asyncio
from pathlib import Path

from demo_tools import demo_registry
from forgeagent_worker.main import _needs_approval
from forgeagent_worker.manufacturing_demo import ManufacturingDemoModel
from harness_core.application.ports import FinalAnswer, ToolCall, ToolObservation
from harness_core.tools.registry import Registry
from pydantic import BaseModel, ConfigDict, TypeAdapter


class GoldenCase(BaseModel):
    """Human reviewed routing, data and gate expectations for one demo prompt."""

    model_config = ConfigDict(extra="forbid", strict=True)

    id: str
    prompt: str
    expected_tool: str
    expected_arguments: dict[str, str | None]
    expected_found: bool | None
    approval_required: bool
    expected_answer_contains: list[str]


async def _evaluate(case: GoldenCase, tools: Registry) -> list[str]:
    errors: list[str] = []
    model = ManufacturingDemoModel()
    choice = await model.decide(case.prompt, [])
    if not isinstance(choice, ToolCall):
        return ["first decision was not a ToolCall"]
    if choice.name != case.expected_tool:
        errors.append(f"tool {choice.name!r} != {case.expected_tool!r}")
    if dict(choice.arguments) != case.expected_arguments:
        errors.append("tool arguments differ from golden case")
    # Invoke even if routing drifted to make the business result and gate visible.
    result = await tools.invoke(choice.name, choice.arguments)
    if (
        case.expected_found is not None
        and result.get("found") is not case.expected_found
    ):
        errors.append(f"found {result.get('found')!r} != {case.expected_found!r}")
    observation = ToolObservation(choice.name, result)
    if _needs_approval([observation]) is not case.approval_required:
        errors.append("approval gate differs from golden case")
    answer = await model.decide(case.prompt, [observation])
    if not isinstance(answer, FinalAnswer):
        errors.append("second decision was not a FinalAnswer")
    else:
        for fragment in case.expected_answer_contains:
            if fragment not in answer.text:
                errors.append(f"answer missing {fragment!r}")
    return errors


async def _run() -> int:
    path = Path(__file__).parent / "datasets" / "m3_demo_routing.json"
    cases = TypeAdapter(list[GoldenCase]).validate_json(path.read_bytes())
    tools = demo_registry()
    failures = 0
    for case in cases:
        try:
            errors = await _evaluate(case, tools)
        except Exception as exc:  # noqa: BLE001
            # One broken case should still leave a result for every golden prompt.
            errors = [f"{type(exc).__name__}: {exc}"]
        if errors:
            failures += 1
            print(f"FAIL {case.id}: {'; '.join(errors)}")
        else:
            print(
                f"PASS {case.id}: {case.expected_tool}, approval={case.approval_required}"
            )
    print(
        f"M3 deterministic demo evaluation: {len(cases) - failures}/{len(cases)} passed"
    )
    print(
        "Scope: fixed demo routing/data/approval gate; no real LLM quality evaluation."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run()))
