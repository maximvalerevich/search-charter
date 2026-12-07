import logging
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, status

from config import Settings, get_settings
from providers import BaseProvider, CharterTemplateProvider, TravelpayoutsProvider
from schemas import (
    FlightOffer,
    HealthResponse,
    ProviderStatus,
    SearchRequest,
    SearchResponse,
)

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("charter-parser")


def _get_memory_stats(limit_mb: float) -> tuple[float, float, float | None]:
    """
    Возвращает (process_rss_mb, process_free_mb, system_available_mb)
    без сторонних библиотек вроде psutil.
    """
    rss_mb = 0.0
    sys_avail_mb: float | None = None

    if os.name == "posix":
        try:
            with open("/proc/self/status", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        kb = int(line.split()[1])
                        rss_mb = round(kb / 1024.0, 2)
                        break
        except OSError:
            pass

        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                mem_free_kb: int | None = None
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        sys_avail_mb = round(int(line.split()[1]) / 1024.0, 2)
                        break
                    if line.startswith("MemFree:"):
                        mem_free_kb = int(line.split()[1])
                if sys_avail_mb is None and mem_free_kb is not None:
                    sys_avail_mb = round(mem_free_kb / 1024.0, 2)
        except OSError:
            pass
    elif os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                rss_mb = round(counters.WorkingSetSize / (1024.0 * 1024.0), 2)

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD),
                    ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            mem_status = MEMORYSTATUSEX()
            mem_status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem_status)):
                sys_avail_mb = round(mem_status.ullAvailPhys / (1024.0 * 1024.0), 2)
        except Exception:
            pass

    free_mb = round(max(0.0, limit_mb - rss_mb), 2)
    return rss_mb, free_mb, sys_avail_mb


def _build_providers(cfg: Settings) -> list[BaseProvider]:
    """Формирует список провайдеров для последовательного опроса."""
    return [
        TravelpayoutsProvider(
            token=cfg.travelpayouts_token,
            marker=cfg.travelpayouts_marker,
            timeout=cfg.http_timeout_seconds,
        ),
        CharterTemplateProvider(
            enabled=cfg.enable_charter_template,
            endpoint_url=cfg.charter_endpoint_url,
            timeout=cfg.http_timeout_seconds,
            delay_min=cfg.provider_delay_min,
            delay_max=cfg.provider_delay_max,
        ),
    ]


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.providers = _build_providers(settings)
    if not settings.api_key:
        logger.warning("API_KEY не задан в .env — эндпоинт POST /search открыт без авторизации.")
    logger.info("Сервис %s запущен. Активных провайдеров: %d", settings.app_name, len(application.state.providers))
    yield
    logger.info("Сервис %s остановлен.", settings.app_name)


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url=None,
)


async def verify_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    """Проверяет заголовок X-API-Key, если API_KEY задан в .env."""
    if not settings.api_key:
        return
    if not x_api_key or not secrets.compare_digest(x_api_key, settings.api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key",
        )


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    """Возвращает статус сервиса и текущее потребление памяти."""
    rss_mb, free_mb, sys_avail_mb = _get_memory_stats(settings.memory_limit_mb)
    return HealthResponse(
        status="ok",
        process_rss_mb=rss_mb,
        memory_limit_mb=settings.memory_limit_mb,
        process_free_mb=free_mb,
        system_available_mb=sys_avail_mb,
    )


@app.post(
    "/search",
    response_model=SearchResponse,
    dependencies=[Depends(verify_api_key)],
    tags=["search"],
)
async def search_flights(payload: SearchRequest) -> SearchResponse:
    """
    Последовательно опрашивает провайдеров (без пиковой нагрузки на CPU/RAM),
    фильтрует билеты по max_price, дедуплицирует по offer_id и сортирует по цене.
    """
    providers: list[BaseProvider] = getattr(app.state, "providers", [])
    provider_statuses: list[ProviderStatus] = []
    deduped_offers: dict[str, FlightOffer] = {}

    for provider in providers:
        result = await provider.safe_search(payload)
        filtered = [offer for offer in result.offers if offer.price <= payload.max_price]

        provider_statuses.append(
            ProviderStatus(
                provider=result.provider,
                status=result.status,
                offers_found=len(filtered),
                error=result.error,
            )
        )

        for offer in filtered:
            existing = deduped_offers.get(offer.offer_id)
            if existing is None or offer.price < existing.price:
                deduped_offers[offer.offer_id] = offer

    sorted_offers = sorted(
        deduped_offers.values(),
        key=lambda item: (item.price, item.departure_at),
    )

    return SearchResponse(
        query=payload,
        total=len(sorted_offers),
        offers=sorted_offers,
        providers=provider_statuses,
    )
