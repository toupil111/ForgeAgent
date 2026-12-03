"""仅由 Worker 读取的 MES / ERP 测试来源配置。"""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from shared_kernel.secrets import read_secret_file


class ManufacturingSourceSettings(BaseSettings):
    """来源地址和凭据不进入 API、Agent 配置或 Tool 参数。"""

    manufacturing_source_mode: Literal["demo", "test_http"] = "demo"
    manufacturing_source_base_url: str | None = None
    manufacturing_source_api_key: SecretStr | None = None
    manufacturing_source_api_key_file: Path | None = Field(default=None, exclude=True)
    manufacturing_source_timeout_seconds: float = Field(default=3.0, ge=0.1, le=10.0)

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[4] / ".env",
        extra="ignore",
    )

    @model_validator(mode="after")
    def require_test_http_connection(self) -> "ManufacturingSourceSettings":
        if self.manufacturing_source_api_key_file is not None:
            self.manufacturing_source_api_key = SecretStr(
                read_secret_file(
                    self.manufacturing_source_api_key_file,
                    setting_name="MANUFACTURING_SOURCE_API_KEY",
                )
            )
        if self.manufacturing_source_mode == "test_http":
            if not self.manufacturing_source_base_url:
                raise ValueError("MANUFACTURING_SOURCE_BASE_URL is required in test_http mode")
            if self.manufacturing_source_api_key is None or not (
                self.manufacturing_source_api_key.get_secret_value().strip()
            ):
                raise ValueError("MANUFACTURING_SOURCE_API_KEY is required in test_http mode")
        return self
