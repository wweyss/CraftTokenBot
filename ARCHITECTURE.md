# ARCHITECTURE.md — GPT Studio

Кратко о том, как устроен код. Цены и политика — в docs/, здесь не дублируются.

## 1. Репозиторий и синхронизация
- **Процесс**: `main.py` (aiogram-бот + провайдерный backend) поднимает aiohttp-сервер `mini_app.py` (:8080 за Nginx), который отдаёт страницы и подключает веб-API.
- **Веб-API**: `web_platform.py` (публичное API сайта, каталог, чат), `web_auth.py` (сессии, identities), `web_jobs.py` (генерации), `web_admin.py` (`/api/admin/*`, права по `ADMIN_IDS` на сервере), `web_storage.py` (приватные файлы).
- **Каталог и цены**: `models_catalog.py` (ключ → spec, `fallback_usd`), `pricing.py` (формулы), `provider_prices.py` (живые тарифы + DB-настройки), `provider_routing.py` (порядок и fallback).
- **Провайдеры**: `ai_provider.py` (OpenRouter, общий proxy Xray, `AIError/TransientError/UnknownOutcome`), `fal_client.py`, `kie_client.py`, `music_provider.py` (Suno/голос).
- **Деньги/БД**: `database.py` (класс `Database`), `payments.py`, `payment_gateways.py`, `anti_abuse.py`, `moderation.py`. Миграции — `migrations/` (Alembic).
- **Страницы** (`mini_app.py`): `landing.html` — публичная; `app.html` — веб-студия (SPA, `admin_panel.js` — админка внутри неё); `index.html` — Telegram Mini App.
- **Зеркало**: `index.html` ≡ `docs/index.html` (GitHub Pages, запасной вариант через `sendData`) — проверять `cmp`. `app.html` и `landing.html` не зеркалятся. Статика: `themes.css`, `docs/gs-*.js`, `docs/gs-music.css`, `static/`, `assets/` (явный allowlist `STATIC_FILES` в `mini_app.py`).

## 2. БД и биллинг
БД — **PostgreSQL** (`postgresql+asyncpg://`), не SQLite. Основные таблицы:
- `users`, `auth_identities`, `auth_challenges`, `web_sessions` — аккаунты и вход;
- `wallets` — `paid_credits` + `bonus_credits` (+ истекающие бонусы), `ledger` — журнал операций;
- `generation_jobs` (+ `generation_subjobs`) — устойчивые задачи; `payment_intents` — оплаты, Stars;
- `dialogs`, `messages`, `preferences` — чат (`messages.job_id` связывает вопрос и ответ с заданием); `ai_attempts`, `image_trial`, `web_trials` — лимиты и триалы; `price_exposures` — «увидел цену» ценового теста;
- `app_settings` — JSON-настройки без рестарта; `model_price_state`, `openrouter_price_cache` — состояние цен;
- `support_requests`, `support_messages`, `support_group_cards`, `support_group_replies`, `admin_audit_log`, `site_trends*`, `user_themes` — поддержка, аудит, контент.

Жизненный цикл (`Database.reserve_credits` / `capture_credits` / `refund_credits`, оркестрация в `WebJobs`):
1. Сервер считает цену и **резервирует** монеты (`paid_only` для платных категорий); клиентской цене не доверяем. Для текста резервируется **весь потолок** выбранной длины (`WebJobs._text_budget`: реальная системная инструкция + история диалога + запрос + макс. ответ; мышление — только если включено), не выше баланса; он же — жёсткий `max_tokens` (`completion_token_cap`).
2. Job `queued → running`, один вызов backend → провайдер (fallback внутри него, повторного списания нет).
3. Результат сохраняется приватно → **capture** итоговой суммы (идемпотентно; при сбое capture повторяется без нового запроса провайдеру); неиспользованный остаток резерва возвращается. Текстовый ответ коммитится в чат (`Database.save_assistant_message`, идемпотентно по заданию, 3 попытки) **до** capture: при сбое задание уходит в reconciliation и сохраняется заново. Вопрос коммитится сразу при приёме (`save_user_message`) — обновление страницы или таймаут его не теряют; незавершённые вопросы в контекст не попадают (`Backend.text` отбрасывает хвостовые `user`).
4. Ошибка → `failed` + **refund**; пустой видимый ответ (в т.ч. только рассуждения) — тоже ошибка. `UnknownOutcome` (платная задача могла идти) — только reconciliation, без слепого refund и повторной отправки.

