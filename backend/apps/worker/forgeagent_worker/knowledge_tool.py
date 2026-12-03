"""Tenant-scoped read-only knowledge retrieval Tool."""

from collections.abc import Mapping

from domain_services.knowledge import KnowledgeSearchArguments, normalize_query
from platform_services.knowledge import PostgresKnowledgeStore
from pydantic import BaseModel


class KnowledgeSearchTool:
    name = "knowledge_search"
    description = "检索当前租户最近完成的知识文档版本；只读并返回可追溯片段。"
    arguments_model: type[BaseModel] = KnowledgeSearchArguments
    timeout_seconds = 5.0

    def __init__(
        self, store: PostgresKnowledgeStore, tenant_id: str, user_id: str | None = None
    ) -> None:
        self.store = store
        self.tenant_id = tenant_id
        self.user_id = user_id

    async def execute(self, arguments: BaseModel) -> Mapping[str, object]:
        assert isinstance(arguments, KnowledgeSearchArguments)
        query = normalize_query(arguments.query)
        hits = await self.store.search(
            self.tenant_id, query, limit=arguments.limit, user_id=self.user_id
        )
        return {
            "query": query,
            "retrieval": "lexical_v1",
            "citations": [item.citation(index) for index, item in enumerate(hits, start=1)],
        }
