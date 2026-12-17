"""Telegram Stars (XTR) top-up packages; credits always go to paid_credits."""
from dataclasses import dataclass

CURRENCY = "XTR"
PAYLOAD_PREFIX = "topup"


@dataclass(frozen=True)
class Package:
    key: str
    credits: int
    stars: int
    rub: int = 0   # display price in RUB (10 credits = 1 RUB); Stars are what is actually charged


# Tokenomics V2.1: 10 credits = 1 RUB; 1 Star ~ 1.20 RUB net, so the Stars price is a little below the RUB price.
PACKAGES = {p.key: p for p in (
    Package("p1000", 1000, 85, 100),
    Package("p2600", 2600, 210, 250),
    Package("p5300", 5300, 420, 500),
    Package("p11000", 11000, 840, 1000),
    Package("p28500", 28500, 2090, 2500),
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


INTENT_PREFIX = "pi"


def intent_payload(intent_id):
    """Payload of an invoice whose terms are frozen in a payment intent (<= 128 bytes)."""
    return f"{INTENT_PREFIX}:{intent_id}"


def intent_id_from_payload(payload):
    """UUID string of a payment intent payload, else None (legacy `topup:<key>:<uid>` payloads keep working)."""
    import uuid
    try:
        prefix, value = payload.split(":")
        if prefix == INTENT_PREFIX:
            return str(uuid.UUID(value))
    except (AttributeError, ValueError):
        pass
    return None


def intent_matches(intent, payment, user_id):
    """True only if the intent belongs to this user and still says exactly what the payment pays (frozen terms)."""
    return bool(intent and intent["user_id"] == user_id and intent["provider"] == "telegram_stars"
                and intent["currency"] == payment.currency == CURRENCY and intent["amount_minor"] == payment.total_amount
                and intent["status"] in ("created", "pending", "paid"))


def invoice_kwargs(user_id, package, payload=None):
    """Arguments for Bot.send_invoice / Message.answer_invoice (Stars: empty provider token)."""
    from aiogram.types import LabeledPrice
    title = f"{package.credits} кредитов (CR) GPT Studio"
    return {
        "title": title,
        "description": f"Пополнение основного баланса: {package.credits} кредитов (CR). Не сгорают.",
        "payload": payload or payload_for(user_id, package),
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
