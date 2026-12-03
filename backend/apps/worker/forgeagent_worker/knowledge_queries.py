"""Fixed knowledge command shared by demo routing and evidence policy."""

import re

_KNOWLEDGE_COMMAND = re.compile(r"知识查询\s+(.{2,200})", re.DOTALL)


def parse_knowledge_query(prompt: str) -> str | None:
    match = _KNOWLEDGE_COMMAND.fullmatch(prompt.strip())
    if match is None:
        return None
    query = " ".join(match.group(1).split())
    return query if 2 <= len(query) <= 200 else None
