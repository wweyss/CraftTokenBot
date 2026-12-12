# Матрица тестирования, блокирующие проблемы и приоритетный план

## Тесты (по файлам)

| Файл | Тип | Покрытие | Ключевые тесты |
|---|---|---|---|
| tests/test_postgresql.py | IsolatedAsyncio | Высокое | test_registration_is_idempotent_under_concurrency, test_concurrent_debits_never_overdraw, test_balance_and_ledger_rollback_together, test_model_switch_requires_new_consent, test_history_preferences_and_user_isolation, test_global_and_per_user_quotas_under_concurrency, test_only_one_image_attempt_and_one_explicit_retry |
| tests/test_deploy_db.py | Unit | Среднее | test_allowed_targets, test_rejects_wrong_role_host_database_port_and_options |
| tests/test_claude_route.py | Unit | Среднее | test_default_preserves_cheap_route, test_paid_route_is_explicit_and_bounded |
| main.py (unittest discover) | Интеграция | Низкое | python -m unittest discover -s tests -v в CI |
| deploy/gptstudio-deploy.sh | Shell | — | bash -n, переменные, flock, backup, docker build check |
| ci-deploy.yml | GitHub Actions | — | Build, alembic upgrade, unit tests, docker build, deploy job |

**Недостающие тесты:**
- test_image_generator / test_getapi_response_format
- test_openrouter_quota_retry
- test_admin_add_audit_log
- test_double_spend_prevention
- test_proxy_leak

## Блокирующие проблемы (Blocking — перед коммерческим запуском)

1. **A-01 High** `/add` без аудита.
2. **A-03 Medium** `trust_env=True`.
3. **A-04 Medium** нет retry.
4. **A-05 Medium** лимиты расходуются при ошибках.
5. **A-06 High** глобальный advisory lock.
6. **A-08 Low/Medium** Dockerfile может содержать .env.
7. **A-09 Medium** скрипт деплоя требует секреты.
8. **A-15 Medium** порядок busy/trial.

## Приоритетный план исправлений

| № | Задача | ID | Этап | Срок |
|---|---|---|---|---|
| 1 | Убрать лишний UPDATE users в ensure_user | A-02 | Sprint 1 | 1 неделя |
| 2 | Добавить retry в generate/image_provider | A-04 | Sprint 1 | 1 неделя |
| 3 | Проверить лимиты ai_attempts/image_trial при ошибках | A-05 | Sprint 2 | 2 недели |
| 4 | Вынести env_value helper | A-11 | Sprint 2 | 1 неделя |
| 5 | Правильный DATABASE_URL + проверка ролей | A-09 | Sprint 2 | 1 неделя |
| 6 | Индекс ai_attempts(user_id, at) | A-07 | Sprint 2 | 1 неделя |
| 7 | admin /add: существующий user_id + лог | A-01 | Sprint 3 | 2 недели |
| 8 | IP-хост проверка в parse_result | A-17 | Sprint 3 | 1 неделю |
| 9 | Документация cutover (SQLite→Postgres) | A-18 | Sprint 3 | 2 недели |
|10 | Добавить unit-тесты для retry, admin, double-spend, proxy | A-04/A-05/A-01 | Sprint 3 | 2 недели |

## Рекомендации безопасности и биллинг

- Секреты: только в GH Secrets, никогда не в репозитории (.gitignore).
- Платежная система и реферальная система — на стадии проектирования, отложить до релиза.
- CT баланс демо-only, тестовые кредиты, нет интеграции с платежами.
- Telegram Mini App: safe_webapp_url фильтрует https без фрагментов; нужно валидировать payload.
- Xray/VLESS Reality конфигурация отсутствует в репозитории — проверить на серверах.

*Отчет создан 12.12.2026.*