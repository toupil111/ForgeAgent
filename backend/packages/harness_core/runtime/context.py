"""会话上下文的确定性选择规则，不依赖数据库或具体模型供应商。"""

from collections.abc import Sequence

from harness_core.application.ports import ContextTurn, ConversationContext


class ContextBuilder:
    """从已完成历史中按轮次倒序选择最近的整轮内容。"""

    def __init__(self, max_turns: int = 4, max_chars: int = 1600) -> None:
        if max_turns <= 0 or max_chars <= 0:
            raise ValueError("Context limits must be positive")
        self.max_turns = max_turns
        self.max_chars = max_chars

    def build(
        self,
        session_id: str,
        before_turn: int,
        candidates: Sequence[ContextTurn],
        *,
        total_completed: int | None = None,
    ) -> ConversationContext:
        if not session_id or before_turn <= 0:
            raise ValueError("Context requires a session and positive current turn")
        # 数据库查询已按完成状态过滤；这里再次核对来源，防止适配器错误泄漏其他会话。
        eligible = sorted(
            (
                turn
                for turn in candidates
                if turn.session_id == session_id
                and 0 < turn.turn_index < before_turn
                and turn.status == "completed"
                and turn.answer
            ),
            key=lambda turn: turn.turn_index,
            reverse=True,
        )
        selected: list[ContextTurn] = []
        used_chars = 0
        for turn in eligible:
            if len(selected) >= self.max_turns:
                break
            size = len(turn.prompt) + len(turn.answer)
            if used_chars + size > self.max_chars:
                # 在已完成候选中不跳过过大的近轮去读取更老的轮次，也不截断命令。
                break
            selected.append(turn)
            used_chars += size
        count = len(eligible) if total_completed is None else total_completed
        if count < len(selected):
            raise ValueError("Total completed count is smaller than selected context")
        return ConversationContext(
            session_id=session_id,
            turns=tuple(reversed(selected)),
            used_chars=used_chars,
            omitted_turns=count - len(selected),
        )
