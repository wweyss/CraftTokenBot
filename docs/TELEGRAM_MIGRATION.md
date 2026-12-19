# Переход на @GPTStudio_bot

Изменения шаблона не меняют рабочий сервер. Не копируйте шаблон поверх .env.

## Подготовка

- Отозвать раскрытый токен нового бота в BotFather. Хранить замену только в защищённом окружении. Не выводить токен в терминал, логи и чат.
- В BotFather для @GPTStudio_bot настроить Main Mini App и кнопку меню на https://gptstudioai.ru, сверить домен входа сайта и права в канале и группе поддержки.
- Проверить незавершённые задания и платежи старого бота. До переключения обеспечить обработку старых заказов и возвратов. Сохранить защищённую резервную копию рабочего .env и проверить наличие резервной копии БД.

## Переключение

В /opt/gptstudio/app/.env изменить BOT_TOKEN через защищённый редактор. Сверить следующие поля для схемы с поддержкой в самом боте. Если есть отдельная поддержка, сохранить её адреса.

```dotenv
BOT_USERNAME=GPTStudio_bot
MINI_APP_URL=https://gptstudioai.ru
MINIAPP_LINK=
SUPPORT_URL=https://t.me/GPTStudio_bot
LEGAL_SUPPORT_BOT=GPTStudio_bot
```

Для общей ленты частной группы задайте SUPPORT_GROUP_THREAD_ID= без значения. Ноль отключает доставку в группу из-за ошибки конфигурации. Для отдельной темы укажите её положительный ID. Сохраните отрицательный SUPPORT_GROUP_ID. Проверьте новое обращение через «Позвать оператора» и ответ из группы.

Пустой MINIAPP_LINK позволяет сайту собрать ссылку из BOT_USERNAME. Сохранить ключи веб-сессий, параметры БД и Redis. После разрешения на переключение применить конфигурацию только к сервису bot из /opt/gptstudio через docker compose up -d --no-deps --force-recreate --no-build bot при наличии проверенного локального образа.

Проверить идентичность бота внутри контейнера без вывода секретов. При ошибке остановить проверку и сверить конфигурацию.

```sh
docker compose exec -T bot python - <<'PY'
import asyncio
import os
from aiogram import Bot

async def check():
    async with Bot(token=os.environ["BOT_TOKEN"]) as bot:
        me = await bot.get_me()
        expected = "gptstudio_bot"
        if (me.username or "").lower() != expected or os.environ.get("BOT_USERNAME", "").lower() != expected:
            raise SystemExit("Bot identity mismatch")
        from bot_support import GroupConfig
        if GroupConfig.from_env().chat_id is None:
            raise SystemExit("Check SUPPORT_GROUP_ID and SUPPORT_GROUP_THREAD_ID")
        print("OK @GPTStudio_bot, support configuration parsed")

try:
    asyncio.run(check())
except Exception:
    raise SystemExit("Telegram verification failed") from None
PY
```

## Приёмка и откат

- С тестового аккаунта открыть /start нового бота и заново открыть Mini App. Сверить ID профиля, оба баланса, историю и открытие ранее созданного медиа. Не отключать проверку initData.
- Проверить вход с сайта, поддержку, приглашение из бота и сайта, доставку уведомления после /start. Убедиться, что повторный вход не начислил бонус повторно.
- Для Telegram-приглашений проверьте адрес https://t.me/GPTStudio_bot?start=ref_<ID>. Ранее отправленные ссылки на другого бота нужно заменить вручную. Проверьте открытие и скачивание старого результата, затем колокольчик и доставку в Telegram на новой задаче с включёнными уведомлениями.
- При расхождениях остановить новый сервис, восстановить сохранённую конфигурацию и пересоздать только bot, если старый бот доступен и безопасен. Если недоступен, оставить сервис остановленным до исправления. Не откатывать БД и не удалять тома.
