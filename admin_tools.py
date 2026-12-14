"""Closed admin diagnostics (Telegram, ADMIN_IDS only, checked by the caller). Read-only views + one manual resolver.
Every call is journaled in admin_audit_log BEFORE any data is shown. Output never contains prompts or provider secrets."""
import uuid

VIEWS = ("reservations", "jobs", "errors", "mismatch", "spend")
USAGE = ("/diag reservations — открытые резервы\n/diag jobs — зависшие задачи\n/diag errors — сбои capture/refund, сверка\n"
         "/diag mismatch — расхождения wallets и ledger\n/diag spend [дней] — расходы по моделям\n"
         "/resolve JOB_ID refund|capture [заметка] — ручной разбор задачи на сверке")


def _short(value, n=8):
    return str(value)[:n]


def _fmt_time(value):
    try:
        return f"{value:%d.%m %H:%M}"
    except (TypeError, ValueError):
        return "—"


def format_view(view, rows):
    if not rows:
        return "Пусто."
    lines = []
    for r in rows:
        if view == "reservations":
            lines.append(f"#{r['id']} user {r['user_id']} · {r['credits']} CR · {_fmt_time(r['created_at'])} · "
                         + ("задача" if r["has_job"] else "без задачи (вернётся автоматически)"))
        elif view in ("jobs", "errors"):
            lines.append(f"{_short(r['id'])} user {r['user_id']} · {r['status']} · {_fmt_time(r['created_at'])}"
                         + (f" · {str(r['error'])[:60]}" if r.get("error") else ""))
        elif view == "mismatch":
            lines.append(f"user {r['user_id']} · balance {r['balance']} · paid+bonus {r['parts']} · ledger {r['ledger_sum']}")
        elif view == "spend":
            lines.append(f"{r['model']} · {r['ops']} оп. · {r['credits']} CR · ${float(r['api_usd']):.4f}"
                         + (f" (оценка ${float(r['api_usd_est']):.4f})" if r["api_usd_est"] else ""))
    return "\n".join(lines)[:3800]


async def run_view(db, admin_id, view, days=7):
    """Journal, then fetch. Returns the text to send."""
    if view not in VIEWS:
        return USAGE
    await db.audit(admin_id, f"diag:{view}", None, {"days": days} if view == "spend" else {})
    if view == "reservations":
        rows = await db.admin_open_reservations()
    elif view == "jobs":
        rows = await db.admin_stuck_jobs()
    elif view == "errors":
        rows = await db.admin_settlement_errors()
    elif view == "mismatch":
        rows = await db.admin_wallet_ledger_mismatches()
    else:
        rows = await db.admin_spend_by_model(days)
    return f"{view}:\n" + format_view(view, rows)


async def run_resolve(db, admin_id, args):
    """/resolve JOB_ID refund|capture [note]"""
    parts = (args or "").split(None, 2)
    if len(parts) < 2 or parts[1] not in ("refund", "capture"):
        return USAGE
    try:
        job_id = str(uuid.UUID(parts[0]))
    except ValueError:
        return "Неверный ID задачи (нужен полный UUID)."
    outcome = await db.resolve_reconciliation(admin_id, job_id, parts[1], parts[2] if len(parts) > 2 else "")
    return {"refunded": "Кредиты возвращены пользователю.", "captured": "Списание выполнено по сохранённому результату.",
            "noop": "Ничего не изменено (уже закрыто или нет сохранённого результата).", "missing": "Задача не найдена."}[outcome]
