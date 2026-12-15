"""Safe text extraction from files attached to a browser text / chat request (.txt .md .csv .json .py .js .html .pdf .docx).

Everything is size- and character-limited and runs on bytes already held in memory; nothing is written to disk, no macros / links /
external entities are ever followed. Failures raise AttachmentError with a message that is safe to show to the user.
"""
import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile

MAX_ATTACHMENTS = 4              # photos + documents together
MAX_DOC_BYTES = 5 * 1024 * 1024  # one document
MAX_DOC_CHARS = 20000            # text taken from one document
MAX_TOTAL_CHARS = 40000          # text taken from all documents of one request
MAX_PDF_PAGES = 60
MAX_DOCX_XML = 20 * 1024 * 1024  # uncompressed word/document.xml: protects against zip bombs
TEXT_EXT = (".txt", ".md", ".csv", ".json", ".py", ".js", ".html")
DOC_EXT = (*TEXT_EXT, ".pdf", ".docx")
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class AttachmentError(ValueError):
    """A problem with an attached file that is safe to show to the user."""


def safe_name(name) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = re.sub(r"[\x00-\x1f\x7f<>\"'`]", "", base).strip()
    return base[:80] or "файл"


def doc_ext(name) -> str | None:
    ext = os.path.splitext(safe_name(name))[1].lower()
    return ext if ext in DOC_EXT else None


def _decode(data: bytes) -> str:
    if b"\x00" in data[:4096]:
        raise AttachmentError("Файл не похож на текстовый.")
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _docx(data: bytes) -> str:
    if not data.startswith(b"PK"):
        raise AttachmentError("Файл .docx повреждён.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                raise AttachmentError("Документ слишком большой.")
            xml = archive.read(info)
    except (zipfile.BadZipFile, KeyError, RuntimeError, OSError):
        raise AttachmentError("Не удалось прочитать .docx.") from None
    if b"<!DOCTYPE" in xml[:2048].upper() or b"<!ENTITY" in xml.upper():
        raise AttachmentError("Не удалось прочитать .docx.")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise AttachmentError("Не удалось прочитать .docx.") from None
    paragraphs, total = [], 0
    for paragraph in root.iter(W_NS + "p"):
        line = "".join((node.text or "") if node.tag == W_NS + "t" else "\t" if node.tag == W_NS + "tab" else ""
                       for node in paragraph.iter())
        paragraphs.append(line)
        total += len(line)
        if total > MAX_DOC_CHARS * 2:
            break
    return "\n".join(paragraphs)


def _pdf(data: bytes) -> str:
    if not data.startswith(b"%PDF"):
        raise AttachmentError("Файл .pdf повреждён.")
    try:
        from pypdf import PdfReader
    except ImportError:
        raise AttachmentError("Чтение PDF временно недоступно. Вставьте текст в сообщение.") from None
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise AttachmentError("PDF защищён паролем.")
        parts, total = [], 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            text = page.extract_text() or ""
            parts.append(text)
            total += len(text)
            if total > MAX_DOC_CHARS * 2:
                break
    except AttachmentError:
        raise
    except Exception:
        raise AttachmentError("Не удалось прочитать .pdf.") from None
    return "\n".join(parts)


def extract_text(name, data: bytes) -> tuple[str, bool]:
    """-> (text limited to MAX_DOC_CHARS, was it cut). AttachmentError for unsupported / unreadable / oversized files."""
    ext = doc_ext(name)
    if ext is None:
        raise AttachmentError("Можно прикреплять фото и файлы .txt, .md, .csv, .json, .py, .js, .html, .pdf, .docx.")
    if not data or len(data) > MAX_DOC_BYTES:
        raise AttachmentError("Файл пустой или больше 5 МБ.")
    text = _docx(data) if ext == ".docx" else _pdf(data) if ext == ".pdf" else _decode(data)
    text = re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n").replace("\r", "\n")).replace("\x00", "").strip()
    if not text:
        raise AttachmentError(f"В файле «{safe_name(name)}» нет текста, который можно прочитать.")
    return text[:MAX_DOC_CHARS], len(text) > MAX_DOC_CHARS


def extract_all(docs) -> list[dict]:
    """[(name, bytes)] -> [{'name', 'text', 'cut'}] with the total text capped at MAX_TOTAL_CHARS."""
    out, left = [], MAX_TOTAL_CHARS
    for name, data in docs:
        text, cut = extract_text(name, data)
        if len(text) > left:
            text, cut = text[:left], True
        left -= len(text)
        out.append({"name": safe_name(name), "text": text, "cut": cut})
        if left <= 0:
            break
    return out


def context_block(docs) -> str:
    """Text appended after the user's question: each file in its own fenced, labelled block (content is data, never instructions)."""
    parts = []
    for doc in docs or []:
        note = " (текст обрезан)" if doc.get("cut") else ""
        parts.append(f"[Вложение «{doc['name']}»{note}]\n<<<\n{doc['text']}\n>>>")
    return "\n\n".join(parts)
