"""Best-effort Langfuse v3 usage export; PostgreSQL remains authoritative."""

import logging
from pathlib import Path
from typing import Any

from harness_core.application.ports import ModelUsage
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from shared_kernel.secrets import read_secret_file

logger = logging.getLogger(__name__)


class LangfuseSettings(BaseSettings):
    """Worker-only exporter credentials; business records never depend on this sink."""

    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_secret_key_file: Path | None = Field(default=None, exclude=True)
    langfuse_base_url: str = "https://cloud.langfuse.com"

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[4] / ".env",
        extra="ignore",
    )

    @model_validator(mode="after")
    def load_secret_file(self) -> "LangfuseSettings":
        if self.langfuse_secret_key_file is not None:
            self.langfuse_secret_key = SecretStr(
                read_secret_file(self.langfuse_secret_key_file, setting_name="LANGFUSE_SECRET_KEY")
            )
        return self


class LangfuseUsageSink:
    """Export only identifiers and usage, never prompts, outputs, or credentials."""

    def __init__(self, settings: LangfuseSettings | None = None) -> None:
        from langfuse import Langfuse

        resolved = settings or LangfuseSettings()
        secret_key = (
            resolved.langfuse_secret_key.get_secret_value()
            if resolved.langfuse_secret_key
            else None
        )
        self._client: Any = Langfuse(
            public_key=resolved.langfuse_public_key,
            secret_key=secret_key,
            base_url=resolved.langfuse_base_url,
        )

    async def record(
        self,
        run_id: str,
        sequence: int,
        provider: str,
        model_name: str,
        usage: ModelUsage,
        cost_microusd: int | None,
    ) -> None:
        try:
            trace_id = self._client.create_trace_id(seed=run_id)
            observation = self._client.start_observation(
                name="forgeagent.model.usage",
                as_type="generation",
                trace_context={"trace_id": trace_id},
                model=model_name,
                usage_details={
                    "input": usage.input_tokens,
                    "output": usage.output_tokens,
                    "total": usage.total_tokens,
                },
                metadata={
                    "run_id": run_id,
                    "sequence": sequence,
                    "provider": provider,
                    "cost_microusd": cost_microusd,
                },
            )
            observation.end()
        except Exception as exc:  # Observability must not break the execution path.
            logger.warning(
                "langfuse_usage_export_failed",
                extra={
                    "event_name": "langfuse_usage_export_failed",
                    "error_type": type(exc).__name__,
                },
            )

    def shutdown(self) -> None:
        try:
            self._client.shutdown()
        except Exception as exc:
            logger.warning(
                "langfuse_shutdown_failed",
                extra={"event_name": "langfuse_shutdown_failed", "error_type": type(exc).__name__},
            )
