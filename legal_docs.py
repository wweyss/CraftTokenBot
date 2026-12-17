"""Legal pages rendered from legal/*.md templates and LEGAL_* environment variables.

Real requisites live only in the protected environment (never in the sources). Until LEGAL_APPROVED=1 and the mandatory fields are set,
pages carry a visible draft banner and are not indexable; paid RUB/crypto payments stay closed (see `ready()`).
"""
import hashlib
import html
import os
import re
from datetime import date

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "legal")
ORDER = ("offer", "tariffs", "privacy", "terms", "requisites")
TITLES = {"offer": "Публичная оферта", "tariffs": "Тарифы и возврат", "privacy": "Политика конфиденциальности",
          "terms": "Пользовательское соглашение", "requisites": "Реквизиты"}
FIELDS = ("SELLER_NAME", "TAX_ID", "LOCATION", "ADDRESS", "SUPPORT_EMAIL", "INFO_EMAIL", "SUPPORT_BOT", "SUPPORT_HOURS", "EFFECTIVE_DATE")
REQUIRED = ("SELLER_NAME", "TAX_ID", "LOCATION", "SUPPORT_EMAIL", "EFFECTIVE_DATE")
MISSING = "§MISSING§"   # survives markdown parsing; shown as «не указано» and never turned into a link target


def value(name):
    """One requisite from LEGAL_<name>; the support bot falls back to BOT_USERNAME. '' when unset."""
    raw = os.getenv(f"LEGAL_{name}", "").strip()
    if not raw and name == "SUPPORT_BOT":
        raw = os.getenv("BOT_USERNAME", "").strip()
    raw = " ".join(raw.split())
    if name == "SUPPORT_BOT":
        raw = raw.lstrip("@")
        return raw if re.fullmatch(r"[A-Za-z0-9_]{4,32}", raw) else ""
    return raw[:300]


def values():
    return {name: value(name) for name in FIELDS}


def approved():
    return os.getenv("LEGAL_APPROVED", "").strip() == "1"


def missing_fields():
    return [name for name in REQUIRED if not value(name)]


def ready():
    """Paid RUB/crypto checkout may open only for an approved edition with the mandatory requisites filled in."""
    return approved() and not missing_fields()


def support_bot():
    return value("SUPPORT_BOT")


def seller_line():
    """One compact line for the top-up window, or '' while the requisites are not filled in."""
    v = values()
    if not (v["SELLER_NAME"] and v["TAX_ID"]):
        return ""
    return f"Исполнитель: {v['SELLER_NAME']}, самозанятый, ИНН {v['TAX_ID']}"


def _source(name):
    with open(os.path.join(ROOT, f"{name}.md"), encoding="utf-8") as fh:
        return fh.read()


def _filled(name):
    vals = values()
    return re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: vals.get(m.group(1)) or MISSING, _source(name))


def version():
    """{'hash', 'effective'}: sha256 of all five filled-in editions, frozen into every new payment intent."""
    digest = hashlib.sha256()
    for name in ORDER:
        digest.update(name.encode() + b"\0" + _filled(name).encode("utf-8") + b"\0")
    return {"hash": digest.hexdigest(), "effective": value("EFFECTIVE_DATE")}


def _text(raw):
    return html.escape(raw).replace(MISSING, '<em class="miss">не указано</em>')


def _inline(raw):
    out, pos = [], 0
    for m in re.finditer(r"\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*]+)\*\*|`([^`]+)`", raw):
        out.append(_text(raw[pos:m.start()]))
        if m.group(1) is not None:
            url = m.group(2)
            ok = MISSING not in url and re.match(r"https://", url)
            out.append(f'<a href="{html.escape(url, quote=True)}" rel="noopener">{_text(m.group(1))}</a>' if ok else _text(m.group(1)))
        elif m.group(3) is not None:
            out.append(f"<strong>{_text(m.group(3))}</strong>")
        else:
            out.append(f"<code>{_text(m.group(4))}</code>")
        pos = m.end()
    out.append(_text(raw[pos:]))
    return "".join(out)


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def markdown(src):
    """Tiny, safe subset: #/##/### headings, paragraphs, - lists, pipe tables, **bold**, `code`, [text](https://...)."""
    lines, out, i = src.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("#"):
            level = min(len(line) - len(line.lstrip("#")), 3)
            out.append(f"<h{level}>{_inline(line.lstrip('#').strip())}</h{level}>")
            i += 1
        elif line.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i])
                i += 1
            head, body = _cells(rows[0]), [_cells(r) for r in rows[2:]]
            align = ["r" if c.endswith(":") else "" for c in _cells(rows[1])] if len(rows) > 1 else []
            th = "".join(f'<th class="{align[k] if k < len(align) else ""}">{_inline(c)}</th>' for k, c in enumerate(head))
            tr = "".join("<tr>" + "".join(f'<td class="{align[k] if k < len(align) else ""}">{_inline(c)}</td>' for k, c in enumerate(r)) + "</tr>" for r in body)
            out.append(f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>')
        elif line.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(f"<li>{_inline(lines[i][2:])}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
        else:
            para = []
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "- ")) and not lines[i].lstrip().startswith("|"):
                para.append(lines[i].strip())
                i += 1
            out.append(f"<p>{_inline(' '.join(para))}</p>")
    return "".join(out)