## 3. Роутинг провайдеров и цены
- Для каждого ключа каталога `provider_routing.order()` сортирует доступные провайдеры (есть ключ и реальный маршрут): pinned админом → дешевле по `PROVIDER_COSTS_JSON` → провайдер по умолчанию; «упавшие» (429/5xx) уходят в конец на `COOLDOWN` 120 с. `run_chain` перебирает их при `TransientError/AIError`.
- **Fal.ai** — `fal_client.py` (endpoint-ы из каталога). **Kie.ai** — `kie_client.py`: model id берётся из env `KIE_MEDIA_MODELS`, поверх него — DB-маршруты. **OpenRouter** — текст, чат, часть изображений/видео.
- Переопределения в `app_settings` (меняются из админки, `web_admin.py`): `provider_overrides` {ключ: провайдер}, `kie_media_models` {ключ: Kie id}, `price_pins` {ключ: монеты — цена остаётся после смены провайдера}, `price_experiments` {A/B-тест цен}.
- Слои Kie-маршрутов (`kie_client.media_routes`): подтверждённые id по умолчанию (`KNOWN_IMAGE_ROUTES`: `gemini_image` → `nano-banana-2`, `gpt_image` → `gpt-image-2-text-to-image`, `grok_image` → `grok-imagine-image-2-0/text-to-image`; нужен `KIE_API_KEY`) < `KIE_MEDIA_MODELS` < БД. Это резервный «близнец» и вариант в списке провайдеров; провайдер по умолчанию остаётся OpenRouter, цена следует за живым тарифом Kie после переключения в админке. Payload картинки — по схеме модели (`kie_client.image_payload`). Остальные id (например `banana3`) задаёт только оператор.
- **Ценовой A/B-тест** (`price_experiments.py`): когорта A/B/C = хэш(id теста, user_id); меняется только маржа (`pricing.price_at_margin`) для моделей списка, идущих через Kie. Арм замораживается в `generation_jobs.params.quote.{exp,arm}`; цены когорты отдаёт `GET /api/web/price-test` (общий публичный каталог не меняется) и это же считается «увидел цену» (`price_exposures`); статистика — `GET/POST /api/admin/price-experiment`.
- `provider_prices.py` раз в 6 ч (Redis, last-good без TTL) снимает тарифы OpenRouter/fal/Kie и курс ЦБ; расхождение с каталогом = «дрейф» в админке. Непроверенные цены не используются для выбора.
- **Котировка**: `pricing.calc_credits(api_usd, cbr_usd, margin)` = `ceil(USD × курс ЦБ × 1.035 × 1.055 × 1.15 / ((1 − маржа) × 0.10))`; маржа по категории в `pricing.MARGINS` (флагманский текст 0.75), минимумы — `CATEGORY_MIN`/`MIN_CHARGE`, пол ответа флагмана по длине — `LENGTH_MIN` (20/30/40); 10 монет = 1 ₽. Цена = max(минимум, формула); для фото-референсов, голоса и длины есть отдельные хелперы.

## 3a. Музыка: Suno Upload & Cover («Свой вокал»)
- Suno идёт через Kie.ai (`music_provider._generate_suno`): `POST /api/v1/generate`, опрос `/api/v1/generate/record-info`. С записью пользователя (`sample`, только Suno, только браузер) — `POST /api/v1/generate/upload-cover` с `uploadUrl`; дальше тот же опрос и скачивание.
- Запись: MP3/WAV до 20 МБ, 3 с – 2 мин (`mini_app.check_cover_sample`; WAV — по заголовку, MP3 — по битрейту первого кадра). Клонирование голоса остаётся ≤ 5 МБ.
- Файл лежит в приватном хранилище задания; Kie получает **подписанную ссылку на 15 минут** (`signed_input`, HMAC от `WEB_SESSION_SECRET`, `GET /api/public/job-input/{token}`); файл удаляется в `finally` в `WebJobs.execute`. Без секрета ссылок нет — задание завершается ошибкой и возвращает монеты. Цена — как у обычной песни (`suno`); фактическая стоимость пишется в `ledger.api_usd` — сверить с тарифом Kie для upload-cover.

## 3b. Музыка и голос: хаб, плеер, шеринг
- **Хаб** (`app.html`, `#audio[?tool=music|tts|clone]`, `audioView` → `audioHub`): «2.5D-сцена» из `docs/gs-music.js` + `docs/gs-music.css` (общие для `app.html` и `landing.html`; `window.GSMusic`). По центру карточка Player, по бокам — карточки режимов «Создать музыку» / «Диктор» / «Клонирование»; активная карточка открывает композер (`#music` / `#voice`). Пилюли «Музыка»/«Голос» в `.umodes` из других режимов ведут в хаб (внутри music/voice переключаются как раньше); дубли карточек Диктора/клонирования на стартовом экране `#voice` удалены.
- **Плеер**: один `<audio>` на сайт (`GP` в `app.html`); хаб и Track Overlay работают через `gpEngine` (адаптер к `GP`), на лендинге — `GSMusic.engine`. ≡ в карточке переключает её внутренность в компактный список. Track Overlay (`openTrack` → `GSMusic.trackDialog`, `dialog.mdlg.glassdlg`): обложка, управление, текст, «Поделиться / Скачать / Повторить стиль». Текст — `result.tracks[].lyrics` (`music_provider`: поле `prompt` ответа Suno, т.е. свой или сгенерированный текст, плюс загруженный пользователем).
- **Мини-плеер сайдбара**: состояние `{state, dismissed}` в `localStorage` `gs.gp.ui`; на десктопе сайдбар — рейка 64 px (развёртывается по hover), свёрнутый плеер — обложка 40 px; × скрывает плеер (пауза), новый запуск трека снова показывает.
- **Чарт на лендинге**: `GET /api/public/trends` для музыки отдаёт `track_title`, `lyrics` (≤ 300 симв.), `cover_url` (`/api/public/trends/{id}/media?part=cover`); «Создать в этом стиле» → `sessionStorage gs.trend {act:'style', mode:'music', prompt}` → `/app#audio` (гость сначала входит).
- **Публичная страница `/s/{token}`** (`web_platform.share_page`, `SHARE_PAGE`): `og:image` — обложка `/s/{token}/cover` (только музыка с обложкой; токен-ограниченный маршрут, пробный водяной знак — как у `/media`), иначе `social-preview-v2.png` (видео/текст/музыка без обложки); для музыки показывается текст. Новые коды — 8 символов base62 (`Database.ensure_private_share`, повтор при коллизии); поиск принимает длины 7–8 и 16–64, поэтому старые 32-символьные ссылки работают без миграции. Неизвестные коды ограничены по IP (`share_blocked`, 20 промахов за 10 минут → 429). `hero.webp` остаётся только в Mini App и `glossary.html`.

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
