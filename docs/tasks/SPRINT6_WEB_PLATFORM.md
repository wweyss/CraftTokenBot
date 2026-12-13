# GPT Studio 2.0 — Sprint 6: полноценная веб-платформа / Creative Workspace

> Единое самостоятельное ТЗ для Claude Code. Заменяет все предыдущие обсуждения и частичные промпты о веб-версии. Реализация ещё не начата. Это задача на реализацию, а не только на составление плана или мокапа.

## 0. Старт и правила работы

Репозиторий wweyss/CraftTokenBot, ветка feat/sprint6-web-platform, production https://gptstudioai.ru. Работай в этой ветке, не создавай новую без необходимости. Сначала git fetch origin, проверь status и отличие от origin/main; интегрируй свежие изменения безопасно, не затирай работу коллег. Прочитай AGENTS.md, CLAUDE.md (если есть), данное ТЗ, index.html, docs/index.html, mini_app.py, main.py, database.py, models_catalog.py, pricing.py, payments.py, относящиеся к задаче тесты, Alembic, compose, Nginx и deploy scripts. Не выполняй весь backlog из docs/tasks. Имена файлов и API сверяй с фактическим кодом.

Используй текущий стек Python / aiogram / aiohttp / PostgreSQL / Alembic / Redis / Docker и нативный HTML/CSS/JS. Не внедряй React, отдельный Node backend, новый AI-агрегатор или переписывание исправных компонентов. Общая бизнес-логика, каталог, баланс и аккаунт. Веб-режим включается безопасным feature flag, по умолчанию выключенным до подготовки инфраструктуры; старый Telegram режим должен работать независимо от новых env. Реализуй последовательно все этапы ниже, проверяя каждый, не останавливайся на одном макете. Если внешние секреты недоступны, реализуй интеграцию и мок-тесты, явно укажи что не проверено; не придумывай секреты. При действительно блокирующей финансовой/архитектурной неоднозначности не делай необратимых действий.

Не merge, не деплой, не выполнять production SQL, не менять реальные балансы, не вызывать платные API при тестировании. Запушить рабочую ветку и подготовить PR без merge. Не включать реальные данные пользователей в тесты, скриншоты или логи.

## 1. Цель и маршрутизация

Создать самостоятельную платформу, на которой можно зарегистрироваться, вести AI-диалоги, создавать фото/видео, редактировать изображения, получать и скачивать результат без Telegram. Три интерфейса:
- / — публичный маркетинговый лендинг для обычного браузера.
- /app — Creative Workspace, самостоятельный рабочий кабинет (гостевой просмотр разрешён).
- Telegram Mini App — существующий компактный интерфейс, визуально и функционально неизменный, включая Telegram Desktop шириной 1920px.

Сохрани прежние ссылки из бота, query data/sig/tok, BotFather menu URL, GitHub Pages fallback. При необходимости выдели /miniapp как явный маршрут и обнови серверные ссылки совместимо; старый / с Telegram launch context должен продолжать открывать Mini App. Не определяй Telegram только по ширине, hostname или наличию window.Telegram: SDK загружается и в браузере. Отдельно определяй runtime, транспорт (HTTP own domain vs sendData fallback), auth (Telegram initData/token vs cookie session). Нынешняя isWeb() — определение транспорта, не desktop mode. UI runtime не даёт прав авторизации. Не допускай показа лендинга внутри Telegram или мерцания неправильного интерфейса при старте.

Поддержи прямое открытие /app, обновление страницы, Back/Forward и переход из лендинга в конкретный инструмент. Единый index.html с зеркальным docs/index.html; можно вынести web-only CSS/JS/assets в отдельные файлы при сохранении GitHub Pages, явной static allowlist и совместимости существующего test harness. Не дублируй DOM id, не создавай отдельный backend. Все новые desktop стили ограничить body[data-mode="browser"] и @media (min-width: 900px); лендинг и обычный мобильный браузер также адаптивны. В Telegram сохранить текущие safe-area, ширину до 560px, нижнюю навигацию, скролл, клавиатуру, кнопки, тексты и все текущие рабочие сценарии.

## 2. Публичный лендинг — отдельная продающая страница

