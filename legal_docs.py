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
        elif line.startswith("> "):
            quote = []
            while i < len(lines) and lines[i].startswith("> "):
                quote.append(lines[i][2:].strip())
                i += 1
            out.append(f'<div class="callout"><p>{_inline(" ".join(quote))}</p></div>')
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
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "- ", "> ")) and not lines[i].lstrip().startswith("|"):
                para.append(lines[i].strip())
                i += 1
            joined = " ".join(para)
            if joined.startswith("**") and joined.endswith("**") and joined.count("**") == 2:   # a stand-alone bold rule (refund formula)
                out.append(f'<div class="callout"><p>{_inline(joined)}</p></div>')
            else:
                out.append(f"<p>{_inline(joined)}</p>")
    return "".join(out)


STYLE = (
    ":root{color-scheme:dark;--bg:#0b0b0e;--card:rgba(255,255,255,.045);--line:rgba(255,255,255,.10);--tx:#f4efe9;--mut:#a29d96;--ac:#ffb87f;--ac2:#ff8a3d}"
    "*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}"
    "body{margin:0;background:radial-gradient(900px 480px at 50% -120px,rgba(255,138,61,.14),transparent 70%),var(--bg);color:var(--tx);"
    "font:16px/1.7 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;min-height:100vh}"
    "a{color:var(--ac);text-underline-offset:3px}"
    ".bar{position:sticky;top:0;z-index:5;background:rgba(11,11,14,.82);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);border-bottom:1px solid var(--line)}"
    ".bar>div{max-width:840px;margin:0 auto;padding:10px 16px;display:flex;align-items:center;justify-content:space-between;gap:12px}"
    ".brand{color:var(--tx);font-weight:800;letter-spacing:.2px;text-decoration:none;font-size:17px}.brand span{color:var(--ac)}"
    ".back{color:var(--tx);text-decoration:none;font-size:14px;border:1px solid var(--line);border-radius:999px;padding:7px 14px;background:var(--card);white-space:nowrap}"
    ".back:hover{border-color:var(--ac)}"
    ".tabs{max-width:840px;margin:0 auto;padding:0 16px 10px;display:flex;gap:8px;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch}"
    ".tabs::-webkit-scrollbar{display:none}"
    ".tabs a{flex:none;color:var(--mut);text-decoration:none;font-size:14px;line-height:1;padding:9px 14px;border-radius:999px;border:1px solid var(--line);white-space:nowrap}"
    ".tabs a:hover{color:var(--tx)}.tabs a.on{color:#1a1007;background:linear-gradient(135deg,var(--ac),var(--ac2));border-color:transparent;font-weight:700}"
    "main{max-width:840px;margin:0 auto;padding:22px 16px 56px}"
    "article{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:30px 32px;box-shadow:0 18px 50px rgba(0,0,0,.45);"
    "backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);overflow-wrap:anywhere}"
    "h1{font-size:28px;line-height:1.25;margin:0 0 6px;letter-spacing:-.2px}"
    "h2{font-size:20px;line-height:1.3;margin:34px 0 10px;padding-top:22px;border-top:1px solid var(--line)}"
    "h1+h2,h1+p+h2{border-top:0;padding-top:0}h3{font-size:16.5px;margin:22px 0 6px;color:#ffd9b8}"
    "p{margin:10px 0}ul{margin:10px 0;padding-left:22px}li{margin:5px 0}li::marker{color:var(--ac)}"
    "code{background:rgba(255,255,255,.08);border-radius:6px;padding:1px 6px;font-size:.92em}strong{color:#fff}"
    ".callout{border:1px solid rgba(255,184,127,.35);background:rgba(255,138,61,.09);border-left:4px solid var(--ac2);border-radius:12px;padding:12px 16px;margin:16px 0}"
    ".callout p{margin:4px 0}"
    ".draft{border:1px solid #b9722f;background:rgba(185,114,47,.14);border-left:4px solid #e08a3a;border-radius:12px;padding:12px 16px;margin:0 0 20px;font-size:14.5px;color:#ffd9b8}"
    ".tw{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:16px 0;border:1px solid var(--line);border-radius:14px;background:rgba(0,0,0,.18)}"
    "table{border-collapse:collapse;width:100%;font-size:14.5px;min-width:420px}"
    "th,td{padding:10px 14px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line)}"
    "tbody tr:last-child td{border-bottom:0}tbody tr:nth-child(even){background:rgba(255,255,255,.025)}"
    "th{background:rgba(255,255,255,.07);font-size:12.5px;text-transform:uppercase;letter-spacing:.5px;color:var(--mut);white-space:nowrap}"
    "td.r,th.r{text-align:right;white-space:nowrap}"
    ".miss{color:#ff9a9a;font-style:normal;background:rgba(255,80,80,.14);border-radius:5px;padding:0 5px}"
    ".ver{margin-top:30px;padding-top:14px;border-top:1px solid var(--line);font-size:12px;color:var(--mut);word-break:break-all}"
    "@media(max-width:600px){body{font-size:15.5px}article{padding:20px 16px;border-radius:16px}h1{font-size:23px}h2{font-size:18px}"
    "th,td{padding:8px 10px;font-size:13.5px}.back{padding:6px 11px;font-size:13px}main{padding:14px 12px 40px}}")


def _page(title, body, name, draft, ver):
    tabs = "".join(f'<a href="/legal/{k}"{" class=on aria-current=page" if k == name else ""}>{html.escape(TITLES[k])}</a>' for k in ORDER)
    banner = ('<div class="draft">Проект документа: реквизиты не заполнены или редакция не утверждена. '
              'Документ не вступил в силу.</div>') if draft else ""
    robots = "noindex" if draft else "index,follow"
    foot = f'<div class="ver">Редакция от {_text(ver["effective"] or MISSING)} · версия {ver["hash"][:16]}</div>'
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="robots" content="{robots}"><meta name="color-scheme" content="dark"><title>{html.escape(title)} — GPT Studio</title><style>{STYLE}</style></head><body>'
            '<header class="bar"><div><a class="brand" href="/">GPT <span>Studio</span></a><a class="back" href="/">← Вернуться в студию</a></div>'
            f'<nav class="tabs" aria-label="Документы">{tabs}</nav></header>'
            f'<main><article>{banner}{body}{foot}</article></main></body></html>')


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
