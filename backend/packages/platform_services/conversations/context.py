"""从 PostgreSQL 读取当前会话可供 Context Builder 选择的历史轮次。"""

from harness_core.application.ports import ContextTurn
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


async def load_completed_turns(
    engine: AsyncEngine, session_id: str, before_turn: int, *, limit: int = 32
) -> tuple[list[ContextTurn], int]:
    """只读取同会话较早的已完成轮次，不加载 Tool Step 或审批草稿。"""

    if not session_id or before_turn <= 0 or limit <= 0:
        raise ValueError("Invalid context query boundary")
    async with engine.connect() as connection:
        rows = (
            (
                await connection.execute(
                    text("""SELECT id, session_id, turn_index, status, prompt, result,
                                   count(*) OVER () AS total_completed
                            FROM runs
                            WHERE session_id = :session_id AND turn_index < :before_turn
                              AND status = 'completed' AND result IS NOT NULL
                            ORDER BY turn_index DESC LIMIT :limit"""),
                    {"session_id": session_id, "before_turn": before_turn, "limit": limit},
                )
            )
            .mappings()
            .all()
        )
    turns = [
        ContextTurn(
            session_id=str(row["session_id"]),
            run_id=str(row["id"]),
            turn_index=int(row["turn_index"]),
            status=str(row["status"]),
            prompt=str(row["prompt"]),
            answer=str(row["result"]),
        )
        for row in rows
    ]
    return turns, int(rows[0]["total_completed"]) if rows else 0
