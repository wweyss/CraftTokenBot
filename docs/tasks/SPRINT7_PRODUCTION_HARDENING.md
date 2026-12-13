# GPT Studio — Sprint 7: Production Hardening & Quality Audit

## 0. Задача и границы

Стабилизировать существующие сайт, Telegram Mini App и бота перед массовым запуском. Это самостоятельное ТЗ по результатам статического аудита main от 13.12.2026 (99f56be5e32c9b2c0211bb8df2282e6722cf1353), не новый редизайн. Production и реальные платные генерации аудитом не проверены. Перепроверить находки на свежем origin/main; уже исправленное не переделывать.

Работать в feat/sprint7-production-hardening, прочитать AGENTS.md. Сохранить чёрно-медный дизайн, sidebar, hover, золотую SVG-монету, Mini App IDs, идентичность index.html и docs/index.html. Сохранить цены, провайдеров, бонусы, Stars, рефералов, Xray egress. Минимальные целевые правки вместо переписывания проекта. Не запускать весь backlog. Не merge, не deploy, не менять production SQL, секреты, балансы или тома. Новые миграции — Alembic, проверять приложение под ограниченной ролью. Платные API и платежи тестировать моками. Любые изменения финансовой политики согласовать отдельно.

## 1. P0 — Релизы и инфраструктура

