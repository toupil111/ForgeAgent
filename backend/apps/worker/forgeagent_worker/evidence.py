"""Compose independent final-answer evidence policies in a stable order."""

from collections.abc import Sequence

from harness_core.application.ports import (
    ConversationContext,
    FinalAnswer,
    FinalAnswerPolicy,
    ToolObservation,
)


class SequentialEvidencePolicy:
    def __init__(self, *policies: FinalAnswerPolicy) -> None:
        self.policies = policies

    def apply(
        self,
        prompt: str,
        answer: FinalAnswer,
        observations: Sequence[ToolObservation],
        *,
        context: ConversationContext | None = None,
    ) -> FinalAnswer:
        result = answer
        for policy in self.policies:
            result = policy.apply(prompt, result, observations, context=context)
        return result
