# Подтвержденные ошибки, потенциальные риски и архитектурные рекомендации

## Подтвержденные ошибки (по исходному коду)

1. **database.py:54 — лишний UPDATE users.**
   `ensure_user` выполняет `INSERT ... ON CONFLICT DO NOTHING RETURNING user_id`, а затем всегда `UPDATE users SET username=:name WHERE user_id=:uid`. При каждом сообщении (chat, catalog, profile и т.п., где вызывается `register()`) создается лишняя запись.

2. **database.py:66 — защита от отрицательного баланса корректна, но change_balance молча возвращает False при невалидном amount.** В `change_balance` (database.py:61) проверка `if not isinstance(amount, int) or isinstance(amount, bool) or amount == 0: return False` скрывает ошибки.

3. **database.py:141-151 (save_exchange) — сообщения сохраняются в транзакции; при ошибке ловится IntegrityError и откатывается.** Баланс и ledger в том же transaction; тест `test_balance_and_ledger_rollback_together` подтверждает.

4. **database.py:189-202 — квоты ai_attempts: total/personal/minute считаются корректно, но лимит потребляется до выполнения генерации.** Строка ai_attempts создается до вызова `generate()`, поэтому при AIError лимит расходуется.

5. **database.py:204-227 — image_trial singleton и image_retry защищены от дублирования через ON CONFLICT DO NOTHING; повтор только один при allow_retry=True.** Но при неудачном image_request лимит все равно расходуется (confirm в main.py:342-344).

6. **database.py:126-129 (_lock_preferences) — FOR UPDATE на preferences гарантирует сериализацию per-user операций; select_model сбрасывает ai_enabled=FALSE** (main.py / database.py:176), что требует повторного согласия — это дублирование consent, но корректно.

7. **migrations/versions/0001_postgresql.py:75-77 — downgrade запрещен (RuntimeError).** Это намеренно; откат требует backup.

8. **deploy_db.py:28-34 (checked_url) — строгая проверка URL: только host=db, port=5432, database=gptstudio, роль из списка.** Ок, но при изменении compose-сети сломается.

9. **deploy_db.py:37-85 (check) — проверяет identity (database, user, schema) и отсутствие привилегий, но не проверяет отсутствие доступа к другим схемам/tables.** Риск: роль gptstudio_app может иметь доступ к другим таблицам, если grants не ограничены.

10. **ai_provider.py:34-42 (model_id) — валидация модели строгая; но MODEL_ALIASES допускает gpt-4o, gemini, deepseek, хотя они не включены в routes()** (routes только primary/gpt/claude). Дублирование модели.

11. **ai_provider.py:121-134 — max_price логика:** для trial ceiling=0.05 (prompt/completion 0.05), для gpt trial: prompt 0.05, completion 0.10; для paid_claude: prompt 3, completion 15. Логика сложная, но подтверждена тестами.

12. **image_provider.py:58-87 (parse_result) — если хост URL — IP-адрес, возвращается ImageResult(url)** (логика неверна: IP-хост попадает в "доступный URL"). Также `payload.get("error")` без проверки типа payload — AttributeError при не-dict.

13. **mini_app.py:6-14 (safe_webapp_url) — разрешает любой https URL; не проверяет hostname на .local/.localhost и не блокирует фрагменты** (фрагмент проверяется: `not url.fragment`). Осталось: IP и локальные домены.

## Потенциальные риски

- **trust_env=True** в ai_provider.py:145 и image_provider.py:93: если на сервере установлены proxy-переменные, запросы к OpenRouter/GetAPI пойдут через прокси. Ключи в заголовке Authorization могут попасть в сторонний прокси.
- **Per-request ClientSession**: каждый вызов generate()/generate_image() создает новую сессию — пул соединений отсутствует, нагрузка на DNS/TLS.
- **Глобальный advisory lock** (database.py:192) — узкое место при росте числа пользователей/процессов.
- **Несколько ботов**: код предупреждает, что простой isolation в процессе; при двух экземплярах бота квоты/глобалы не синхронизированы (кроме advisory lock и DB unique constraints).
- **Ранжированные ограничения:** minute >= 15 лимит на минуту для всех пользователей (не per-user), при этом personal_limit per user.

## Архитектурные рекомендации (до коммерческого биллинга)

1. **Extract config/DI:** централизовать чтение env в модуль config.py (с валидацией схемы). Сейчас конфигурация разбросана по main.py, ai_provider.py, image_provider.py, mini_app.py.
2. **Repository layer:** все SQL разбросаны по database.py как методы; для биллинга потребуется отдельный модуль финансов (планы, подписки, проводы, ledger immutable).
3. **Обработка повторных запросов (idempotency):** для платежей нужны idempotency keys, чтобы избежать двойного списания.
4. **Бэкапы:** deploy-скрипт делает pg_dump до миграции; нужно также автоматическое резервное копирование (cron) и восстановление вне деплоя.
5. **Миграции:** каждую миграцию тестировать на staging; мигратор использует отдельную роль; приложение получает только необходимые privileges (проверяется deploy_db.check app_permissions).
6. **Логирование:** добавить структурированное логирование (structlog/logging) без секретов; текущий logging.basicConfig(INFO) недостаточен.
7. **Тесты:** unit-тесты для всех провайдеров (mock aiohttp), интеграционные с disposable PostgreSQL; нагрузочное тестирование (см. план).

## Итоги

- Код корректно защищает от двойного начисления CT при текущих демо-сценариях: balance/ledger атомарны в одной транзакции, ensure_user идемпотентен, image_trial singleton, ai_attempt лимиты.
- Основные риски: отсутствие retry, расходование лимитов при ошибках, trust_env, глобальный advisory lock, admin /add без аудита.
- Блокирующие: A-01, A-03, A-04, A-05, A-06 (A-08 частично).