Референс по структуре и пользовательскому пути: https://gptunnel.ru/ (GPTunneL). Изучи доступные публичные страницы; не копируй их HTML, графику, тексты или фирменный стиль. Если сайт недоступен, используй описанную здесь композицию. Лендинг не должен выглядеть как кабинет, увеличенный Mini App или каталог из мелких одинаковых карточек.

Визуальная концепция GPT Studio: cinematic premium, глубокий чёрный/графит, мягкие медно-оранжевые акценты (#ff923f, #ffb87f), золотая монета со звездой из текущего SVG, выразительная типографика, воздух, тонкие границы, реалистичные изображения. Не превращать дизайн в неоновое казино. Использовать текущий логотип и hero.webp там, где уместно. Собственные/лицензированные оптимизированные WebP/AVIF, без чужих водяных знаков. Не выдавать иллюстрации за реальные генерации пользователя.

Структура лендинга:
1. Sticky topbar: логотип GPT Studio, Возможности, Нейросети, Примеры работ, Тарифы, FAQ; справа Войти / Кабинет и «Начать создавать». Мобильное меню, доступное с клавиатуры.
2. Hero: крупный заголовок «Все нейросети. Одна платформа.», подзаголовок про тексты, изображения, видео и доступные аудиоинструменты. CTA «Начать создавать» → /app, вторичная кнопка «Исследовать модели». Атмосферный медный mesh gradient, кинематографическая композиция из качественных примеров; не показывать форму логина без действия пользователя.
3. Возможности: крупные визуальные карточки AI-чат, изображения, видео, фоторедактор, музыка, помощник промптов; переход в конкретный инструмент. Недоступные инструменты честно обозначить.
4. Логотипы и популярные модели: динамический серверный каталог, реальные доступность/название/назначение/цена; переход ко всем моделям. Не придумывать количество моделей, скидки или бесплатные возможности.
5. Креативная лаборатория: профессиональная фотосессия, предметная съёмка, рекламный креатив, кинематографичный кадр, аватар, замена фона, улучшение фото, анимация изображения (если доступно). Клик заполняет соответствующий инструмент/сценарий/промпт, но не запускает платную операцию. Качественные превью и мягкий hover.
6. Как работает: выбрать инструмент → описать идею/прикрепить фото → получить результат. Единый баланс сайта и Telegram после привязки.
7. Тарифы: реальные серверные цены/пакеты, прозрачный расход кредитов; не придумывать курс CR/RUB. Stars сохранить, рублёвые платежи пока не активировать.
8. FAQ: модели, расчёт цены, пополнение, привязка, хранение/скачивание и возвраты.
9. Юридический footer: оферта, политика персональных данных (152-ФЗ), тарифы, реквизиты продавца, поддержка. Подготовить реальные маршруты и редактируемую структуру документов; отсутствующие реквизиты и условия отметить как черновики, не придумывать ИНН/ФИО/адрес. Не утверждать готовность к ЮKassa/соответствие закону без фактических документов.

Контент max-width около 1440px, адаптивные отступы 24–40px, крупные hero/визуальные секции, качественная сетка, SEO title/description, доступная семантика. Без внешнего тяжёлого видео autoplay или лишних JS библиотек. Лендинг не должен зависеть от авторизации или доступности каталога для отображения основного контента.

## 3. Creative Workspace (/app)

Отдельный спокойный тёмный интерфейс для ежедневной работы, а не лендинг. Верхняя служебная панель: кнопка бокового меню, текущий раздел, баланс с существующей золотой SVG-монетой, пополнение, Войти/Кабинет. Баланс только подтверждённый сервером; гостю тире, не фиктивное число. Сохранить основной/бонусный баланс и показывать ограничения.

### Выдвижная боковая панель
- Слева выезжающее меню: раскрытая ширина 240–260px, свёрнутая 64–72px (иконки), кнопка toggle всегда доступна.
- На desktop контент расширяется/сужается вместе с меню; на меньших экранах drawer поверх контента с backdrop, Escape, закрытием вне меню и управлением фокусом.
- Плавный переход 220–280ms, подписи через opacity/translateX, активный индикатор, tooltips в компактном режиме, aria-expanded, клавиатура. Сохранение только настройки раскрытия в localStorage (не credentials).
- Разделы: Главная, Новый диалог, AI-чат, Изображения, Видео, Музыка, Фоторедактор, Все модели, Мои генерации, Черновики; внизу Пополнить, Личный кабинет, Настройки, Поддержка. Недоступные возможности не имитировать. Desktop bottom nav скрыта; Telegram bottom nav неизменна.

### Главная кабинета
Заголовок «Что создадим сегодня?», универсальный composer с выбором модели/типа задачи, вложениями в поддерживаемых режимах, стоимостью и отправкой. Ниже быстрые переходы, модели, шаблоны, последние работы. Переиспользовать существующие обработчики, не дублировать платные операции. Сохранить введённый текст и выбранные параметры при навигации.

### AI-чат
Реальный диалог в браузере: выбор модели, сообщения, список своих диалогов, новый диалог, копирование ответа, поле ввода, стоимость и допустимый источник кредитов. Существующий контекст и ограничения, серверная проверка владельца каждого диалога. Не имитировать streaming; реализовать обычный ответ, если streaming отсутствует. Добавить нужные API списка/чтения/создания диалогов, расширить текущие text_request/enhance_prompt для browser без sendData. Markdown ответа безопасно санитизировать или отображать как текст.

### Студия
Две колонки на >=900px: слева 340–420px настройки, справа гибкая живая лента генераций. На узком экране одна колонка. Выбор реальной модели, промпт, доступные параметры, цена, кнопка «Сгенерировать». Параметры, не поддерживаемые выбранной моделью, не показывать как рабочие.
Фоторедактор: Speed/Quality, все 8 текущих сценариев, два слота (1–2 файла), drag-and-drop на ПК, выбор/превью/удаление/замена. JPG/PNG/WEBP, до 10MiB каждый, текущий общий multipart limit 25MiB и проверка MIME по содержимому. Не сохранять личные фото в localStorage.
Лента: модель, дата, промпт, тип, статусы queued/running/succeeded/failed/reconciliation, превью/текст, цена и подтверждённый возврат, «Скачать». Без выдуманного процента прогресса. Отдельный раздел Мои генерации с фильтрами и пагинацией. Черновики не уничтожать. Музыку реализовать через реально доступный pipeline либо явно показать ограничение.

### Каталог и профиль
На desktop 3 колонки карточек моделей, поиск и существующие фильтры, актуальные цены/статусы/ограничения. Профиль: имя, привязанные способы входа, основной/бонусный баланс, история, «Привязать Telegram», выход. Не добавлять фиктивные данные или новые модели/наценки.

## 4. Premium Motion / Copper Spotlight

Общий motion tokens: --motion-fast:150ms; --motion-normal:240ms; --motion-slow:450ms; --ease-premium:cubic-bezier(.22,1,.36,1). Изолировать эффекты web-only от Telegram Mini App. Не transition:all.
- Copper Spotlight: локальная radial-gradient подсветка за курсором на карточках моделей, инструментов, тарифов, шаблонов; pointermove обновляет CSS --mouse-x/--mouse-y через rAF при необходимости, псевдоэлемент pointer-events:none; низкая прозрачность, не перекрывать текст.
- Hover Lift: translateY(-3/-4px), мягкая тень, медная граница; без layout shift и сильного свечения.
- Главные CTA: небольшой подъём, однократный Shine Sweep, стрелка сдвигается на 3–5px, active scale(.97–.99); disabled не интерактивен.
- Галерея: zoom 1.05–1.08, overlay, подпись, «Попробовать»; на touch действие видно и без hover.
- Иконки: мягкий scale/сдвиг, допустимый небольшой поворот символа GPT Studio; не искажать чужие логотипы. Верхняя навигация: animated underline, sticky blur.
- Hero: ненавязчивый медный mesh/radial gradient, мягкое движение света и опциональная реакция на курсор, статичный fallback; короткое последовательное появление заголовка/CTA. Без WebGL, Three.js, бесконечных JS-анимаций, полноэкранного прелоадера.
- Scroll reveal через IntersectionObserver один раз, opacity + translateY(12–20px); исходный контент виден без JS. Переходы разделов fade/slide 150–220ms без сброса формы; модалка fade/scale; skeleton/shimmer при настоящей загрузке; короткое появление готовой карточки.
- Hover только @media (hover:hover) and (pointer:fine), focus-visible, контраст, prefers-reduced-motion отключает движение, фоновые эффекты при hidden tab останавливаются. Не делать глобальный mousemove и тяжёлые зависимости. Анимации не блокируют клики, чтение, загрузку, polling и скролл.

## 5. Авторизация и гостевой UX

Окно входа по Войти или попытке платного действия гостя: Telegram (официальный login flow или одноразовый код/ссылка из бота), Яндекс ID (OAuth), Email (6 цифр). Не требовать Telegram у email/yandex пользователя. До входа разрешить просмотр каталога, заполнение формы, выбор модели, локальные фото; не отправлять AI или дебет.

Pending action хранит тип, модель, параметры, промпт, сценарий, стабильный request_id; File в памяти. Для redirect OAuth сохранить несекретные данные формы безопасно на время авторизации (предпочтительно серверный короткоживущий challenge/черновик, не класть приватные промпты в URL); при потере файлов попросить приложить повторно. Popup проверяет origin/state. После входа получить серверный профиль, тариф и доступность; автоматически продолжить ранее явно запрошенную операцию строго один раз только если цена, параметры и согласие не изменились; иначе повторное подтверждение. При нехватке баланса перейти к тарифам с сохранённой формой. Cancel/ошибка входа не очищает форму. Никаких автозапусков от просмотра шаблона. Модалка с aria-modal, focus trap, Escape и возвратом фокуса.

API (имена уточнить по текущему коду):
- GET /api/auth/me, POST /api/auth/logout;
- POST /api/auth/telegram (либо start/verify для bot challenge);
- GET /api/auth/yandex/start и callback;
- POST /api/auth/email/send-code и verify-code;
- POST /api/auth/link/telegram/start и verify;
- GET /api/auth/methods (доступность способов по конфигурации).
Изучить актуальные официальные спецификации Telegram/Яндекс ID; не выдумывать OAuth URL, подписи или claims. Проверять state, redirect URI, одноразовость, PKCE где поддерживается, provider subject через серверную верификацию. Код Telegram привязан к browser challenge, подтверждается реальным Telegram sender; TTL/one-time/rate limits. Нельзя входить по переданному username/user_id.

Сессии: криптографический непрозрачный random token, hash на сервере, Secure HttpOnly SameSite=Lax cookie, ограниченный TTL, ротация при входе/привязке, logout отзывает, CSRF+Origin для cookie writes, no wildcard CORS, no-store для приватных ответов. Не хранить токены в localStorage. OTP: CSPRNG 6 цифр, TTL 5 мин, до 5 попыток, cooldown 60s, rate limit по email/IP/challenge, HMAC с отдельным секретом, атомарное одноразовое потребление, одинаковые ответы против enumeration. Не логировать коды/credentials/личные промпты.

Telegram: сохранить verify_init_data, verify_token, sender binding, signed profile, 4096 UTF-8 bytes sendData. Невалидный непустой initData не должен обходиться cookie/token fallback; при конфликте идентичностей отклонить. Не считать data URL авторизацией. no-referrer, исключить tok/data/sig и OAuth code из access logs, не передавать третьим ресурсам. При отсутствии новых env показывать недоступность соответствующего метода, Telegram работает.

## 6. PostgreSQL: единый аккаунт и безопасная миграция

Текущий users.user_id исторически Telegram ID и FK для wallets/preferences/dialogs/ledger/referrals и др. В проверенной ранее версии schema 0007_haiku_slot; сначала сверить текущий head. Не делать PK nullable и не генерировать фиктивные Telegram ID для Bot API.

Предпочтительно сохранить users.user_id как внутренний account id, добавить nullable UNIQUE telegram_id и backfill существующих telegram_id=user_id. Для новых веб-пользователей отдельный непересекающийся диапазон ID (например negative sequence после проверки всех CHECK/FK и кода); если несовместимо — спроектировать безопасный internal account_id. Все входящие Telegram handlers разрешают реальный telegram_id в account id; исходящая доставка и ADMIN_IDS используют только реальный проверенный telegram_id. Проверить deep links, рефералы, контекст, платежи, уведомления, блокировки. Новые users/wallets/preferences/identity создавать атомарно.

auth_identities: id, user_id FK, provider, provider_subject, verified_at, created_at, UNIQUE(provider,provider_subject). Сессии и одноразовые challenges с отзывом, TTL, rate limits; подтверждённый стабильный subject, не имя. Не объединять по совпадающему email без явного доказательства обеих сторон. Один Telegram ID — один аккаунт и кошелёк. Welcome bonus сохраняет текущую Telegram-политику, не размножается через способы входа.

Привязка Telegram: подтверждение обеих учёток, транзакция, идемпотентность, уникальность. Если Telegram уже у другого аккаунта, не перезаписывать его, не создавать второй кошелёк. Реализовать безопасное объединение с проверкой обеих сторон, блокировкой активных резервов, платежных/реферальных конфликтов, сохранением истории и балансов; при невозможности доказать корректность вернуть контролируемый конфликт и процедуру ручной миграции, а не терять данные/обещать автоматический merge. Ротация/отзыв старых сессий при объединении.

Alembic additive migrations, обновить SCHEMA_REVISION, сохранить данные/историю/Stars/charge_id/рефералы/paid и bonus/bonus expiry. Не create_all и не drop/reset. Проверить миграцию с копией тестовых старых данных и повторным запуском, rollback приложения при строгом schema check; задокументировать backup и безопасный rollout. gptstudio_migrator и gptstudio_app: явные минимальные grants SELECT/INSERT/UPDATE/DELETE/USAGE sequence по необходимости; ранее production не хватало UPDATE ledger. Проверять под application role, не только владельцем. Не выдавать SUPERUSER, ALTER, DROP приложению.

## 7. Независимые веб-генерации и история

Нынешний web_submit/web_job через WebChat доставляет в Telegram; это не подходит для аккаунтов без telegram_id. Разделить AI execution, финансовую финализацию и delivery. Переиспользовать действующие run_image/run_video/run_edit/run_enhance, text pipeline, pricing/catalog и провайдеры (рефакторинг общих частей по необходимости). Browser result не зависит от Bot API. Telegram доставка и существующий toast/HTTP контракт остаются рабочими.

POST /api/miniapp/generate: сохранить Telegram multipart schema, лимиты и fallback; расширить cookie+CSRF, text_request и другие реально поддержанные действия. 202 с generation_id и статусом для browser; повтор с тем же request_id и payload возвращает ту же задачу; несовпадающий payload — конфликт. Клиент не назначает user_id, цену, провайдера или состояние баланса. Ошибки 401/402/409/429/503 с безопасным сообщением, без ложного обещания возврата.

Durable generation_jobs: UUID, account/user_id FK, request_id UNIQUE(user_id,request_id), payload fingerprint, source, action, model_slot, actual_model, prompt, parameters, status, timestamps, reservation_ledger_id, reserved_paid/bonus, charged_credits, api_usd и estimated flag, provider task id (если есть), result metadata, безопасная ошибка. Несколько файлов — отдельная таблица/структура. Сохранять минимально нужные входные фото приватно до выполнения и очищать по политике хранения. Worker с durable claim/lease, восстановлением после рестарта, ограничением concurrency и bounded queue; asyncio.create_task без durable state недостаточно. Не повторять платный внешний вызов при неопределённом исходе.

Результаты — приватный persistent volume/объектное хранилище, не PostgreSQL blobs и не публичный static. Не полагаться на временный URL провайдера. Проверять допустимый источник, MIME/size, таймауты и SSRF при загрузке результатов; атомарная запись, очистка orphan files. Приватный storage key, не принимать произвольный путь от клиента. Ограничения хранения/квот, удаление своих результатов по политике, документация backup/retention. Не публиковать личные генерации без явного согласия.

GET /api/miniapp/history?limit=20&cursor=... — только текущий аккаунт, стабильная cursor pagination newest first. GET /api/miniapp/history/{generation_id} — статус и метаданные. GET /api/miniapp/history/{generation_id}/download — только владелец, только готовый файл, корректные MIME/Content-Disposition/no-store; preview через защищённый маршрут, support Range для видео по необходимости. Multi-file поддержать без раскрытия storage path. Чужой id — безопасный 404. Не выдавать старый ledger за историю скачиваемых файлов. История новых Mini App jobs по возможности общая, не обещать ретроспективный backfill.
Frontend: polling 2–5s при активных задачах, backoff при ошибке, замедление без задач, пауза hidden tab/logout, без дублирующихся таймеров, актуальный баланс после reserve/capture/refund; preview изображения/видео/audio/текста, доступное скачивание.

## 8. Финансы — критическая часть

Сохранить серверное ценообразование, paid/bonus, премиум paid-only, бонусы/Stars/рефералов, реальную/оценочную себестоимость. Публичный каталог не даёт права покупать. Не менять тарифы или модели. Reserve → API → Capture/Refund; использовать атомарную транзакцию резерв+durable job, сохранить paid/bonus split, конкурентную блокировку кошелька и идемпотентные capture/refund (ссылка на reserve, уникальные terminal settlement, условный переход state). Один request_id — не более одного платного исполнения и одной финализации. Обеспечить совместимость старых Telegram и browser расходов из одного кошелька.

Известная проблема: ранее capture_credits падал permission denied for table ledger после доставки. Не воспроизводить. В browser результат сначала приватно сохранить, затем атомарно capture+успешный статус и только потом открыть скачивание. Если capture упал — reconciliation, повторять финализацию без вызова AI; если исход внешнего вызова неизвестен, не повторять/не refund вслепую. Ошибка доставки в Telegram не должна менять уже совершённую операцию повторно. Проанализировать существующее поведение отдельно и сохранить контракт там, где это безопасно. Не обещать возврат до подтверждения БД. Проверить рестарты на каждом шаге, конкурентные запросы и повторное получение результата. Старые production ledger резервы (ранее id 11 и 16) не исправлять автоматически в этом спринте.

## 9. Оплата, инфраструктура и конфигурация

Сохранить Telegram Stars и действующие платежи. В browser реальные тарифы и доступный честный путь пополнения через Telegram после привязки; без Telegram показать ограничение до подключения веб-оплаты. ЮKassa — подготовить архитектуру, юридические страницы и понятный disabled state, не включать боевой checkout без отдельной задачи, проверенных реквизитов и секретов. Не обещать полноценную готовность платежей/152-ФЗ.

Текущая инфраструктура: RU server bot+DB+Redis, EU egress через Xray, aiohttp :8080 за Nginx HTTPS, production port 127.0.0.1:8080:8080. Не менять транспорт Telegram, trust_env/proxy rules, OpenRouter/других существующих AI providers. Для OAuth/SMTP применить осознанную отдельную сетевую конфигурацию, не утекать секретами и не ломать egress. Не пересоздавать DB/Redis/Xray, не удалять volumes. Production compose отдельно от reference; подготовить минимальные изменения Nginx/compose: /app, /miniapp при необходимости, static allowlist, upload size, timeouts, приватный volume, no-store для API. CSP/headers с учётом Telegram SDK/OAuth и existing assets.

.env.example и документация (сверить фактические имена): WEB_BASE_URL, WEB_PLATFORM_ENABLED, WEB_AUTH_ENABLED, WEB_SESSION_SECRET, WEB_SESSION_TTL, YANDEX_CLIENT_ID/SECRET/REDIRECT_URI, EMAIL_OTP_SECRET, EMAIL_SMTP_HOST/PORT/USER/PASSWORD, EMAIL_FROM, GENERATION_STORAGE_PATH, GENERATION_RETENTION_DAYS. Настройка OAuth redirect, bot challenge, SMTP TLS, session/OTP secret rotation, storage permissions, backups и rollback. Секреты только env, не коммитить. Feature flags и graceful fallback. Подготовить отдельный staging сценарий с моками; production не запускать.

## 10. Совместимость и приёмка

Снять baseline до правок: полный список id из index.html (включая SVG), скриншоты Telegram/mobile/desktop и результаты текущих тестов. Все исходные id и функции тестового контракта сохранить; новые id уникальны. Особенно i-gcoin/gc-a/gc-b, coinEl/rich/COIN, view-*, studio-*, gen-bar/gen-go, gen-select/hint, prompt/count/error, assist-*, text-*, edit-*, model-list/tabs/search, draft-list/clear-drafts, chip-*, big/paid/bonus-balance, package-list/pay-package/toast. Существующий gold SVG со звездой неизменен; native select сохраняет emoji fallback 🪙, полный формат кредитов (CR) там, где сейчас нужен. Если переносишь gen-bar в desktop колонку, перемещай один DOM-узел и возвращай при смене режима, не клонируй id. Сохрани 8 сценариев и 1–2 файла.

Все 11 текущих тестов tests/miniapp_behavior.js без ослабления assertions: neutral catalog без payload, блокировка paid sendData, empty catalog fallback, confirmed statuses, 4096 bytes, currency format, dynamic select hints, editor slots/presets, multipart edit, invalid/unconfirmed block, HTTP generate/GitHub Pages fallback. Учитывать stub VM: не считать его визуальным тестом. Сохранить точное Telegram-сообщение DONE_WEB и семантику transport. Если тестовый файл расширяется, исходные сценарии должны остаться.

Добавить:
- JS: browser/Telegram detection на одинаковой ширине; legacy URL; sidebar toggle/persistence, drawer keyboard, reduced motion; guest modal, prompt/files preservation, no AI before auth, resume once, price change, insufficient funds, logout, history/polling, balance, original ids/unique ids, HTML byte equality.
- Backend: session/CSRF/origin/expiry/logout; Telegram bad credentials/replay/conflict; OAuth state/callback/mocked provider; OTP expiry/attempts/replay/rate limit; account without Telegram; link conflict/merge safety; old-user migration; bonus once; access isolation for history/dialogs/download; browser no Telegram API; old multipart paths; duplicate/concurrent request; permission under app role; capture failure, reconciliation, refund once, restart/unknown provider result; storage traversal/SSRF/size; no secret leakage.
- Реальный browser E2E/Playwright либо документированный visual check: 360/390/560/768/899/900/1024/1440/1920px; лендинг desktop/mobile, /app drawer collapsed/expanded, studio/feed, auth modal, all models grid, hover spotlight, keyboard/touch, reduced motion, no horizontal overflow. Telegram Android/iOS/Desktop по возможности проверить реально, иначе чётко пометить эмуляцию. Сравнить before/after screenshots Mini App; «100%» не заявлять без визуальных доказательств.

Команды:
    python -m unittest discover -s tests -v
    node tests/miniapp_behavior.js index.html
    node tests/miniapp_behavior.js docs/index.html
    cmp index.html docs/index.html
    git diff --check
Плюс Python syntax, Alembic upgrade на отдельной PostgreSQL (TEST_DATABASE_URL), тест с ограниченной ролью, Docker build, CI. Платные AI/SMTP/OAuth mock. Не использовать production. Указать точные pass/fail/skip, не выдавать неисполненные тесты за успешные.

## 11. Этапы, экономия контекста и итог

Один рабочий branch, логические коммиты, без масштабных несвязанных изменений:
A. Baseline, runtime/routes, лендинг, workspace и premium motion, изоляция Mini App. Снять скриншоты.
B. Accounts, миграции, auth/session/Telegram linking.
C. Durable jobs, финансовые гарантии, приватное хранение, history и browser text chat.
D. Интеграция frontend: real auth, guest resume, feed, downloads, balance/profile/tariffs.
E. Юридическая структура, config/deploy docs, тесты, визуальная проверка.

После каждого этапа запиши краткий checkpoint в docs/tasks/SPRINT6_PROGRESS.md: сделано, commit, тесты, блокеры и следующий шаг. Не перечитывай всю историю чата и не переписывай одни и те же файлы без необходимости. Не останавливайся только ради согласования визуала: этот документ уже определяет концепцию. Не делать merge/production rollout. При необходимости продолжения новой сессией читай этот файл и checkpoint.

Финальный отчёт: branch, commit SHA, PR, изменённые файлы, API, архитектура accounts/jobs/settlement, миграции и grants, env без секретов, инструкции владельцу для OAuth/SMTP/Telegram/storage/legal/оплаты, результаты тестов и реальные ограничения, скриншоты лендинга 1440/390, кабинета с двумя состояниями sidebar, студии, Telegram before/after. Отдельно отметить, что реально работает без Telegram и что требует конфигурации. Не считать макеты, заглушки или мокированные внешние интеграции подтверждением боевой готовности.

Definition of Done: независимый пользователь без Telegram может войти через настроенный метод, при наличии разрешённого оплаченного баланса выполнить поддерживаемую генерацию и получить приватный результат на сайте; с Telegram — единый аккаунт/баланс после безопасной привязки, старые сценарии работают. Публичный лендинг отделён от кабинета, меню выезжает, Copper Spotlight работает, мобильный Mini App не регрессирует, 11 исходных тестов и новые критические проверки проходят. Никаких production изменений без отдельного разрешения.