STYLE = ("body{margin:0;background:#0d0d0f;color:#f4efe9;font:16px/1.65 system-ui,-apple-system,Segoe UI,sans-serif}main{max-width:820px;margin:0 auto;padding:28px 16px 56px}"
         "a{color:#ffb87f}h1{font-size:26px;line-height:1.25}h2{margin-top:30px;font-size:19px}h3{font-size:16px}code{background:#1c1c22;border-radius:5px;padding:1px 5px}"
         "nav{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:14px;margin:6px 0 18px}nav a{text-decoration:none;opacity:.8}nav a.on{opacity:1;font-weight:700;text-decoration:underline}"
         ".tw{overflow-x:auto;margin:14px 0}table{border-collapse:collapse;width:100%;font-size:14.5px}th,td{border:1px solid #2c2c35;padding:8px 10px;text-align:left;vertical-align:top}"
         "th{background:#17171c}td.r,th.r{text-align:right;white-space:nowrap}.draft{border:1px solid #b9722f;background:#2a1b0c;border-radius:12px;padding:10px 14px;margin:12px 0;font-size:14px}"
         ".miss{color:#ff8f8f;font-style:normal;background:#3a1717;border-radius:4px;padding:0 4px}.ver{margin-top:36px;font-size:12px;color:#8d8a86;word-break:break-all}")


def _page(title, body, name, draft, ver):
    nav = "".join(f'<a href="/legal/{k}"{" class=on" if k == name else ""}>{html.escape(TITLES[k])}</a>' for k in ORDER)
    banner = ('<div class="draft">Проект документа: реквизиты не заполнены или редакция не утверждена. '
              'Документ не вступил в силу.</div>') if draft else ""
    robots = "noindex" if draft else "index,follow"
    foot = f'<div class="ver">Редакция от {_text(ver["effective"] or MISSING)} · версия {ver["hash"][:16]}</div>'
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="robots" content="{robots}"><title>{html.escape(title)} — GPT Studio</title><style>{STYLE}</style></head><body><main>'
            f'<p><a href="/">← GPT Studio</a></p><nav>{nav}</nav>{banner}{body}{foot}</main></body></html>')


def render(name):
    """HTML of a legal page (None for an unknown name); `paysupport` is the Telegram-required payment-support page."""
    if name == "paysupport":
        name, src = "paysupport", _paysupport_source()
    elif name in ORDER:
        src = _filled(name)
    else:
        return None
    title = TITLES.get(name, "Поддержка платежей")
    return _page(title, markdown(src), name, not ready(), version())


def _paysupport_source():
    vals = values()
    text = re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: vals.get(m.group(1)) or MISSING, PAYSUPPORT)
    return text


PAYSUPPORT = """# Поддержка по платежам

По вопросам оплаты, двойного списания, зачисления Монеток и возврата напишите на {{SUPPORT_EMAIL}} или в [@{{SUPPORT_BOT}}](https://t.me/{{SUPPORT_BOT}}). График: {{SUPPORT_HOURS}}.

- Укажите email или Telegram ID, дату и сумму платежа, номер платежа или задачи, если он есть.
- Не отправляйте полные данные карты, CVV, пароли и коды подтверждения.
- Правила возврата: [Тарифы и возврат](https://gptstudioai.ru/legal/tariffs). Реквизиты исполнителя: [Реквизиты](https://gptstudioai.ru/legal/requisites).
"""


def public_summary():
    """Display data for the top-up window / footer: links, seller line, readiness and the active edition."""
    ver = version()
    return {"ready": ready(), "seller": seller_line(), "version": ver["hash"][:16], "effective": ver["effective"],
            "links": {k: f"/legal/{k}" for k in ORDER},
            "contacts": {"support_email": value("SUPPORT_EMAIL"), "info_email": value("INFO_EMAIL"), "support_bot": support_bot()}}
