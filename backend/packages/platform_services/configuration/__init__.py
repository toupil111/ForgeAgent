"""租户内的 Agent 和 Prompt 版本配置。"""

from platform_services.configuration.repository import (
    ConfigurationUnavailableError,
    PostgresAgentConfigStore,
)

__all__ = ["ConfigurationUnavailableError", "PostgresAgentConfigStore"]
