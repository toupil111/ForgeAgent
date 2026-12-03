"""单 Agent 执行循环：模型决策、工具调用、结果回传、终态记录。"""

from collections.abc import Callable, Mapping, Sequence

from harness_core.application.ports import (
    ConversationContext,
    FinalAnswer,
    FinalAnswerPolicy,
    Model,
    ModelUsageGovernor,
    RunStore,
    ToolCall,
    ToolObservation,
)
from harness_core.observability import get_tracer
from harness_core.tools.registry import Registry


class AgentLoop:
    """运行一次有步骤上限的 Run；不负责 HTTP、队列消费或业务计算。"""

    def __init__(
        self,
        model: Model,
        tools: Registry,
        store: RunStore,
        max_steps: int = 4,
        final_answer_policy: FinalAnswerPolicy | None = None,
        usage_governor: ModelUsageGovernor | None = None,
        model_provider: str | None = None,
        model_name: str | None = None,
    ) -> None:
        self.model = model
        self.tools = tools
        self.store = store
        self.max_steps = max_steps
        self.final_answer_policy = final_answer_policy
        self.usage_governor = usage_governor
        self.model_provider = model_provider
        self.model_name = model_name

    async def run(
        self,
        run_id: str,
        prompt: str,
        *,
        claimed: bool = False,
        previous_steps: Sequence[Mapping[str, object]] = (),
        defer_completion: Callable[[Sequence[ToolObservation]], bool] | None = None,
        context: ConversationContext | None = None,
    ) -> str | None:
        # 只有 queued Run 能被领取；重复入队或已取消的 Run 不会重新执行。
        if not claimed and not await self.store.claim(run_id):
            return None
        observations: list[ToolObservation] = []
        next_sequence = 1

        # Worker 重新领取过期 Run 时，从已提交的 Step 继续。Tool 当前只读；
        # 将来若接入写入 Tool，还要给外部业务操作增加独立幂等键。
        for step in previous_steps:
            sequence = step.get("sequence")
            kind = step.get("kind")
            status = step.get("status")
            payload = step.get("payload")
            if not isinstance(sequence, int) or sequence != next_sequence:
                await self.store.finish(run_id, "failed", "Stored step sequence is invalid")
                return None
            next_sequence += 1
            if status == "failed":
                await self.store.finish(run_id, "failed", "Previous execution failed")
                return None
            if status != "completed" or not isinstance(payload, Mapping):
                await self.store.finish(run_id, "failed", "Stored step is invalid")
                return None
            if kind == "tool":
                name, result = payload.get("name"), payload.get("result")
                if not isinstance(name, str) or not isinstance(result, Mapping):
                    await self.store.finish(run_id, "failed", "Stored tool result is invalid")
                    return None
                arguments = payload.get("arguments")
                call_id = payload.get("call_id")
                if arguments is not None and not isinstance(arguments, Mapping):
                    await self.store.finish(run_id, "failed", "Stored tool arguments are invalid")
                    return None
                if call_id is not None and not isinstance(call_id, str):
                    await self.store.finish(run_id, "failed", "Stored tool call ID is invalid")
                    return None
                observations.append(
                    ToolObservation(name=name, result=result, arguments=arguments, call_id=call_id)
                )
            elif kind == "model":
                answer = payload.get("answer")
                if not isinstance(answer, str):
                    await self.store.finish(run_id, "failed", "Stored answer is invalid")
                    return None
                if self.final_answer_policy is not None:
                    try:
                        checked = self.final_answer_policy.apply(
                            prompt, FinalAnswer(answer), observations, context=context
                        )
                        if not isinstance(checked, FinalAnswer) or checked.text != answer:
                            raise ValueError("Stored answer does not match final answer policy")
                    except Exception as exc:
                        # 已保存的旧 Step 也不能绕过当前证据门槛；错误只暴露类型。
                        await self.store.finish(run_id, "failed", type(exc).__name__)
                        return None
                if defer_completion is None or not defer_completion(observations):
                    await self.store.finish(run_id, "completed", answer)
                return answer
            else:
                await self.store.finish(run_id, "failed", "Stored step kind is invalid")
                return None

        for sequence in range(next_sequence, self.max_steps + 1):
            # 取消是协作式的：每次等待模型或工具后再检查，不能中断已发出的外部动作。
            if await self.store.is_cancelled(run_id):
                return None
            try:
                # 只记录决策类型和耗时；Prompt、历史和模型原始输出留在既有业务边界。
                with get_tracer(__name__).start_as_current_span(
                    "forgeagent.model.decide",
                    attributes={"run.id": run_id, "step.sequence": sequence},
                    record_exception=False,
                    set_status_on_exception=False,
                ) as model_span:
                    try:
                        if self.usage_governor is not None:
                            await self.usage_governor.check_budget(run_id)
                        decision = await self.model.decide(prompt, observations, context=context)
                        if self.usage_governor is not None:
                            if decision.usage is None:
                                raise RuntimeError("Model provider usage is unavailable")
                            if self.model_provider is None or self.model_name is None:
                                raise RuntimeError("Model usage identity is unavailable")
                            await self.usage_governor.record_usage(
                                run_id,
                                sequence,
                                self.model_provider,
                                self.model_name,
                                decision.usage,
                            )
                    except Exception as exc:
                        model_span.set_attribute("error.type", type(exc).__name__)
                        model_span.set_attribute("decision.kind", "error")
                        raise
                    model_span.set_attribute(
                        "decision.kind",
                        "final"
                        if isinstance(decision, FinalAnswer)
                        else "tool"
                        if isinstance(decision, ToolCall)
                        else "unsupported",
                    )
                if await self.store.is_cancelled(run_id):
                    return None
                if isinstance(decision, FinalAnswer):
                    if self.final_answer_policy is not None:
                        decision = self.final_answer_policy.apply(
                            prompt, decision, observations, context=context
                        )
                        if not isinstance(decision, FinalAnswer):
                            raise TypeError("Final answer policy returned an unsupported result")
                    step_payload: dict[str, object] = {"answer": decision.text}
                    if context is not None:
                        step_payload["context"] = context.metadata()
                    await self.store.record_step(
                        run_id, sequence, "model", "completed", step_payload
                    )
                    if defer_completion is None or not defer_completion(observations):
                        await self.store.finish(run_id, "completed", decision.text)
                    return decision.text
                if not isinstance(decision, ToolCall):
                    raise TypeError("Model returned an unsupported decision")
                await self.store.append_event(
                    run_id, "tool_started", {"name": decision.name, "sequence": sequence}
                )
                result = await self.tools.invoke(decision.name, decision.arguments, run_id=run_id)
                if await self.store.is_cancelled(run_id):
                    return None
                tool_payload: dict[str, object] = {
                    "name": decision.name,
                    "arguments": dict(decision.arguments),
                    "result": dict(result),
                }
                if decision.call_id is not None:
                    tool_payload["call_id"] = decision.call_id
                if context is not None:
                    tool_payload["context"] = context.metadata()
                await self.store.record_step(
                    run_id,
                    sequence,
                    "tool",
                    "completed",
                    tool_payload,
                )
                observations.append(
                    ToolObservation(
                        name=decision.name,
                        result=result,
                        arguments=decision.arguments,
                        call_id=decision.call_id,
                    )
                )
            except Exception as exc:
                if await self.store.is_cancelled(run_id):
                    return None
                # 这里只记录异常类型；不会把可能含敏感数据的原始错误写入运行记录。
                await self.store.record_step(
                    run_id, sequence, "execution", "failed", {"error": type(exc).__name__}
                )
                await self.store.finish(run_id, "failed", type(exc).__name__)
                return None

        # 模型一直选择工具时，以步骤上限终止，避免无界循环。
        if not await self.store.is_cancelled(run_id):
            await self.store.finish(run_id, "failed", "Step limit exceeded")
        return None
