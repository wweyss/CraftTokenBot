# Независимое тестирование Mini App

База: `398a18fbe2dbc097762cbead3067ef30d4105bcf` (2026-12-14), HTML blob `7a0758e264d1c9da985577e0bfc3c2c76dbfb557`.
Ветка добавляет только QA-файлы. Никаких изменений main, production, БД, платежей, API и существующих HTML.

## Запуск из корня репозитория (Node.js 20+)

```sh
cmp index.html docs/index.html
node tests/miniapp_behavior.js
node tests/qa/miniapp_regressions.cjs
```

Регрессионные тесты намеренно красные на исходном коде. Они возвращают код 1; не выключать проверки для зелёного CI.
В изолированном JavaScript-прогоне с эмуляцией Node/DOM и Telegram: 12/12 существующих тестов прошли; 5/5 новых требований не выполнены. Нативный Node и реальный браузер на данном коммите ещё не запускались.

## Браузерный прогон (установку делать в QA-копии, не в production)

```sh
cd tests/qa
npm install --no-save --no-package-lock @playwright/test@1.56.1
npx --no-install playwright install chromium
npx --no-install playwright test miniapp_browser.spec.cjs --workers=1 --reporter=list
```

Playwright открывает локальное содержимое index.html на виртуальном origin miniapp.qa.invalid. Перехватываются все сетевые запросы; Telegram SDK, профиль, каталог, ошибки сети, генерации и платежи заменены заглушками. Никаких боевых ключей, реальных Stars, API-вызовов или списаний. Запуск на Chromium не заменяет проверку настоящего Telegram WebView на iOS и Android.

## Воспроизведённые дефекты

| ID | Приоритет | Наблюдение | Требование к исправлению |
| --- | --- | --- | --- |
| QA-01 | P1 | Выбранные 10 секунд не передаются в multipart | Передавать поддерживаемую длительность либо убрать неподдерживаемый переключатель и явно показывать фиксированную длину модели. |
| QA-02 | P1 | applyProfile сбрасывает выбранный Claude на primary | Сохранять доступный выбранный слот после обновления. |
| QA-03 | P0 | При потере ответа следующий submit формирует новый request_id | Идентификатор одной логической операции стабилен до подтверждения; сервер атомарно предотвращает повторный расход. Новая намеренная генерация получает новый ID. |
| QA-04 | P1 | Текст отправляется только через sendData; имитация запуска из меню отклоняет вызов | Поддерживаемый Telegram transport / подтверждаемый сервером API, без обхода HMAC, привязки sender и проверок баланса. |
| QA-05 | P1 | openWebStudio передаёт только mode | Безопасно сохранять промпт, модель, количество и стартовый кадр через привязанный к владельцу черновик/одноразовый handoff. Не помещать промпты, фото, initData или токены авторизации в URL. Тест проверяет наличие opaque ID, полная проверка восстановления требует будущего API. |

QA-01/04/05 — проверки целевого контракта, а не утверждение, что достаточно добавить одно поле в текущий API. При согласовании иного корректного контракта адаптировать тесты, не ослабляя пользовательский результат.

## Что ещё необходимо проверять перед исправлениями

- Перезапуск во время принятой операции, серверная идемпотентность, возвраты и bonus/paid отдельно — с Денчиком и disposable PostgreSQL.
- Срок действия initData, подмена sender, отказ 401/403, просроченный токен, обе кнопки Telegram и резерв GitHub Pages.
- Каталог: поздний ответ, цена обновилась, модель исчезла, невалидные данные, загрузка без профиля.
- iOS/Android: экранная клавиатура, safe-area, прокрутка, изменение высоты, возврат из оплаты, офлайн/плохая сеть, производительность анимаций.
- Реальные Stars и выдача результата в чат: только в выделенном тестовом боте с согласованным бюджетом.

Перед изменениями production согласовать файлы с Денчиком. Не мержить и не деплоить эту QA-ветку автоматически. Существующий CI использует общую группу gptstudio-production, поэтому независимый прогон не должен блокировать её.

## Handoff update

The Mini App creates one latest owner-bound draft (15-minute TTL, replaces previous draft). Only a web session linked to the same Telegram identity can read it with CSRF validation. Reading is retryable without extending TTL. The locator is an opaque 128-bit ID in the URL fragment; no prompt, frame or credential in URLs. A frame is validated/downscaled with the existing image guard. Restoring never auto-starts a paid job. Expired, wrong-account and unavailable-model cases fail visibly. The GitHub Pages fallback requires reopening the main-domain Mini App for secure handoff.

## Graceful shutdown (not durable recovery)

Close HTTP ingress before draining accepted Mini App tasks; keep Bot and PostgreSQL open during a five-second completion window. Cancel remaining tasks and await cleanup before stopping the durable website workers and closing DB/session. Aiohttp shutdown timeout is two seconds. New submissions during shutdown receive 503 without a claim. Unexpected errors no longer promise a refund that has not been verified. This reduces planned-restart loss but does not guarantee completion under SIGKILL, long provider calls or machine failure. Production Compose stop grace was not changed; verify actual timeout before rollout. Durable Telegram-targeted jobs, provider reconciliation and delivery receipts require a separate migration/design; do not blindly replay a paid call or switch users to browser-only delivery.

## Durable intake foundation (migration 0020)

Additive schema on request_claims: atomic admission, owner-scoped fingerprint, one active intake per owner and 32 globally, 15-minute queued expiry. Payloads are cleared on start or expiry. Started jobs become uncertain on single-process startup recovery; they must never be blindly reissued. Terminal states retain the replay guard for the configured retention window. Finished means handler termination, not proven delivery or settlement. **Not wired into live HTTP submission or workers yet.** Future integration must preserve quote/consent checks, existing chat delivery and reservation/refund semantics; verify backup/role permissions, startup recovery, expiry notifications and provider reconciliation. No production migration or merge performed.
