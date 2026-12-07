import asyncio
import logging
import random
from typing import Any

from curl_cffi.requests import AsyncSession
from selectolax.parser import HTMLParser

from providers.base import BaseProvider
from schemas import FlightOffer, SearchRequest

logger = logging.getLogger(__name__)

# Пул актуальных User-Agent для ротации при обращении к чартерным витринам
USER_AGENTS: tuple[str, ...] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
)


class CharterTemplateProvider(BaseProvider):
    """
    Шаблон провайдера чартерных рейсов (Библио-Глобус, Anex, чартерные витрины)
    на базе curl_cffi (TLS impersonate="chrome") и selectolax.
    """

    name = "charter_template"

    def __init__(
        self,
        enabled: bool = False,
        endpoint_url: str | None = None,
        timeout: float = 12.0,
        delay_min: float = 0.5,
        delay_max: float = 1.5,
    ) -> None:
        super().__init__(timeout=timeout)
        self.enabled = enabled
        self.endpoint_url = endpoint_url.strip() if endpoint_url else None
        self.delay_min = delay_min
        self.delay_max = max(delay_min, delay_max)

    def is_configured(self) -> bool:
        return self.enabled and bool(self.endpoint_url)

    async def _human_delay(self) -> None:
        """Случайная пауза перед запросом для снижения риска WAF-блокировки."""
        if self.delay_max > 0:
            await asyncio.sleep(random.uniform(self.delay_min, self.delay_max))

    @staticmethod
    def _build_headers(referer: str | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": random.choice(USER_AGENTS),
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        if referer:
            headers["Referer"] = referer
        return headers

    async def search(self, params: SearchRequest) -> list[FlightOffer]:
        if not self.endpoint_url:
            return []

        await self._human_delay()

        # ВАЖНО: при impersonate="chrome" curl_cffi сам формирует TLS/HTTP2-отпечаток Chrome.
        # Сюда подставляются параметры конкретного туроператора из DevTools (Network -> XHR):
        # - Библио-Глобус: GET/POST XHR-эндпоинт поиска авиабилетов (обычно JSON)
        # - Anex Tour / Coral / Pegas: JSON API витрины чартеров
        # - Чартерные агрегаторы (clickavia / charterbilet): HTML-витрина или JSON
        request_params = {
            "origin": params.origin,
            "destination": params.destination,
            "date_from": params.date_from.isoformat(),
            "date_to": params.date_to.isoformat(),
            "currency": params.currency,
            "direct": "1" if params.direct_only else "0",
        }

        async with AsyncSession(impersonate="chrome", timeout=self.timeout) as session:
            response = await session.get(
                self.endpoint_url,
                params=request_params,
                headers=self._build_headers(referer=self.endpoint_url),
            )
            response.raise_for_status()

            content_type = response.headers.get("content-type", "").lower()
            if "application/json" in content_type:
                return self._parse_json_response(response.json(), params)
            return self._parse_html_response(response.text, params)

    def _parse_json_response(self, data: Any, params: SearchRequest) -> list[FlightOffer]:
        """
        Разбор JSON-ответа от XHR-эндпоинта туроператора.
        Адаптируйте ключи словаря под реальную структуру конкретного API.
        """
        items = data.get("offers", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            return []

        offers: list[FlightOffer] = []
        for item in items:
            if not isinstance(item, dict):
                continue

            raw_price = item.get("price")
            if raw_price is None:
                continue
            price = int(raw_price)
            if price <= 0 or price > params.max_price:
                continue

            departure_at = str(item.get("departure_at") or params.date_from.isoformat())
            airline = str(item.get("airline") or "CHARTER").upper()
            flight_number = str(item.get("flight_number") or "N/A").upper()

            offer_id = FlightOffer.build_offer_id(
                origin=params.origin,
                destination=params.destination,
                departure_at=departure_at,
                airline=airline,
                flight_number=flight_number,
                price=price,
            )

            offers.append(
                FlightOffer(
                    offer_id=offer_id,
                    origin=params.origin,
                    destination=params.destination,
                    departure_at=departure_at,
                    return_at=item.get("return_at"),
                    airline=airline,
                    flight_number=flight_number,
                    price=price,
                    currency=params.currency,
                    baggage=item.get("baggage"),
                    is_charter=True,
                    source=self.name,
                    booking_url=str(item.get("booking_url") or self.endpoint_url),
                )
            )
        return offers

    def _parse_html_response(self, html: str, params: SearchRequest) -> list[FlightOffer]:
        """
        Разбор HTML-витрины чартеров с помощью лёгкого C-парсера selectolax.
        Замените CSS-селекторы на реальные классы карточек перелёта.
        """
        tree = HTMLParser(html)
        offers: list[FlightOffer] = []

        for card in tree.css(".flight-card"):
            price_node = card.css_first(".flight-price")
            if price_node is None:
                continue

            digits = "".join(ch for ch in price_node.text(strip=True) if ch.isdigit())
            if not digits:
                continue

            price = int(digits)
            if price <= 0 or price > params.max_price:
                continue

            dep_node = card.css_first(".flight-departure")
            airline_node = card.css_first(".flight-airline")
            number_node = card.css_first(".flight-number")
            link_node = card.css_first("a[href]")

            departure_at = dep_node.text(strip=True) if dep_node else params.date_from.isoformat()
            airline = (airline_node.text(strip=True) if airline_node else "CHARTER").upper()
            flight_number = (number_node.text(strip=True) if number_node else "N/A").upper()
            booking_url = link_node.attributes.get("href", self.endpoint_url) if link_node else str(self.endpoint_url)

            offer_id = FlightOffer.build_offer_id(
                origin=params.origin,
                destination=params.destination,
                departure_at=departure_at,
                airline=airline,
                flight_number=flight_number,
                price=price,
            )

            offers.append(
                FlightOffer(
                    offer_id=offer_id,
                    origin=params.origin,
                    destination=params.destination,
                    departure_at=departure_at,
                    return_at=None,
                    airline=airline,
                    flight_number=flight_number,
                    price=price,
                    currency=params.currency,
                    baggage=None,
                    is_charter=True,
                    source=self.name,
                    booking_url=booking_url or str(self.endpoint_url),
                )
            )

        return offers
