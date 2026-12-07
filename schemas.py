import hashlib
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class SearchRequest(BaseModel):
    """Параметры поиска авиабилетов и чартеров."""

    origin: str = Field(..., min_length=3, max_length=3, description="IATA-код города/аэропорта вылета")
    destination: str = Field(..., min_length=3, max_length=3, description="IATA-код города/аэропорта прилёта")
    date_from: date = Field(..., description="Начальная дата вылета (YYYY-MM-DD)")
    date_to: date = Field(..., description="Конечная дата вылета (YYYY-MM-DD)")
    max_price: int = Field(..., gt=0, description="Максимальная цена билета")
    currency: str = Field(default="RUB", min_length=3, max_length=3, description="Валюта цены (ISO 4217)")
    direct_only: bool = Field(default=False, description="Только прямые рейсы")

    @field_validator("origin", "destination", "currency", mode="before")
    @classmethod
    def _normalize_iata_or_currency(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Значение должно быть строкой")
        cleaned = value.strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha() or not cleaned.isascii():
            raise ValueError("Код должен состоять ровно из 3 латинских букв")
        return cleaned

    @model_validator(mode="after")
    def _validate_date_range(self) -> "SearchRequest":
        if self.date_to < self.date_from:
            raise ValueError("date_to не может быть меньше date_from")
        return self


class FlightOffer(BaseModel):
    """Нормализованное предложение перелёта."""

    offer_id: str = Field(..., description="Детерминированный SHA-256 хэш для дедупликации")
    origin: str
    destination: str
    departure_at: str
    return_at: str | None = None
    airline: str
    flight_number: str
    price: int
    currency: str
    baggage: str | None = None
    is_charter: bool = False
    source: str
    booking_url: str

    @staticmethod
    def build_offer_id(
        origin: str,
        destination: str,
        departure_at: str,
        airline: str,
        flight_number: str,
        price: int,
    ) -> str:
        """Вычисляет детерминированный SHA-256 идентификатор предложения."""
        raw = (
            f"{origin.strip().upper()}|"
            f"{destination.strip().upper()}|"
            f"{departure_at.strip()}|"
            f"{airline.strip().upper()}|"
            f"{flight_number.strip().upper()}|"
            f"{price}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ProviderStatus(BaseModel):
    """Статус опроса отдельного провайдера."""

    provider: str
    status: Literal["ok", "skipped", "error"]
    offers_found: int = 0
    error: str | None = None


class SearchResponse(BaseModel):
    """Ответ эндпоинта POST /search."""

    query: SearchRequest
    total: int
    offers: list[FlightOffer]
    providers: list[ProviderStatus]


class HealthResponse(BaseModel):
    """Ответ эндпоинта GET /health."""

    status: Literal["ok"] = "ok"
    process_rss_mb: float
    memory_limit_mb: float
    process_free_mb: float
    system_available_mb: float | None = None
