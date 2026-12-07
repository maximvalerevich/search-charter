from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Конфигурация микросервиса charter-parser из переменных окружения и .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "charter-parser"
    log_level: str = "INFO"

    # Опциональная защита локального API через заголовок X-API-Key
    api_key: str | None = None

    # Настройки Aviasales / Travelpayouts API
    travelpayouts_token: str | None = None
    travelpayouts_marker: str | None = None

    # Сетевые таймауты и задержки (в секундах)
    http_timeout_seconds: float = Field(default=12.0, ge=5.0, le=30.0)
    provider_delay_min: float = Field(default=0.5, ge=0.0, le=10.0)
    provider_delay_max: float = Field(default=1.5, ge=0.0, le=15.0)

    # Настройки шаблона чартерного провайдера
    enable_charter_template: bool = False
    charter_endpoint_url: str | None = None

    # Лимит памяти процесса (для расчёта свободной памяти в /health, согласован с PM2)
    memory_limit_mb: float = Field(default=150.0, gt=0.0)

    @field_validator("api_key", "travelpayouts_token", "travelpayouts_marker", "charter_endpoint_url", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Возвращает кешированный экземпляр настроек приложения."""
    return Settings()
