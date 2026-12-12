# GPT Studio (CraftTokenBot) — Технический аудит

## 1. Архитектурная карта

**Стек и среда:**
- Python 3.12, aiogram 3.x, aiohttp 3.14.5
- SQLAlchemy Async + asyncpg, PostgreSQL 16
- Alembic миграции (один шаг 0001_postgresql)
- Redis (используется на уровне deployment script, код не использует асинхронный Redis)
- Xray VLESS Reality (сеть, репозиторий не содержит конфигураций)
- Docker Compose (файл в /opt/gptstudio на серверах, локально отсутствует в репо)
- GitHub Actions CI/CD (workflow ci-deploy.yml)
- Два физических сервера: RU (приложение + БД) и EU (выход к внешним AI API)
- OpenRouter как провайдер текстовых нейросетей
- Telegram Mini App (index.html + JavaScript frontend)
- Внутренняя валюта CT (тестовые, без реальных платежей)

**Основные файлы (полный список получен):**
- main.py — обработчики Telegram-ботов (через aiogram Router/Dispatcher)
- database.py — async SQLAlchemy Core интерфейс (ensure_user, change_balance, ledger, ai_attempts, image_trial)
- ai_provider.py — OpenRouter интеграция (регистрация запросов, request_body, generate)
- image_provider.py — GetAPI FLUX изображение генерация (один trial + retry)
- mini_app.py — валидация payload от Mini App, safe_webapp_url
- deploy_db.py — префлит и Alembic run для production
- migrations/versions/0001_postgresql.py — схема БД
- tests/ — unittest-ы
- Dockerfile, .dockerignore
- deploy/*.sh и README
- .github/workflows/ci-deploy.yml
- .env.example
- index.html — Mini App интерфейс
- deploy/postgresql-cutover.md (вырезка SQLite→PostgreSQL)

**Сетевая конфигурация (зафиксирована из текстов):**
- DATABASE_URL используется postgresql+asyncpg://gptstudio_app:REPLACE_ME@db:5432/gptstudio
- Redis и Xray присутствуют на серверах, но в репозитории нет docker-compose.yml, переменных прокси и сетевых настроек для OpenRouter в коде.
- Приложение и БД — российский сервер (AEZA). Европейский сервер — для выхода к внешним AI API (хотя в коде нет явной маршрутизации по гео, решение через env OPENROUTER_API_KEY/GETAPI_API_KEY).
- BOT_TOKEN, OPENROUTER_API_KEY, GETAPI_API_KEY, ADMIN_IDS, MINI_APP_URL вычитываются через os.getenv из окружения (никогда не закомичены, .env исключен из git через .gitignore).

**Маршрутизация данных и асинхронность:**
- Dispatcher простой (SimpleEventIsolation) — one in-process handler per user/chat.
- База данных asyncpg pool (pool_size=5, max_overflow=5, timeout=10s).
- aiohttp ClientSession создается per-request в generate() и generate_image() — эффектное, но не блокирующее.
- all DB операции wrapping in `async with engine.begin() as conn:` (transactional). ledger/balance атомарны.
- advisory lock AI_QUOTA_LOCK=817263041 глобально для всех пользователей при проверке лимитов.

**Ключевые зависимости окружения (.env.example):**
- OPENROUTER_API_KEY — основной ключ
- OPENROUTER_MODEL — модель OpenRouter
- OPENROUTER_PROVIDERS — провайдеры
- OPENROUTER_TRIAL_ONLY — 0/1
- OPENROUTER_CLAUDE_TEST — 0/1
- TEST_USER_IDS — 1–4 Telegram ID участников теста
- OPENROUTER_GPT_OSS_PROVIDER
- GETAPI_IMAGE_API_KEY — ключ GetAPI
- GETAPI_IMAGE_LIVE_ENABLED — переключатель live генерации (0/1)
- GETAPI_IMAGE_RETRY_ONCE — 0/1
- DATABASE_URL
- BOT_TOKEN
- ADMIN_IDS
- ADMIN_ID (запасной вариант)
- MINI_APP_URL (для открытия Mini App внутри Telegram)
- OPENROUTER_GPT_OSS_PROVIDER
- GETAPI_PROVIDERS, GETAPI_MODEL, GETAPI_TRIAL_ONLY, GETAPI_API_KEY