"""Telegram Stars (XTR) top-up packages; credits always go to paid_credits."""
from dataclasses import dataclass

CURRENCY = "XTR"
PAYLOAD_PREFIX = "topup"


@dataclass(frozen=True)
class Package:
    key: str
    credits: int
    stars: int


PACKAGES = {p.key: p for p in (
    Package("p100", 100, 75),
    Package("p300", 300, 199),
    Package("p650", 650, 399),
    Package("p1400", 1400, 799),
    Package("p2800", 2800, 1499),
)}


def stars_label(package):
    return f"{package.credits:,}".replace(",", " ") + f" кредитов (CR) — {package.stars:,} ⭐".replace(",", " ")


def payload_for(user_id, package):
    return f"{PAYLOAD_PREFIX}:{package.key}:{user_id}"


def package_from_payload(payload, user_id):
    """Package for a payload issued to this very user, else None."""
    try:
        prefix, key, uid = payload.split(":")
        if prefix == PAYLOAD_PREFIX and int(uid) == user_id:
            return PACKAGES.get(key)
    except (AttributeError, ValueError):
        pass
    return None


def invoice_kwargs(user_id, package):
    """Arguments for Bot.send_invoice / Message.answer_invoice (Stars: empty provider token)."""
    from aiogram.types import LabeledPrice
    title = f"{package.credits} кредитов (CR) GPT Studio"
    return {
        "title": title,
        "description": f"Пополнение основного баланса: {package.credits} кредитов (CR). Не сгорают.",
        "payload": payload_for(user_id, package),
        "currency": CURRENCY,
        "provider_token": "",
        "prices": [LabeledPrice(label=title, amount=package.stars)],
    }


def payment_valid(payment, user_id):
    """Package matching a SuccessfulPayment/PreCheckoutQuery (currency, amount, owner) or None."""
    package = package_from_payload(payment.invoice_payload, user_id)
    if package and payment.currency == CURRENCY and payment.total_amount == package.stars:
        return package
    return None
