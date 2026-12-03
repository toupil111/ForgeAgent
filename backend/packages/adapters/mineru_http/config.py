"""Worker-only MinerU connection settings."""

from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from shared_kernel.secrets import read_secret_file


class MinerUSettings(BaseSettings):
    mineru_mode: Literal["disabled", "http"] = "disabled"
    mineru_base_url: HttpUrl | None = None
    mineru_api_key: SecretStr | None = None
    mineru_api_key_file: Path | None = Field(default=None, exclude=True)
    mineru_timeout_seconds: float = Field(default=30.0, ge=1.0, le=600.0)
    mineru_poll_interval_seconds: float = Field(default=1.0, ge=0.05, le=30.0)
    mineru_max_polls: int = Field(default=300, ge=1, le=3600)
    mineru_max_result_bytes: int = Field(default=20 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[4] / ".env",
        extra="ignore",
    )

    @field_validator("mineru_base_url", "mineru_api_key", mode="before")
    @classmethod
    def empty_optional_values_are_unset(cls, value: object) -> object:
        # Compose expands optional variables to empty strings in disabled mode.
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_http(self) -> "MinerUSettings":
        if self.mineru_api_key_file is not None:
            self.mineru_api_key = SecretStr(
                read_secret_file(self.mineru_api_key_file, setting_name="MINERU_API_KEY")
            )
        if self.mineru_mode == "http" and (
            self.mineru_base_url is None or self.mineru_api_key is None
        ):
            raise ValueError("MinerU HTTP mode requires base URL and API key")
        return self
