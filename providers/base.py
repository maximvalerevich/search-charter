import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

from schemas import FlightOffer, SearchRequest

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ProviderResult:
    """Результат работы одного провайдера с безопасной обработкой ошибок."""

    provider: str
    status: Literal["ok", "skipped", "error"]
    offers: list[FlightOffer] = field(default_factory=list)
    error: str | None = None


class BaseProvider(ABC):
    """Абстрактный базовый класс для всех провайдеров поиска билетов."""

    name: str = "base"

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout

    def is_configured(self) -> bool:
        """Проверяет, готов ли провайдер к выполнению запросов."""
        return True

    @abstractmethod
    async def search(self, params: SearchRequest) -> list[FlightOffer]:
        """Выполняет поиск предложений по заданным параметрам."""
        raise NotImplementedError

    async def safe_search(self, params: SearchRequest) -> ProviderResult:
        """
        Безопасная обёртка над search() с проверкой конфигурации,
        жёстким таймаутом и перехватом ошибок, чтобы сбой одного источника
        не ронял весь запрос /search.
        """
        if not self.is_configured():
            logger.warning("Провайдер '%s' пропущен: не настроен.", self.name)
            return ProviderResult(
                provider=self.name,
                status="skipped",
                offers=[],
                error="Провайдер не настроен",
            )

        try:
            offers = await asyncio.wait_for(self.search(params), timeout=self.timeout)
            logger.info("Провайдер '%s' вернул %d предложений.", self.name, len(offers))
            return ProviderResult(provider=self.name, status="ok", offers=offers)
        except asyncio.TimeoutError:
            msg = f"Таймаут запроса ({self.timeout:.1f}s)"
            logger.warning("Провайдер '%s': %s", self.name, msg)
            return ProviderResult(provider=self.name, status="error", offers=[], error=msg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            logger.exception("Ошибка провайдера '%s': %s", self.name, msg)
            return ProviderResult(provider=self.name, status="error", offers=[], error=msg)
