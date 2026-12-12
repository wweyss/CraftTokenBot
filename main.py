"""GPT Studio: AI navigation, credit balances and Telegram Stars top-ups."""
import asyncio
import contextvars
import logging
import os
import secrets
import time

from aiogram import Bot, Dispatcher, F, Router, types
from aiogram.filters import Command, CommandStart
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import SimpleEventIsolation

from database import Database
from ai_provider import AIConfig, AIError, IMAGE_PRICE_CT, MODEL_NAMES, generate_image, generate_with_usage
from cbr_rate import get_usd_rub
from mini_app import build_profile_url, credits, credits_text, parse_payload, verify_webapp_sender
from payments import PACKAGES, invoice_kwargs, payment_valid, stars_label
from pricing import actual_api_usd, text_price

logging.basicConfig(level=logging.INFO)
router = Router()
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")
db: Database
ai_config = None
image_drafts = {}
preview_drafts = {}
busy = set()
profiles = {}  # user_id -> data embedded in the signed Mini App URL
current_uid = contextvars.ContextVar("current_uid", default=None)

CHAT = "💬 AI-диалоги"
STUDIO = "🎨 AI-студия"
HISTORY = "🗂 Моя история"
WALLET = "💎 Мой баланс"
HELP = "🛟 Помощь"
CATALOG = "🧠 Каталог моделей"
PROFILE = "👤 Мой профиль"
HOME = "🏠 Главное меню"
MODES = {"fast": "⚡ Быстрый", "creative": "✨ Творческий"}


