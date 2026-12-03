"""API、Worker 和数据库迁移共用的本地配置。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from shared_kernel.secrets import read_secret_file


class Settings(BaseSettings):
    """环境变量可覆盖默认值；项目根目录 .env 供本地开发使用。"""

    app_env: Literal["local", "test", "staging", "production"] = "local"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    database_url: str = "postgresql+asyncpg://forgeagent:forgeagent@127.0.0.1:15432/forgeagent"
    database_url_file: Path | None = Field(default=None, exclude=True)
    redis_url: str = "redis://127.0.0.1:16379/0"
    # Host 检查独立于 CORS；代理转发头只允许由部署时显式信任的入口处理。
    trusted_hosts: str = "127.0.0.1,localhost,test,testserver"
    require_https: bool = False
    login_rate_limit_attempts: int = Field(default=5, ge=2, le=100)
    login_rate_limit_window_seconds: int = Field(default=300, ge=10, le=3600)
    login_rate_limit_lock_seconds: int = Field(default=900, ge=10, le=86400)
    log_level: str = "INFO"
    # 为空时仍生成本地 Trace ID，但不向外部 Collector 发送数据。
    otel_exporter_otlp_traces_endpoint: str | None = None
    otel_trace_sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    # API 只读取非密钥模型可用性；Worker 才读取 DEEPSEEK_API_KEY。
    model_provider: Literal["demo", "deepseek"] = "demo"
    model_name: Literal["deepseek-flash", "deepseek-v4-pro"] = "deepseek-flash"
    # API 与独立知识 Worker 共享受控对象根目录；数据库只保存相对对象键。
    knowledge_storage_root: Path = Path(".forgeagent-data/knowledge")
    # 已签发报告与知识原件分开保存，便于单独备份、保留和访问控制。
    report_storage_root: Path = Path(".forgeagent-data/reports")
    # 企业身份默认关闭；OIDC 连接和租户映射只由部署者配置。
    identity_mode: Literal["local", "hybrid", "oidc"] = "local"
    oidc_discovery_url: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_client_secret_file: Path | None = Field(default=None, exclude=True)
    oidc_redirect_uri: str | None = None
    oidc_tenant_slug: str | None = None
    oidc_groups_claim: str = "groups"
    oidc_admin_group: str | None = None
    oidc_approver_group: str | None = None
    oidc_operator_group: str | None = None
    oidc_session_seconds: int = Field(default=3600, ge=300, le=43200)

    model_config = SettingsConfigDict(
        # 从当前包位置定位仓库根目录，避免受启动命令的工作目录影响。
        env_file=Path(__file__).resolve().parents[3] / ".env",
        extra="ignore",
    )

    @property
    def trusted_host_list(self) -> list[str]:
        """将便于环境变量配置的逗号列表转换为 Starlette 所需格式。"""
        return [item.strip() for item in self.trusted_hosts.split(",") if item.strip()]

    @model_validator(mode="after")
    def load_files_and_validate_deployment(self) -> "Settings":
        """生产/预发布配置在进程监听端口前失败，避免带默认凭据启动。"""
        if self.database_url_file is not None:
            self.database_url = read_secret_file(
                self.database_url_file, setting_name="DATABASE_URL"
            )
        if self.oidc_client_secret_file is not None:
            self.oidc_client_secret = read_secret_file(
                self.oidc_client_secret_file, setting_name="OIDC_CLIENT_SECRET"
            )

        if not self.trusted_host_list or "*" in self.trusted_host_list:
            raise ValueError("TRUSTED_HOSTS must contain explicit host names")

        if self.app_env in {"staging", "production"}:
            lowered_database = self.database_url.lower()
            if "forgeagent:forgeagent@" in lowered_database or any(
                marker in lowered_database for marker in ("@127.0.0.1", "@localhost")
            ):
                raise ValueError("Deployment DATABASE_URL must not use local defaults")
            if not self.require_https:
                raise ValueError("REQUIRE_HTTPS must be enabled outside local/test")
            if self.identity_mode in {"hybrid", "oidc"} and (
                self.oidc_redirect_uri is None
                or not self.oidc_redirect_uri.lower().startswith("https://")
            ):
                raise ValueError("OIDC_REDIRECT_URI must use HTTPS outside local/test")
        return self


@lru_cache
def get_settings() -> Settings:
    """单个进程内复用已解析的配置。"""
    return Settings()
