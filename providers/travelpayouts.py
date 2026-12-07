import logging
from datetime import date
from typing import Any

import httpx

from providers.base import BaseProvider
from schemas import FlightOffer, SearchRequest

logger = logging.getLogger(__name__)


class TravelpayoutsProvider(BaseProvider):
    """Провайдер поиска билетов через Aviasales / Travelpayouts Data API v3."""

    name = "travelpayouts"
    API_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"

    def __init__(
        self,
        token: str | None,
        marker: str | None = None,
        timeout: float = 12.0,
    ) -> None:
        super().__init__(timeout=timeout)
        self.token = token.strip() if token else None
        self.marker = marker.strip() if marker else None

    def is_configured(self) -> bool:
        return bool(self.token)

    @staticmethod
    def _build_departure_periods(date_from: date, date_to: date) -> list[str]:
        """
        Если указана конкретная дата — запрашиваем YYYY-MM-DD.
        Если диапазон — формируем уникальные месяцы YYYY-MM (не более 12),
        чтобы не делать лишних HTTP-запросов.
        """
        if date_from == date_to:
            return [date_from.isoformat()]

        periods: list[str] = []
        year, month = date_from.year, date_from.month
        end_ym = (date_to.year, date_to.month)

        while (year, month) <= end_ym and len(periods) < 12:
            periods.append(f"{year:04d}-{month:02d}")
            month += 1
            if month > 12:
                month = 1
                year += 1

        return periods

    def _build_booking_url(self, raw_link: str | None) -> str:
        if not raw_link:
            return "https://www.aviasales.ru/"
        base = raw_link if raw_link.startswith("http") else f"https://www.aviasales.ru{raw_link}"
        if self.marker and "marker=" not in base:
            sep = "&" if "?" in base else "?"
            return f"{base}{sep}marker={self.marker}"
        return base

    async def search(self, params: SearchRequest) -> list[FlightOffer]:
        if not self.token:
            return []

        periods = self._build_departure_periods(params.date_from, params.date_to)
        headers = {
            "X-Access-Token": self.token,
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
        }

        offers: list[FlightOffer] = []
        timeout_cfg = httpx.Timeout(self.timeout, connect=min(5.0, self.timeout))
        limits_cfg = httpx.Limits(max_connections=4, max_keepalive_connections=2)

        async with httpx.AsyncClient(
            timeout=timeout_cfg,
            limits=limits_cfg,
            follow_redirects=True,
        ) as client:
            for period in periods:
                query_params: dict[str, Any] = {
                    "origin": params.origin,
                    "destination": params.destination,
                    "departure_at": period,
                    "currency": params.currency.lower(),
                    "direct": "true" if params.direct_only else "false",
                    "one_way": "true",
                    "sorting": "price",
                    "limit": 100,
                    "unique": "false",
                }

                response = await client.get(self.API_URL, params=query_params, headers=headers)
                response.raise_for_status()
                payload = response.json()

                if not payload.get("success", True):
                    logger.warning("Travelpayouts вернул success=false: %s", payload.get("error"))
                    continue

                for item in payload.get("data", []):
                    offer = self._parse_item(item, params)
                    if offer is not None:
                        offers.append(offer)

        return offers

    def _parse_item(self, item: dict[str, Any], params: SearchRequest) -> FlightOffer | None:
        departure_at = str(item.get("departure_at") or "").strip()
        if len(departure_at) < 10:
            return None

        try:
            dep_date = date.fromisoformat(departure_at[:10])
        except ValueError:
            return None

        if dep_date < params.date_from or dep_date > params.date_to:
            return None

        raw_price = item.get("price")
        if raw_price is None:
            return None
        price = int(raw_price)
        if price <= 0 or price > params.max_price:
            return None

        transfers = item.get("transfers")
        if params.direct_only and transfers not in (0, None):
            return None

        origin = str(item.get("origin") or params.origin).upper()
        destination = str(item.get("destination") or params.destination).upper()
        airline = str(item.get("airline") or "UNKNOWN").upper()
        flight_number = str(item.get("flight_number") or "N/A").upper()
        return_at = item.get("return_at")

        offer_id = FlightOffer.build_offer_id(
            origin=origin,
            destination=destination,
            departure_at=departure_at,
            airline=airline,
            flight_number=flight_number,
            price=price,
        )

        return FlightOffer(
            offer_id=offer_id,
            origin=origin,
            destination=destination,
            departure_at=departure_at,
            return_at=str(return_at) if return_at else None,
            airline=airline,
            flight_number=flight_number,
            price=price,
            currency=params.currency,
            baggage=None,
            is_charter=False,
            source=self.name,
            booking_url=self._build_booking_url(item.get("link")),
        )
