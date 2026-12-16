"""Public documents. Only repository templates are interpreted as Markdown."""
import hashlib
import html
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).with_name("legal")
DOCS = {k: (ROOT / (k + ".md")).read_text(encoding="utf-8")
        for k in ("offer", "privacy", "terms", "tariffs", "requisites")}
FIELDS = sorted(set(re.findall(r"{{([A-Z_]+)}}", "".join(DOCS.values()))))


def snapshot():
    values = {k: os.getenv("LEGAL_" + k, "").strip() for k in FIELDS}
    effective = os.getenv("LEGAL_EFFECTIVE_DATE", "")
    try:
        started = date.fromisoformat(effective) <= datetime.now(timezone(timedelta(hours=3))).date()
    except ValueError:
        started = False
    valid = (all(values.values()) and re.fullmatch(r"[0-9]{12}", values["TAX_ID"])
             and re.fullmatch(r"[A-Za-z0-9_]{5,32}", values["SUPPORT_BOT"])
             and all(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values[k])
                     for k in ("SUPPORT_EMAIL", "INFO_EMAIL")))
    live = bool(started and valid and os.getenv("LEGAL_APPROVED") == "1")
    # Do not expose partial or unapproved personal details in public drafts.
    if not live:
        values = {k: "{{" + k + "}}" for k in FIELDS}
    digest = hashlib.sha256(repr((DOCS, values, effective, live)).encode()).hexdigest()
    return values, effective, live, digest


def render(name):
    if name not in DOCS:
        return None
    values, effective, live, digest = snapshot()

    def fill(text):
        return html.escape(re.sub(r"{{([A-Z_]+)}}", lambda m: values[m[1]], text))

    def inline(text):
        chunks = re.split(r"(\[[^\]]+\]\(https://[^)]+\))", text)
        for i, part in enumerate(chunks):
            if i % 2:
                label, url = part[1:-1].split("](", 1)
                chunks[i] = fill(label) if not live and "{{" in url else f'<a href="{fill(url)}">{fill(label)}</a>'
            else:
                chunks[i] = fill(part)
        return "".join(chunks)

    body = []
    for block in DOCS[name].strip().split("\n\n"):
        block = block.strip()
        if block.startswith("#"):
            tag, text = block.split(" ", 1)
            level = len(tag)
            body.append(f"<h{level}>{inline(text)}</h{level}>")
        elif block.startswith("|"):
            rows = block.splitlines()
            body.append('<div class="scroll"><table>')
            for n, row in enumerate(rows):
                if n == 1:
                    continue
                tag = "td" if n else "th"
                body.append("<tr>" + "".join(f"<{tag}>{inline(v.strip())}</{tag}>"
                                             for v in row.strip("|").split("|")) + "</tr>")
            body.append("</table></div>")
        elif "\n- " in block or block.startswith("- "):
            lead, _, items = ("\n" + block).partition("\n- ")
            body.append(inline(lead) + "<ul>" + "".join("<li>" + inline(v) + "</li>"
                                                        for v in items.split("\n- ")) + "</ul>")
        else:
            body.append("<p>" + inline(block) + "</p>")
    status = ("Действует с " + html.escape(effective) if live else
              "ЧЕРНОВИК · Проект условий. Рублёвые пакеты и новые бонусы не активированы этой публикацией.")
    nav = " · ".join(f'<a href="/legal/{key}">{html.escape(doc.splitlines()[0][2:])}</a>'
                     for key, doc in DOCS.items() if key != name)
    title = html.escape(DOCS[name].splitlines()[0][2:])
    return ('<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex"><title>' + title + ' — GPT Studio</title>'
            '<style>body{background:#100f11;color:#faf6f1;font:16px/1.6 system-ui;margin:auto;max-width:820px;padding:24px;overflow-wrap:anywhere}'
            'a,strong{color:#ffb87f}h1{font-size:clamp(24px,5vw,36px)}h2{font-size:21px;margin-top:32px}'
            '.scroll{overflow:auto}table{border-collapse:collapse;overflow-wrap:normal}td,th{padding:9px;text-align:left;border:1px solid #554740}</style>'
            '<main><a href="/">← GPT Studio</a><p><strong>' + status + '</strong></p>' +
            ''.join(body) + '<nav>' + nav + '</nav><small>Редакция ' + digest[:12] + '</small></main></html>')
