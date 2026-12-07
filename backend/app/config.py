from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    environment: str = "local"
    database_url: str = "postgresql+psycopg://cm:cm@localhost:55432/channel_manager"
    encryption_key: str = Field(min_length=32)

    session_ttl_hours: int = 12
    cookie_secure: bool = False

    # Connectors refuse to call any host not listed here, so a lower environment
    # can never push to a real OTA by accident.
    allowed_ota_hosts: list[str] = Field(default_factory=list)

    sync_horizon_days: int = 365
    dispatcher_interval_seconds: float = 1.0

    seed_admin_email: str = "admin@example.com"
    seed_admin_password: str = "ChangeMe123!"

    @property
    def procrastinate_conninfo(self) -> str:
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
