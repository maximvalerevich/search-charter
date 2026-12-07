# charter-parser

Легковесный Python-микросервис для поиска дешёвых авиабилетов и чартеров в Азию, оптимизированный для работы на слабом Ubuntu-сервере (~1 ГБ RAM) рядом с `n8n`.

## Особенности
- **Без headless-браузеров и тяжёлых библиотек**: только `httpx`, `curl_cffi` (`impersonate="chrome"`), `selectolax`, `fastapi`, `uvicorn`, `pydantic-settings`.
- **Минимальное потребление RAM**: 1 воркер (`--workers 1`), последовательный опрос провайдеров без пиковой нагрузки, авторестарт в PM2 при превышении `150M`.
- **Безопасность**: слушает только `127.0.0.1:8000`, поддерживает опциональную авторизацию по заголовку `X-API-Key`.
- **Дедупликация для n8n**: каждый билет получает детерминированный `offer_id` (SHA-256 от маршрута, даты, авиакомпании, номера рейса и цены).

## Развёртывание на Ubuntu

1. Перейдите в директорию проекта и создайте виртуальное окружение:
   ```bash
   sudo apt update && sudo apt install -y python3-venv
   python3 -m venv venv
   source venv/bin/activate
   ```

2. Установите зависимости без кеша (экономия места на диске):
   ```bash
   pip install --no-cache-dir -r requirements.txt
   ```

3. Создайте `.env` из примера и заполните токены:
   ```bash
   cp .env.example .env
   nano .env
   ```

4. Создайте папку для логов и запустите сервис через PM2:
   ```bash
   mkdir -p logs
   pm2 start ecosystem.config.js
   pm2 save
   ```

5. Проверьте статус и память:
   ```bash
   curl -s http://127.0.0.1:8000/health | jq
   ```

## Интеграция с n8n (узел HTTP Request)

- **Method:** `POST`
- **URL:** `http://127.0.0.1:8000/search`
- **Authentication:** None (если `API_KEY` задан в `.env`, добавьте Header `X-API-Key: <ваш_ключ>`)
- **Send Body:** `JSON`
- **JSON Body:**
  ```json
  {
    "origin": "MOW",
    "destination": "HKT",
    "date_from": "2026-12-15",
    "date_to": "2026-12-25",
    "max_price": 45000,
    "currency": "RUB",
    "direct_only": false
  }
  ```

В следующем узле `n8n` (например, `Remove Duplicates` или Postgres/SQLite) используйте поле `offer_id` из массива `offers`, чтобы не отправлять повторные уведомления об уже найденных билетах.
