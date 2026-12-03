"""验证上下文来源、顺序和预算，避免把会话历史无界拼入模型输入。"""

from harness_core.application.ports import ContextTurn
from harness_core.runtime.context import ContextBuilder


def turn(
    index: int,
    *,
    session_id: str = "A",
    status: str = "completed",
    prompt: str = "p",
    answer: str = "a",
) -> ContextTurn:
    return ContextTurn(session_id, f"run-{index}", index, status, prompt, answer)


def test_only_same_session_completed_earlier_turns_are_selected_in_order() -> None:
    history = [
        turn(4),  # 当前轮次不能成为自己的上下文。
        turn(3, status="failed"),
        turn(2, session_id="B"),
        turn(2),
        turn(1),
    ]

    context = ContextBuilder().build("A", 4, history)

    assert context.source_run_ids == ("run-1", "run-2")
    assert [item.turn_index for item in context.turns] == [1, 2]
    assert context.used_chars == 4
    assert context.omitted_turns == 0


def test_budget_uses_recent_contiguous_whole_turns_and_counts_omissions() -> None:
    history = [turn(1, prompt="older", answer="one"), turn(2, prompt="new", answer="two")]

    context = ContextBuilder(max_turns=2, max_chars=6).build("A", 3, history, total_completed=5)

    assert context.source_run_ids == ("run-2",)
    assert context.used_chars == 6
    assert context.omitted_turns == 4


def test_oversized_latest_turn_blocks_older_history_instead_of_skipping_it() -> None:
    context = ContextBuilder(max_chars=4).build(
        "A", 3, [turn(1), turn(2, prompt="very long", answer="reply")]
    )
    assert context.turns == ()
    assert context.omitted_turns == 2


def test_turn_limit_excludes_older_completed_history() -> None:
    context = ContextBuilder(max_turns=2, max_chars=100).build(
        "A", 5, [turn(1), turn(2), turn(3), turn(4)]
    )
    assert context.source_run_ids == ("run-3", "run-4")
    assert context.omitted_turns == 2
