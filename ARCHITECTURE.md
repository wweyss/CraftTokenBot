# ARCHITECTURE.md — GPT Studio

Кратко о том, как устроен код. Цены и политика — в docs/, здесь не дублируются.

## 1. Репозиторий и синхронизация
- **Процесс**: `main.py` (aiogram-бот + провайдерный backend) поднимает aiohttp-сервер `mini_app.py` (:8080 за Nginx), который отдаёт страницы и подключает веб-API.
- **Веб-API**: `web_platform.py` (публичное API сайта, каталог, чат), `web_auth.py` (сессии, identities), `web_jobs.py` (генерации), `web_admin.py` (`/api/admin/*`, права по `ADMIN_IDS` на сервере), `web_storage.py` (приватные файлы).
- **Каталог и цены**: `models_catalog.py` (ключ → spec, `fallback_usd`), `pricing.py` (формулы), `provider_prices.py` (живые тарифы + DB-настройки), `provider_routing.py` (порядок и fallback).
- **Провайдеры**: `ai_provider.py` (OpenRouter, общий proxy Xray, `AIError/TransientError/UnknownOutcome`), `fal_client.py`, `kie_client.py`, `music_provider.py` (Suno/голос).
- **Деньги/БД**: `database.py` (класс `Database`), `payments.py`, `payment_gateways.py`, `anti_abuse.py`, `moderation.py`. Миграции — `migrations/` (Alembic).
- **Страницы** (`mini_app.py`): `landing.html` — публичная; `app.html` — веб-студия (SPA, `admin_panel.js` — админка внутри неё); `index.html` — Telegram Mini App.
- **Зеркало**: `index.html` ≡ `docs/index.html` (GitHub Pages, запасной вариант через `sendData`) — проверять `cmp`. `app.html` и `landing.html` не зеркалятся. Статика: `themes.css`, `docs/gs-*.js`, `static/`, `assets/`.

## 2. БД и биллинг
БД — **PostgreSQL** (`postgresql+asyncpg://`), не SQLite. Основные таблицы:
- `users`, `auth_identities`, `auth_challenges`, `web_sessions` — аккаунты и вход;
- `wallets` — `paid_credits` + `bonus_credits` (+ истекающие бонусы), `ledger` — журнал операций;
- `generation_jobs` (+ `generation_subjobs`) — устойчивые задачи; `payment_intents` — оплаты, Stars;
- `dialogs`, `messages`, `preferences` — чат; `ai_attempts`, `image_trial`, `web_trials` — лимиты и триалы;
- `app_settings` — JSON-настройки без рестарта; `model_price_state`, `openrouter_price_cache` — состояние цен;
- `support_requests`, `support_messages`, `support_group_cards`, `support_group_replies`, `admin_audit_log`, `site_trends*`, `user_themes` — поддержка, аудит, контент.

Жизненный цикл (`Database.reserve_credits` / `capture_credits` / `refund_credits`, оркестрация в `WebJobs`):
1. Сервер считает цену и **резервирует** монеты (`paid_only` для платных категорий); клиентской цене не доверяем.
2. Job `queued → running`, один вызов backend → провайдер (fallback внутри него, повторного списания нет).
3. Результат сохраняется приватно → **capture** итоговой суммы (идемпотентно; при сбое capture повторяется без нового запроса провайдеру).
4. Ошибка → `failed` + **refund**. `UnknownOutcome` (платная задача могла идти) — только reconciliation, без слепого refund и повторной отправки.

## 3. Роутинг провайдеров и цены
- Для каждого ключа каталога `provider_routing.order()` сортирует доступные провайдеры (есть ключ и реальный маршрут): pinned админом → дешевле по `PROVIDER_COSTS_JSON` → провайдер по умолчанию; «упавшие» (429/5xx) уходят в конец на `COOLDOWN` 120 с. `run_chain` перебирает их при `TransientError/AIError`.
- **Fal.ai** — `fal_client.py` (endpoint-ы из каталога). **Kie.ai** — `kie_client.py`: model id берётся из env `KIE_MEDIA_MODELS`, поверх него — DB-маршруты. **OpenRouter** — текст, чат, часть изображений/видео.
- Переопределения в `app_settings` (меняются из админки, `web_admin.py`): `provider_overrides` {ключ: провайдер}, `kie_media_models` {ключ: Kie id}, `price_pins` {ключ: монеты — цена остаётся после смены провайдера}.
- `provider_prices.py` раз в 6 ч (Redis, last-good без TTL) снимает тарифы OpenRouter/fal/Kie и курс ЦБ; расхождение с каталогом = «дрейф» в админке. Непроверенные цены не используются для выбора.
- **Котировка**: `pricing.calc_credits(api_usd, cbr_usd, margin)` = `ceil(USD × курс ЦБ × 1.035 × 1.055 × 1.15 / ((1 − маржа) × 0.10))`; маржа по категории в `pricing.MARGINS`, минимумы — `CATEGORY_MIN`/`MIN_CHARGE`; 10 монет = 1 ₽. Цена = max(минимум, формула); для фото-референсов, голоса и длины есть отдельные хелперы.

## 4. Поддержка
- Бот: `main.py` — `/support`, `/paysupport`, `/cancel`, сохранение текста и скриншотов в существующей CRM. `bot_support.py` — состояние диалога (15 минут, после перезапуска раздел help не запускает платную генерацию), маршрутизация и отдельный Router для группы.
- Сайт / Mini App и Telegram используют `AdminMixin.triage_ticket` / `web_triage` и `deliver_support_reply`. Автоответы только с включённым переключателем `support_auto_reply` (в админке). Деньги, возвраты, ошибки, вложения, запрос оператора и неопределённые ответы — человек. Ограничения на новые заявки/дополнения сохраняются; бесплатный ИИ имеет отдельный лимит и таймаут.
- `SUPPORT_GROUP_ID` — ID закрытой Telegram-группы, `SUPPORT_GROUP_THREAD_ID` — необязательная тема. Бот должен быть в группе и иметь право отправлять сообщения. Ответить / закрыть может только неанонимный участник из `ADMIN_IDS` в заданной группе/теме. Карточка привязана к обращению через PostgreSQL, повторная обработка Telegram-ответа идемпотентна. Статус после ответа «Отвечено», явная кнопка «Решено» закрывает обращение.
- В группе минимальный контекст из БД (баланс, статус последнего платежа/задачи по теме), текст с маскированием очевидных секретов. Скриншоты хранятся приватно и открываются через CRM. Если группа не задана или доставка не удалась — уведомление администраторам лично; заявка остаётся в CRM. Доставка Telegram best-effort, при неоднозначном сетевом сбое повторная попытка может создать дубликат карточки; запись обращения и повторная обработка ответа защищены в БД.

## 5. Справочник
- @DESIGN.md — токены, компоненты, адаптив (читать перед любым UI).
- `docs/TOKENOMICS_V2.md` — базовая финансовая политика и маржи.
- `docs/PROVIDER_COSTS.md` — сверка себестоимости Kie / OpenRouter / fal.
- `docs/MODEL_STACK_2026-12.md` — актуальные модели, ID API и цены.
- `docs/tasks/` — ТЗ; читать только нужное. Правила процесса — `AGENTS.md`.
