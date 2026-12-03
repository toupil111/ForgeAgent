"""仅在 Worker 与显式模型评估中读取的外部模型配置。"""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from shared_kernel.secrets import read_secret_file


class ModelSettings(BaseSettings):
    """API 不实例化此类，因此不会读取外部模型密钥。"""

    model_provider: Literal["demo", "deepseek"] = "demo"
    model_name: Literal["deepseek-flash", "deepseek-v4-pro"] = "deepseek-flash"
    deepseek_api_key: SecretStr | None = None
    deepseek_api_key_file: Path | None = Field(default=None, exclude=True)
    model_timeout_seconds: float = Field(default=20.0, ge=1.0, le=60.0)
    model_max_output_tokens: int = Field(default=2048, ge=128, le=4096)
    model_max_input_chars: int = Field(default=12000, ge=1000, le=100000)
    # Deployment-maintained price book. Zero means cost is unavailable; tokens remain authoritative.
    model_input_cost_per_million_microusd: int = Field(default=0, ge=0)
    model_output_cost_per_million_microusd: int = Field(default=0, ge=0)

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[5] / ".env",
        extra="ignore",
    )

    @model_validator(mode="after")
    def require_enabled_provider_key(self) -> "ModelSettings":
        """显式启用外部模型时立即发现缺少凭据。"""
        if self.deepseek_api_key_file is not None:
            self.deepseek_api_key = SecretStr(
                read_secret_file(self.deepseek_api_key_file, setting_name="DEEPSEEK_API_KEY")
            )
        if self.model_provider == "deepseek" and (
            self.deepseek_api_key is None or not self.deepseek_api_key.get_secret_value().strip()
        ):
            raise ValueError("DEEPSEEK_API_KEY is required when MODEL_PROVIDER=deepseek")
        return self