Доказательство: workflow 49124474413 (https://github.com/wweyss/CraftTokenBot/actions/runs/49124474413): CI 346 тестов OK, Docker build OK; deploy exit 75 Another GPT Studio deployment is already running. Это не доказывает, что production отстаёт: другой deploy мог завершиться. Сверить release read-only, не считать main доказательством запущенной версии.

- GitHub Actions concurrency для деплоя, безопасный retry конфликтов; не удалять flock.
- Идентификатор реально запущенной сборки, readiness HTTP + DB + приложение, не только running контейнера. Метрики и служебные данные не раскрывать клиентам.
- Проверить постоянный private volume результатов в реальном production compose (репозиторий содержит reference).
- Backup/rollback с учётом строгого schema check; не восстанавливать старую БД поверх новых платежей. Проверить права gptstudio_app, не расширять до DDL/DELETE защищённых таблиц.
- Ошибка optional web env, storage или recovery не должна выключать Telegram polling; корректное завершение workers перед закрытием БД.

## 2. P0 — Финансовые операции для трёх интерфейсов

Код: main.py run_paid (632–668), paid_text (1160–1201), web_submit (1517–1561), database.py reserve_credits/capture_credits/refund_credits (230–283), web_platform.py prompt_enhance (574–617). В старом Telegram pipeline доставка происходит до capture, reservation обнуляется до подтверждения capture; при сбое БД резерв может зависнуть. Отдельный prompt_enhance без durable operation и request_id. Низкоуровневые capture/refund не защищены сами по себе от повторной финализации.

- Общие durable гарантии для text/image/video/edit/music/enhance, bot/Mini App/browser: атомарные reserve+operation, уникальная связь с ledger, однократное settlement, неизменные paid/bonus правила. Сохранять фактическую и оценочную себестоимость отдельно.
- Сохранить результат/подтверждённый исход, capture/refund идемпотентны, неизвестный исход → reconciliation. Повторно доставлять готовый результат без нового AI-вызова; определить явную политику при Telegram delivery failure, не обещать возврат до commit.
- Ошибки capture/refund, timeout, restart и повтор запроса не должны терять оплаченные операции. Согласовать общие concurrency/расходные лимиты, не использовать только in-memory busy.
- Проверить инварианты wallets/ledger, повторные capture/refund и бонусы, истёкшие во время резерва (не превращать в бессрочные, не терять законный остаток).
- Старые зависшие резервы, включая ранее замеченные id 11/16, только read-only диагностика; не исправлять реальные балансы без доказательств и отдельного решения.

## 3. P0 — Очередь и провайдеры

Код: web_jobs.py 37–81, 92–124, 137–225; database.py 822–910. queue.full() проверяется до await и commit, put_nowait может упасть после reserve; startup recover ставит jobs в bounded queue до запуска workers (backlog >50); sweeper чистит storage, но не делает периодическое settlement. Ошибка submit после commit может ошибочно ответить «ничего не списано» (mini_app.py 508–513).

- PostgreSQL — источник истины queued/running/reconciliation. Надёжный claim/lease с защитой от повторного исполнения и периодический подбор queued. Переживать перегрузку и рестарт, сохранять request_id + fingerprint, возвращать существующий job при повторе даже при полной очереди/смене каталога. Не повторять платный внешний вызов при неопределённом исходе.
- Recovery сохранённых результатов без рестарта, backoff, контроль reconciliation и админ-инструмент с audit trail. Ограничения concurrency, очереди, расходов; корректное shutdown.
- ai_provider.py generate_image/with_retry, generate_video (324–384): различать точно не принятый запрос, неизвестный исход, ошибку и готовый результат. Provider idempotency где официально поддерживается; durable provider task ID для видео, продолжать polling/скачивание вместо повторного POST. Не маскировать неизвестный исход обычным AIError/refund.
- Безопасность внешних URL: allowlist/проверка scheme/host/DNS, запрет внутренних адресов и неожиданных redirects с учётом Xray, MIME/размер/таймаут. Не передавать авторизацию чужому host. Не менять существующую proxy схему.

## 4. P0 — Цена и модель

web_jobs.py submit quote → execute повторный quote; клиент не передаёт подтверждённый ценовой потолок. database.py _capture может списать больше резерва, text start price не является потолком.

- Серверная quote с TTL, account/model/params binding, явно подтверждённый максимум. Fixed-price фиксировать; text «от» + понятный лимит, оценка и фактический расход. Изменение цены/модели до принятия требует согласия; при недоступности после принятия безопасное завершение согласно согласованной политике. Не списывать выше подтверждённого максимума.
- Не подменять согласованную модель незаметно. Хранить фактическую версию, параметры и цену в job, показывать пользователю.
- Проверить экономику 5 Stars-пакетов из payments.py (100/75, 300/199, 650/399, 1400/799, 2800/1499 CR/Stars), чистую выручку, FX, себестоимость, рефералов, бонусы, retries. Недостающие реальные данные запросить у владельца; тарифы самостоятельно не менять.

## 5. P0 — Аккаунты и привязка

database.py ensure_user 87–105, link_telegram 659–676, merge_empty_web_account 959–983, web_platform.py link_verify 381–404. Merge при нулевом балансе переносит identities/jobs, но не dialogs/saved_prompts/ledger. Нулевой баланс не означает пустую историю. Проверить путь веб-аккаунта с новым telegram_id: ensure_user и Telegram handlers исторически используют sender ID как PK, возможен конфликт/раздвоение аккаунта.

- Разрешать реальный telegram_id в canonical account ID во всех handlers, профиль/платежи/бонусы/referrals/history; исходящие Telegram сообщения и ADMIN_IDS — только реальный sender/telegram_id.
- Объединение только с подтверждением обеих сторон, транзакцией/блокировками, проверкой всех связанных данных и активных операций. Либо безопасный отказ и понятный ручной процесс. Не переносить job отдельно от ledger; не терять историю, промпты, preferences, paid/bonus, платежи, referrals, welcome marker. Исключить повторное начисление. Отозвать старые сессии, не объединять по совпадению email.
- Проверить login/link challenges, конкурентный вход/привязку, независимые web accounts, возврат к старому Telegram аккаунту. Обновить устаревшую deploy/web-platform.md (там заявлено отсутствие auto-merge).

## 6. P1 — Диалоги, история, приватность

main.py WebBackend.text 1582–1595, database.py save_exchange 353–363, ai_history 462–471; web_jobs.py _settle 218–222. Контекст/сохранение выбирают текущий preferences.dialog_id, который меняется во время работы; web автоматически начинает новый диалог при превышении контекста. Сохранение сообщения после capture может упасть. bot clear_history удаляет, web hide_history скрывает; recent_prompts/ai_history не учитывают hidden_at. TTL списка/get_generation фильтрует даже активные jobs; физический sweep независим от настройки пользователя.

- Зафиксировать dialog_id и контекст при принятии, проверять owner, не смешивать конкурентные сообщения; результат устойчиво сохранять в исходный диалог, повтор settlement не дублирует сообщения. Длинный контекст — объяснить/предложить новый диалог или подтверждение расширения, не делать это незаметно. Согласовать смену модели между интерфейсами.
- Единая семантика очистки, удаления и TTL (1h/24h/7d/30d), исключить скрытые диалоги из контекста; активные/reconciliation видны до завершения. Определить очистку при выполняющемся job.
- Сроки реального удаления личного текста/медиа и сохранения минимального финансового audit trail должны соответствовать обещаниям. Проверять отсутствие файла, не показывать мёртвое скачивание. Storage quotas, диск, orphan/temp cleanup, не удалять активные inputs; тяжёлый I/O вне event loop.

## 7. P1 — Onboarding, канал, бонус, рефералы

main.py welcome 287–305, confirm_web_code 308–325, is_subscribed/claim_bonus. Канал https://t.me/gptstudioai, работающий бот @CraftToken_bot. Владелец проверил REQUIRED_CHANNEL_ID=@gptstudioai, REQUIRED_CHANNEL_URL=https://t.me/gptstudioai, добавил бота в администраторы, API подтвердил administrator. Проверка нового клиента ещё не выполнена.

- Сразу показывать кнопку подписки и «Проверить подписку и забрать бонус» при первом /start. Реальная проверка членства, однократное начисление, понятная ошибка API, бонусные модели и срок действия. Не блокировать платные возможности без подписки. После бонуса направлять к первой генерации.
- Веб-вход через Telegram confirm_web_code обходит обычный welcome: единый onboarding без спама. Проверить реферальную атрибуцию при первом веб-входе/Telegram deep link и linking, не присваивать реферера задним числом без правила. Суммы бонусов не менять.

## 8. P1 — Mini App и баланс

POST /api/miniapp/profile уже реализован (mini_app.py 452–474; index.html loadServerProfile 301–302), не создавать второй API. Проверить фактически обе кнопки: «Открыть GPT Studio» с signed payload и «ОТКРЫТЬ СТУДИЮ» из BotFather без data. Серверный профиль приоритетнее snapshot, refresh при открытии/возврате/профиле/оплате/settlement. Учитывать смену пользователя, ошибки сети, expiry initData/token, гонку public catalog/profile. Не подставлять ноль при ошибке, не доверять initDataUnsafe. GitHub Pages fallback и ≤4096 UTF-8 bytes sendData сохранить; все существующие HTML id и SVG. Синхронизировать index.html и docs/index.html.

## 9. P1 — Рабочий кабинет

app.html gate 331–347, afterLogin 471–473, send 529–542, loadFeed 553–559, chatView 642–663, route 669–698.

- Гостевой просмотр кабинета/каталога без обязательного modal; приватные/платные действия требуют входа. Сохранение draft/model/preset/files при входе; OAuth handoff без токенов/личных данных в URL, потерянные File попросить приложить снова. После входа выполнить только ранее явно подтверждённое действие ровно один раз при неизменных параметрах/цене/согласии. Шаблон только заполняет форму.
- Logout/смена аккаунта очищает private drafts, файлы, pending, timers; 401/403/429/503 и network errors централизованно, не считать сбой API выходом из аккаунта.
- HTTP 202 — принятие job, даже если следующий refresh упал; сохранять job/request ID, не генерировать новый ID для неопределённой операции. При изменении payload новый осознанный запрос. Восстановление feed polling при ошибках, single loop, backoff, visibility, refresh баланса после финализации, история после reload.
- Фоторедактор: app.html требует непустой текст даже для необязательных сценариев, tier выбирается индексом filtered models. Использовать стабильный ключ, валидировать по серверному needs_text, проверить 8 сценариев и 1–2 фото, ограничения 500 символов/10MiB, HEIC/HEIF на iPhone (конвертация или понятное пояснение). Поддерживаемые параметры формата/разрешения/длительности реально передавать, не рисовать фиктивные настройки.
- Chat: безопасный Markdown/код, copy, понятные состояния ожидания/ошибки; не имитировать streaming/progress. Сохранить существующий premium UI и адаптивность.

## 10. P1 — Каталог и платежи

Единый models_catalog для всех трёх интерфейсов и landing. Проверить официальные slugs/фактическую доступность у провайдера (особенно GPT Astra 6.3, Nano Banana 3, DeepSeek V4, Veo 3.1 Lite), не считать hardcoded название доказательством доступности. Проверить context, image ratio, resolution, duration, audio, edit, fallback и bonus eligibility; не менять провайдера/модель вслепую. Проверить противоречивые описания звука Veo. Music в browser честно «скоро», пока нет реальной интеграции.

app.html wallet — только пояснение. Добавить реальный серверный каталог пакетов, выбор, защищённый переход к Telegram Stars, link UX и refresh после оплаты, историю платежей/контакт поддержки. payments.py payment_valid проверяет текущий пакет; проверить смену тарифа между invoice и successful_payment, неизвестный платеж, повтор events, idempotency charge_id, сверку/возвраты и обработку реферальных бонусов. Не включать ЮKassa без отдельного согласования.

## 11. P1 — Security hardening

Сохранить существующие HMAC, Secure HttpOnly cookies, CSRF/Origin, owner-only download, OTP. Проверить негативные сценарии: чужие job/dialog/prompt IDs, malformed/expired initData/token, конфликт Telegram/cookie, OTP replay/race/IP limits (issue_otp сейчас lock по subject, разные email одного IP могут конкурировать), OAuth state/callback, Telegram challenge/link race, logout, session revoke, account switching. Trusted proxy/X-Real-IP только из доверенного Nginx, не от произвольного клиента. Общие rate limits, quota/cost budgets, защита от переполнения диска/очереди. Безопасные upload MIME+decode/разрешение/size, SSRF, traversal, приватные preview/download. Не логировать секреты, URL query токены, личные промпты и фотографии. Внешние интеграции проверить моками; реальные секреты не выводить.

## 12. P2 — Лендинг, поддержка, юридическая и операционная готовность

Проверить и исправить актуальные href «Тарифы», «Примеры работ», модели и CTA. landing.html 294 support=https://t.me/ без адресата, app.html 687 support placeholder. Реальный контакт получить у владельца. HERO_AND_TRENDS_SHOWCASE 436–445 media:null: подготовить структуру собственных/разрешённых WebP/video и до/после; при отсутствии материалов честные placeholders, не придумывать результаты/отзывы/число клиентов. Не новый редизайн. Loading/empty/error states, доступность клавиатуры/мобильных, сохранить hover.

legal_docs.py — черновики. Подготовить список недостающих реальных реквизитов, оферты, privacy/152-ФЗ, условий возврата и хранения/удаления, сторонней обработки, контактов и платёжной настройки. Не объявлять юридическую готовность, не выдумывать документы и не подключать ЮKassa.

Админ-диагностика: release, readiness, queue/backlog/reconciliation, settlement failures, provider errors/cost/balance, storage usage, платежи и alerts. Не раскрывать внутренности публично.

## 13. Приёмка и тесты

Сохранить исходные тесты (346 на audit commit; актуальное количество сверить), не ослаблять assertions. Добавить регрессии по каждому подтверждённому дефекту. Особо:
- QueueFull после reserve, backlog >50, restart/cancel в каждой фазе, capture/refund twice, timeout после принятия провайдером, сохранённый результат, retry HTTP после неопределённого ответа, новый quote/model.
- Одновременный расход site/bot, bonus expiry при reserve, платеж event duplicate/old invoice, linking с историей и балансами, регистрация через сайт, обе кнопки Mini App, бонус за подписку один раз.
- Диалог A→B во время запроса, очистка при активной задаче, expiry/privacy/чужие IDs, OTP/CSRF/Origin/link races.
- 202+refresh error, polling network fail, logout/account switch, guest resume/price change, no-text preset, stable edit tier, mobile uploads.

Команды:
    python -m unittest discover -s tests -v
    node tests/miniapp_behavior.js index.html
    node tests/miniapp_behavior.js docs/index.html
    cmp index.html docs/index.html
    git diff --check
Плюс Python compile, Docker build, migrations на disposable PostgreSQL (TEST_DATABASE_URL), app-check под gptstudio_app. Проверить, что CI действительно исполняет JS, а не только Python. Browser E2E или документированный visual check 360/390/768/899/900/1440/1920 px, iPhone Safari, Android Chrome, Telegram Android/iOS/Desktop. Эмуляцию не выдавать за реальный телефон. Не использовать production-БД/реальные платные API. Указать pass/fail/skip и блокеры.

## 14. Порядок и экономия контекста

A: release verification, финансы/очередь/quote/provider recovery.
B: аккаунты, диалоги, история, бонусы.
C: Mini App/баланс, onboarding, frontend, платежи, каталог.
D: security, эксплуатация, тесты.
E: лендинг, юридическая структура, документация.

На каждом этапе короткий checkpoint docs/tasks/SPRINT7_PROGRESS.md: доказательство, исправление, SHA, тесты, блокеры и следующий шаг. Не перечитывать весь проект каждый раз, не выполнять несвязанные задачи. Если P0 требует большой архитектурной миграции — отдельный логический commit и тестируемая совместимость; не скрывать незавершённое под зелёным CI. Разделять доказанные кодом дефекты, риски, требующие воспроизведения, и UX-улучшения. Итоговый PR с таблицей P0/P1/P2, тестами, изменениями схемы/env, owner decisions и реальным launch readiness. Без merge/deploy. Критерий: ни одна принятая платная операция не теряется молча, подтверждённый максимум не превышается, аккаунт и баланс согласованы, клиент видит результат или честный статус и может обратиться в поддержку.