def keyboard(*rows):
    return types.ReplyKeyboardMarkup(
        keyboard=[[types.KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
    )


def menu():
    markup = keyboard((CHAT, STUDIO), (CATALOG, HISTORY), (PROFILE, WALLET), (HELP,))
    uid = current_uid.get()
    app_url = build_profile_url(os.getenv("MINI_APP_URL", ""), profiles.get(uid, {}), os.getenv("BOT_TOKEN", ""))
    if app_url:
        markup.keyboard.insert(0, [types.KeyboardButton(text="🚀 Открыть GPT Studio", web_app=types.WebAppInfo(url=app_url))])
    return markup


def available_routes(user_id):
    return ai_config.routes() if ai_config else {}


def model_name(config):
    return MODEL_NAMES.get(config.model.split(":", 1)[0], config.model)


async def chat_buttons(mode, user_id):
    routes = available_routes(user_id)
    slot = await db.model_slot(user_id)
    rows = [[types.InlineKeyboardButton(text=("✓ " if slot == key else "") + model_name(config), callback_data=f"model:{key}")] for key, config in routes.items()]
    return types.InlineKeyboardMarkup(inline_keyboard=rows + [
        [types.InlineKeyboardButton(text=("✓ " if mode == key else "") + label, callback_data=f"mode:{key}") for key, label in MODES.items()],
        [types.InlineKeyboardButton(text="➕ Новый диалог", callback_data="dialog:new")],
    ])


def remember_profile(user, row):
    """Cache what the Mini App shows; menu() embeds it (signed) into the WebAppInfo URL."""
    routes = available_routes(user.id)
    profiles[user.id] = {
        "id": user.id,
        "name": (user.full_name or "")[:64],
        "username": user.username or "",
        "balance": row["balance"],
        "paid_credits": row["paid_credits"],
        "bonus_credits": row["bonus_credits"],
        "packages": [{"key": p.key, "credits": p.credits, "stars": p.stars} for p in PACKAGES.values()],
        "model_slots": {**{key: {"name": model_name(c), "price": c.price(), "paid_only": c.paid_only()} for key, c in routes.items()}, **({"image": {"name": MODEL_NAMES.get(ai_config.image_model, ai_config.image_model), "price": IMAGE_PRICE_CT, "paid_only": True}} if ai_config else {})},
        "tariffs": {"image": IMAGE_PRICE_CT, **{key: c.price() for key, c in routes.items()}},
        "models": [model_name(c) for c in routes.values()] + ([MODEL_NAMES.get(ai_config.image_model, ai_config.image_model)] if ai_config else []),
    }


async def register(user):
    await db.ensure_user(user.id, user.username)
    row = await db.balances(user.id)
    current_uid.set(user.id)
    remember_profile(user, row)
    return row["balance"]


async def refresh_balance(uid):
    """Refresh the balance cached for the Mini App button; returns the balances row."""
    row = await db.balances(uid)
    if row and uid in profiles:
        profiles[uid].update({key: row[key] for key in ("balance", "paid_credits", "bonus_credits")})
    return row


def top_up_button():
    return types.InlineKeyboardMarkup(inline_keyboard=[[types.InlineKeyboardButton(text="💳 Пополнить баланс", callback_data="topup:menu")]])


def top_up_message(needed):
    return (f"Недостаточно кредитов на основном балансе 🪙. Для этой функции (Claude Sonnet, фото, видео) нужно {credits_text(needed)} "
            "из купленных кредитов — бонусные не подходят. Пополни основной баланс или выбери другую модель.")


async def navigate(uid, section):
    await db.set_section(uid, section)
    image_drafts.pop(uid, None)
    preview_drafts.pop(uid, None)


async def welcome(message):
    image_drafts.pop(message.from_user.id, None)
    preview_drafts.pop(message.from_user.id, None)
    balance = await register(message.from_user)
    await navigate(message.from_user.id, "home")
    await message.answer(
        f"⚡ GPT STUDIO\n\nОдна платформа для идей, диалогов и творчества.\n\n"
        f"💎 Твой баланс: {credits_text(balance)}\n"
        "\n💬 Диалоги — общение с AI\n🎨 Студия — творческие инструменты\n🧠 Каталог — модели и их возможности\n👤 Профиль — твоя история и баланс\n\n"
        + ("AI подключён: просто напиши сообщение в 💬 AI-диалогах.\n" if ai_config else "AI временно недоступен.\n")
        + "Кредиты 🪙 — внутренняя валюта. Пополнение через Telegram Stars: /balance.",
        reply_markup=menu(),
    )


@router.message(CommandStart())
@router.message(Command("menu"))
@router.message(F.text == HOME)
async def start(message: types.Message):
    await welcome(message)


@router.message(F.text == CHAT)
async def chat(message: types.Message):
    await register(message.from_user)
    user_id = message.from_user.id
    await navigate(user_id, "chat")
    mode = await db.mode(user_id)
    routes = available_routes(user_id)
    selected = routes.get(await db.model_slot(user_id))
    await message.answer(
        f"💬 AI-диалоги\nРежим: {MODES[mode]}\n\n"
        + (f"Модель: {model_name(selected)}\nСтоимость запроса: {credits_text(selected.price())}." if selected else "Выбери модель." if routes else "AI временно недоступен."),
        reply_markup=await chat_buttons(mode, user_id),
    )


async def catalog_card(uid, category):
    routes = available_routes(uid)
    if category == "text":
        lines = ["🧠 Каталог · Текст\n"] + [f"{model_name(c)} — {credits_text(c.price())} за запрос." for c in routes.values()] if routes else ["🧠 Каталог · Текст\n", "AI временно недоступен."]
        lines.append("\nВ разделе AI-диалоги можно выбрать модель.")
    elif category == "image":
        lines = ["🧠 Каталог · Изображения\n", f"{MODEL_NAMES.get(ai_config.image_model, ai_config.image_model) if ai_config else 'Генерация'} — {credits_text(IMAGE_PRICE_CT)} за изображение." + ("" if ai_config else " Временно недоступно."), "Редактирование фото — разработка.", "\nОткрой AI-студию, чтобы создать изображение."]
    else:
        lines = ["🧠 Каталог · Видео и музыка\n", "Видео — в планах.", "Музыка — в планах.", "\nРеальная генерация ещё не подключена."]
    return "\n\n".join(lines)


def catalog_buttons(category):
    return types.InlineKeyboardMarkup(inline_keyboard=[
        [types.InlineKeyboardButton(text=("✓ " if category == key else "") + label, callback_data=f"catalog:{key}") for key, label in (("text", "Текст"), ("image", "Фото"), ("media", "Видео / музыка"))],
    ])


@router.message(F.text == CATALOG)
@router.message(Command("models"))
async def catalog(message: types.Message):
    await register(message.from_user)
    uid = message.from_user.id
    await navigate(uid, "catalog")
    await message.answer(await catalog_card(uid, "text"), reply_markup=catalog_buttons("text"))


@router.callback_query(F.data.in_({"catalog:text", "catalog:image", "catalog:media"}))
async def catalog_tab(callback: types.CallbackQuery):
    await register(callback.from_user)
    category = callback.data.split(":")[1]
    await navigate(callback.from_user.id, "catalog")
    text = await catalog_card(callback.from_user.id, category)
    buttons = catalog_buttons(category)
    await callback.answer()
    if callback.message.text != text or callback.message.reply_markup != buttons:
        await callback.message.edit_text(text, reply_markup=buttons)


@router.message(F.text == PROFILE)
@router.message(Command("profile"))
async def profile(message: types.Message):
    user = message.from_user
    balance = await register(user)
    await navigate(user.id, "profile")
    stats = await db.profile_stats(user.id)
    selected = available_routes(user.id).get(await db.model_slot(user.id))
    await message.answer(
        f"👤 Профиль GPT Studio\n\n{user.full_name}\nID: {user.id}\n\n💎 Баланс: {credits_text(balance)}\n💬 Диалогов: {stats['dialogs']}\n🗂 Сохранённых запросов: {stats['requests']}\n\n"
        + (f"Модель: {model_name(selected)}\n" if selected else "Модель: не выбрана\n")
        + "\nКредиты 🪙 — внутренняя валюта бота. Пополнение через Telegram Stars: /balance.",
        reply_markup=menu(),
    )


@router.callback_query(F.data.in_({"mode:fast", "mode:creative"}))
async def select_mode(callback: types.CallbackQuery):
    await register(callback.from_user)
    await navigate(callback.from_user.id, "chat")
    mode = callback.data.split(":")[1]
    await db.set_mode(callback.from_user.id, mode)
    await callback.answer(f"Выбран {MODES[mode]}")
    buttons = await chat_buttons(mode, callback.from_user.id)
    if callback.message.reply_markup != buttons:
        await callback.message.edit_reply_markup(reply_markup=buttons)


@router.callback_query(F.data.in_({"model:primary", "model:gpt", "model:claude"}))
async def select_model(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    await register(callback.from_user)
    slot = callback.data.split(":")[1]
    config = available_routes(user_id).get(slot)
    if not config or user_id in busy:
        await callback.answer("Модель недоступна или выполняется запрос.", show_alert=True)
        return
    await navigate(user_id, "chat")
    changed = await db.select_model(user_id, slot)
    await callback.answer(f"Выбрана {model_name(config)}")
    if not changed:
        return
    await callback.message.edit_text(
        f"💬 AI-диалоги\nМодель: {model_name(config)}\nРежим: {MODES[await db.mode(user_id)]}\n\n"
        + f"Новый диалог. Стоимость запроса: {credits_text(config.price())}. Отправь сообщение.",
        reply_markup=await chat_buttons(await db.mode(user_id), user_id),
    )


@router.callback_query(F.data == "dialog:new")
async def new_dialog(callback: types.CallbackQuery):
    await register(callback.from_user)
    if callback.from_user.id in busy:
        await callback.answer("Дождись завершения запроса.", show_alert=True)
        return
    await navigate(callback.from_user.id, "chat")
    await db.new_dialog(callback.from_user.id)
    await callback.answer("Новый диалог создан")
    await callback.message.answer("Новый диалог. Отправь сообщение.", reply_markup=menu())


@router.message(F.text == STUDIO)
async def studio(message: types.Message):
    await register(message.from_user)
    uid = message.from_user.id
    await navigate(uid, "studio")
    await message.answer(
        "🎨 GPT STUDIO · ТВОРЧЕСТВО\n\nСоздавай, экспериментируй, собирай свои идеи.\n\n"
        + (f"Генерация изображений: {credits_text(IMAGE_PRICE_CT)} за картинку.\n" if ai_config else "Генерация временно недоступна.\n")
        + "Выбери инструмент:",
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[
            [types.InlineKeyboardButton(text="🖼 Создать изображение", callback_data="studio:draw")],
            [types.InlineKeyboardButton(text="🪄 Редактировать фото", callback_data="studio:edit")],
            [types.InlineKeyboardButton(text="🎬 Видео", callback_data="studio:video"), types.InlineKeyboardButton(text="🎵 Музыка", callback_data="studio:music")],
        ]),
    )


@router.callback_query(F.data.in_({"studio:draw", "studio:edit", "studio:video", "studio:music"}))
async def studio_tool(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await register(callback.from_user)
    key = callback.data.split(":")[1]
    await navigate(uid, "studio")
    await callback.answer()
    if key == "draw":
        await callback.message.answer("🖼 Создание изображения\n\nПросто напиши идею одним сообщением.\nНапример: Город будущего на берегу моря\n\nЗатем выбери формат. Описание будет передано внешнему поставщику модели.", reply_markup=menu())
    else:
        name = {"edit": "Редактирование фото", "video": "Генерация видео", "music": "Создание музыки"}[key]
        await callback.message.answer(f"{name}\n\nЭтот инструмент в разработке. Файлы и запросы пока не отправляются внешним сервисам.", reply_markup=menu())


@router.message(Command("preview"))
@router.message(Command("image"))
async def preview_prompt(message: types.Message):
    parts = (message.text or "").split(maxsplit=1)
    await preview_text(message, parts[1] if len(parts) == 2 else "")


async def preview_text(message: types.Message, prompt: str):
    uid = message.from_user.id
    await register(message.from_user)
    await navigate(uid, "studio")
    prompt = prompt.strip()
    if not 1 <= len(prompt) <= 1000:
        await message.answer("Напиши /image и описание из 1–1000 символов одним сообщением.")
        return
    if not ai_config:
        await message.answer("Генерация изображений временно недоступна.", reply_markup=menu())
        return
    nonce = secrets.token_hex(8)
    preview_drafts[uid] = (nonce, prompt, time.monotonic() + 300)
    await message.answer(
        f"🖼 Создание изображения · {credits_text(IMAGE_PRICE_CT)}\n\nВыбери формат. Текст описания будет передан внешнему поставщику модели. "
        "Если сервис вернёт ошибку, кредиты 🪙 вернутся.",
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[[
            types.InlineKeyboardButton(text=label, callback_data=f"preview:{key}:{nonce}") for key, label in (("square", "1:1"), ("wide", "16:9"), ("tall", "9:16"))
        ]] + [[types.InlineKeyboardButton(text="Отмена", callback_data=f"preview:cancel:{nonce}")]]))


async def run_image(message: types.Message, uid: int, prompt: str, ratio: str):
    """Charge credits, generate through OpenRouter, refund on any failure."""
    if not ai_config:
        await message.answer("Генерация изображений временно недоступна.", reply_markup=menu())
        return
    if uid in busy:
        await message.answer("Подожди, предыдущий запрос ещё выполняется.")
        return
    busy.add(uid)  # no await since the check: concurrent taps cannot double-charge
    reservation = None
    try:
        reservation = await db.reserve_credits(uid, IMAGE_PRICE_CT, "Генерация изображения", paid_only=True)
        if reservation is None:
            await message.answer(top_up_message(IMAGE_PRICE_CT), reply_markup=top_up_button())
            return
        await message.answer("⏳ Создаю изображение…")
        result = await generate_image(ai_config, prompt, ratio)
        await message.answer_photo(photo=types.BufferedInputFile(result.data, filename=result.filename),
                                   caption=f"🎨 {prompt[:200]}", reply_markup=menu())
        done, reservation = reservation, None  # delivered: capture the flat price
        await db.capture_credits(uid, done, IMAGE_PRICE_CT, "Генерация изображения", model=ai_config.image_model, paid_only=True)
        await refresh_balance(uid)
    except AIError as error:
        await message.answer(str(error) + " Кредиты 🪙 возвращены.", reply_markup=menu())
    except TelegramAPIError:
        await message.answer("Не удалось доставить картинку. Кредиты 🪙 возвращены.", reply_markup=menu())
    finally:
        if reservation is not None:
            await db.refund_credits(uid, reservation, "Возврат: ошибка генерации изображения")
            await refresh_balance(uid)
        busy.discard(uid)


@router.callback_query(F.data.startswith("preview:"))
async def preview_format(callback: types.CallbackQuery):
    uid = callback.from_user.id
    draft = preview_drafts.get(uid)
    parts = callback.data.split(":")
    ratios = {"square": "1:1", "wide": "16:9", "tall": "9:16"}
    if len(parts) != 3 or not draft or draft[0] != parts[2] or time.monotonic() > draft[2]:
        await callback.answer("Запрос устарел. Открой AI-студию.", show_alert=True)
        return
    if parts[1] not in {*ratios, "cancel"}:
        await callback.answer("Кнопка недоступна.", show_alert=True)
        return
    preview_drafts.pop(uid, None)
    await callback.answer()
    if parts[1] == "cancel":
        await callback.message.edit_text("Генерация отменена. Запрос не отправлен.")
        return
    await callback.message.edit_text(f"Формат: {ratios[parts[1]]}. Запрос отправлен.")
    await run_image(callback.message, uid, draft[1], ratios[parts[1]])


@router.message(F.text == WALLET)
@router.message(Command("balance"))
async def wallet(message: types.Message):
    balance = await register(message.from_user)
    await navigate(message.from_user.id, "wallet")
    entries = await db.ledger(message.from_user.id)
    split = await db.balances(message.from_user.id)
    operations = "\n".join(f"{credits_text(r['amount'], sign=True)} — {r['reason']}" for r in entries)
    await message.answer(
        f"💎 Мой баланс\n\nДоступно: {credits_text(balance)}\n"
        f"Основные: {credits_text(split['paid_credits'])} · Бонусные: {credits_text(split['bonus_credits'])}\n"
        f"Бонусные кредиты не тратятся на Claude Sonnet, фото и видео.\nTelegram ID: {message.from_user.id}\n\n"
        "Последние операции:\n" + (operations or "Нет новых операций."),
        reply_markup=top_up_button(),
    )


@router.callback_query(F.data == "topup:menu")
async def topup_menu(callback: types.CallbackQuery):
    await register(callback.from_user)
    await callback.answer()
    await callback.message.answer(
        "💳 Пополнение основного баланса через Telegram Stars ⭐\nКупленные кредиты не сгорают и подходят для Claude Sonnet и фото.",
        reply_markup=types.InlineKeyboardMarkup(inline_keyboard=[
            [types.InlineKeyboardButton(text=stars_label(p), callback_data=f"topup:buy:{p.key}")] for p in PACKAGES.values()
        ]))


@router.callback_query(F.data.startswith("topup:buy:"))
async def topup_buy(callback: types.CallbackQuery):
    package = PACKAGES.get(callback.data.split(":")[2])
    if package is None:
        await callback.answer("Пакет недоступен.", show_alert=True)
        return
    await register(callback.from_user)
    await callback.answer()
    await callback.message.answer_invoice(**invoice_kwargs(callback.from_user.id, package))


@router.pre_checkout_query()
async def pre_checkout(query: types.PreCheckoutQuery):
    if payment_valid(query, query.from_user.id):
        await query.answer(ok=True)
    else:
        await query.answer(ok=False, error_message="Счёт устарел. Открой «Мой баланс» и выбери пакет снова.")


@router.message(F.successful_payment)
async def successful_payment(message: types.Message):
    payment = message.successful_payment
    uid = message.from_user.id
    package = payment_valid(payment, uid)
    if package is None:
        logging.getLogger(__name__).error("unrecognized payment %s from %s", payment.telegram_payment_charge_id, uid)
        await message.answer("Платёж получен, но не распознан. Напиши в поддержку и укажи ID платежа: "
                             + payment.telegram_payment_charge_id)
        return
    await register(message.from_user)
    fresh = await db.credit_stars_payment(uid, package.credits, package.stars, payment.telegram_payment_charge_id)
    row = await refresh_balance(uid)
    if not fresh:
        return  # Telegram redelivered the same payment: already credited, stay silent
    await message.answer(
        f"✅ Оплата получена: {package.stars} ⭐\nЗачислено на основной баланс: {credits_text(package.credits)}\n"
        f"💎 Баланс: {credits_text(row['balance'])} (основные: {row['paid_credits']}, бонусные: {row['bonus_credits']})\n"
        f"ID платежа: {payment.telegram_payment_charge_id}", reply_markup=menu())


@router.message(F.text == HISTORY)
async def history(message: types.Message):
    await register(message.from_user)
    await navigate(message.from_user.id, "history")
    prompts = await db.recent_prompts(message.from_user.id)
    lines = [f"• {r['content'][:180]}" for r in prompts]
    await message.answer(
        "🗂 Последние запросы\n\n" + ("\n".join(lines) if lines else "Пока пусто.") +
        "\n\nУдалить историю: /clear_history", reply_markup=menu(),
    )


@router.message(Command("clear_history"))
async def clear_history(message: types.Message):
    await register(message.from_user)
    await message.answer("Удалить все сохранённые тексты твоих диалогов?", reply_markup=types.InlineKeyboardMarkup(
        inline_keyboard=[[types.InlineKeyboardButton(text="Удалить", callback_data="history:delete"),
                          types.InlineKeyboardButton(text="Отмена", callback_data="history:cancel")]]
    ))


@router.callback_query(F.data.in_({"history:delete", "history:cancel"}))
async def confirm_clear(callback: types.CallbackQuery):
    await register(callback.from_user)
    if callback.data == "history:delete":
        if callback.from_user.id in busy:
            await callback.answer("Дождись завершения запроса.", show_alert=True)
            return
        await db.clear_history(callback.from_user.id)
        text = "История удалена. Баланс не изменён."
    else:
        text = "Удаление отменено."
    await callback.answer()
    await callback.message.edit_text(text)


@router.message(F.text == HELP)
@router.message(Command("help"))
async def help_message(message: types.Message):
    await register(message.from_user)
    await navigate(message.from_user.id, "help")
    contact = os.getenv("SUPPORT_CONTACT", "").strip()
    await message.answer(
        "🛟 Помощь\n\n/menu — главное меню\n/balance — баланс\n"
        "/clear_history — удалить историю из базы бота\n\n"
        "/models — каталог\n/profile — профиль\n/image — создать изображение\n"
        "Запросы сохраняются в базе. Текст и контекст передаются внешнему поставщику модели через OpenRouter. Не отправляй пароли и личные данные. "
        "Удаление в боте не удаляет сообщения из Telegram.\n" +
        (f"Поддержка: {contact}" if contact else "Контакт поддержки ещё не настроен."),
        reply_markup=menu(),
    )


@router.message(Command("add"))
async def admin_add(message: types.Message):
    admin_ids = {x.strip() for x in os.getenv("ADMIN_IDS", os.getenv("ADMIN_ID", "")).split(",")}
    if str(message.from_user.id) not in admin_ids:
        await message.answer("Команда недоступна.")
        return
    try:
        _, raw_id, raw_amount = message.text.split()
        user_id, amount = int(raw_id), int(raw_amount)
        if not (0 < user_id < 2**63 and 0 < amount <= 1_000_000):
            raise ValueError
    except ValueError:
        await message.answer("Формат: /add ID КОЛИЧЕСТВО (1–1000000).")
        return
    # change_balance only touches existing wallets and writes the ledger row atomically.
    if await db.admin_credit(message.from_user.id, user_id, amount):
        logging.getLogger(__name__).info("admin %s credited %s credits to %s", message.from_user.id, amount, user_id)
        await message.answer(f"Начислено {credits_text(amount)} пользователю {user_id}.")
    else:
        await message.answer("Пользователь не найден.")


@router.message(F.text.startswith("/"))
async def unknown_command(message: types.Message):
    await message.answer("Неизвестная команда. Используй /menu.")


@router.message(F.web_app_data)
async def mini_app_data(message: types.Message):
    """Accept signed Mini App actions. Never trust client-side balance or prices: credits are charged server-side."""
    try:
        payload = parse_payload(message.web_app_data.data)
        # The router accepts private-chat updates only; bind either signed credential
        # to Telegram's authenticated sender. Never authorize from display balances.
        verify_webapp_sender(payload, message.from_user.id, os.getenv("BOT_TOKEN", ""))
        action = payload["action"]
        if action == "open_chat":
            await chat(message)
            return
        if action == "open_profile":
            await profile(message)
            return
        if action == "topup":
            package = PACKAGES[payload["package"]]
            await register(message.from_user)
            await message.answer_invoice(**invoice_kwargs(message.from_user.id, package))
            return
        if action == "preview":
            prompt, ratio = payload["prompt"], payload["ratio"]
            await register(message.from_user)
            await navigate(message.from_user.id, "studio")
            await run_image(message, message.from_user.id, prompt, ratio)
            return
    except (ValueError, TypeError, UnicodeError):
        pass
    await message.answer("Данные приложения не приняты. Открой GPT Studio снова.", reply_markup=menu())


@router.message(F.text)
async def chat_message(message: types.Message):
    await register(message.from_user)
    user_id = message.from_user.id
    section = await db.section(user_id)
    if section == "studio":
        await preview_text(message, message.text)
        return
    if section != "chat":
        await message.answer("Выбери 💬 AI-диалоги для общения или 🎨 AI-студию для творчества.", reply_markup=menu())
        return
    if len(message.text) > 3000:
        await message.answer("Отправь не более 3000 символов.")
        return
    mode = await db.mode(user_id)
    config = available_routes(user_id).get(await db.model_slot(user_id))
    if not config:
        await message.answer("AI временно недоступен. Попробуй позже.", reply_markup=menu())
        return
    if user_id in busy:
        await message.answer("Подожди, предыдущий запрос ещё выполняется.")
        return
    # Mark busy before the first await so parallel messages cannot both charge.
    busy.add(user_id)
    paid_only = config.paid_only()
    minimum = config.price()
    reservation = None
    try:
        # Reserve -> API -> Capture / Refund
        reservation = await db.reserve_credits(user_id, minimum, f"AI-запрос · {model_name(config)}", paid_only=paid_only)
        if reservation is None:
            if paid_only:
                await message.answer(top_up_message(minimum), reply_markup=top_up_button())
            else:
                await message.answer(f"Недостаточно кредитов 🪙. Нужно {credits_text(minimum)}, проверь /balance.", reply_markup=menu())
            return
        await message.answer(f"⏳ {model_name(config)} готовит ответ…")
        context = await db.ai_context(user_id)
        result = await generate_with_usage(config, mode, context, message.text)
        api_usd = actual_api_usd(config.model, result.usage)
        final = text_price(api_usd, await get_usd_rub(), config.category())
        wallet_row = await db.balances(user_id)
        spare = wallet_row["paid_credits"] if paid_only else wallet_row["balance"]
        final = min(final, reservation.total + spare)  # shortfall beyond the balance is absorbed
        balance_after = wallet_row["balance"] + reservation.total - final
        word = credits(final)[1]
        bal_word = credits(balance_after)[1]
        footer = f"\n\n🪙 Списано: {final} {word} • Баланс: {balance_after} {bal_word}"
        answer = result.text
        # Telegram's 4096-unit message limit; split conservatively for emoji.
        chunks = [answer[i:i+1800] for i in range(0, len(answer), 1800)]
        chunks[-1] += footer
        for chunk in chunks:
            await message.answer(chunk, reply_markup=menu())
        done, reservation = reservation, None  # answer delivered: capture the exact price
        await db.capture_credits(user_id, done, final, f"AI-запрос · {model_name(config)}",
                                 api_usd=api_usd, model=config.model, paid_only=paid_only)
        await refresh_balance(user_id)
        await db.save_exchange(user_id, message.text, answer, kind="ai")
    except AIError as error:
        await message.answer(str(error) + " Кредиты 🪙 возвращены.", reply_markup=menu())
    except TelegramAPIError:
        logging.getLogger(__name__).warning("answer delivery failed; reservation refunded")
    finally:
        if reservation is not None:
            await db.refund_credits(user_id, reservation, "Возврат: ошибка AI-запроса")
            await refresh_balance(user_id)
        busy.discard(user_id)


@router.message()
async def other_media(message: types.Message):
    await message.answer("Сейчас принимается только текст.", reply_markup=menu())


@router.callback_query()
async def old_button(callback: types.CallbackQuery):
    await callback.answer("Кнопка устарела. Открой /menu.", show_alert=True)


async def main():
    global db, ai_config
    ai_config = AIConfig.from_env()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Set BOT_TOKEN in the environment")
    db = Database()
    try:
        await db.init()
        # One in-process handler per user/chat; PostgreSQL protects shared quotas/balances.
        dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
        dispatcher.include_router(router)
        async with Bot(token=token) as bot:
            await dispatcher.start_polling(bot)
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
