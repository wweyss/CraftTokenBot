"""Build-time helper: inline the official vendor logos from the open-source @lobehub/icons set (MIT) into landing.html and app.html.

    npm pack @lobehub/icons-static-svg            # in a new empty directory, then extract the tarball
    python scripts/build_brand_icons.py <extracted>/package/icons

The logos become local <symbol> definitions (#l-*) in a hidden sprite and PROVIDER_ICONS entries reference them, so production makes no
external requests. Re-running the script is idempotent (the sprite is replaced between its markers)."""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MONO = "#F4F4F6"  # mono logos use currentColor upstream; the dark UI needs an explicit light fill
# symbol id -> lobehub file
SYMBOLS = {
    "openai": "openai", "claude": "claude-color", "gemini": "gemini-color", "google": "google-color", "deepseek": "deepseek-color",
    "qwen": "qwen-color", "flux": "flux", "bytedance": "bytedance-color", "kling": "kling-color", "suno": "suno",
    "minimax": "minimax-color", "elevenlabs": "elevenlabs", "nanobanana": "nanobanana-color", "grok": "grok",
}
# PROVIDER_ICONS key -> symbol
KEYS = {
    "astra": "openai", "openai": "openai", "anthropic": "claude", "google": "gemini", "gemini": "gemini", "veo": "google",
    "deepseek": "deepseek", "qwen": "qwen", "wan": "qwen", "flux": "flux", "bytedance": "bytedance", "seedream": "bytedance",
    "seedance": "bytedance", "kling": "kling", "suno": "suno", "eleven": "elevenlabs", "elevenlabs": "elevenlabs",
    "minimax": "minimax", "banana": "nanobanana", "grok": "grok",
}
START, END = "<!--lobe-icons:start-->", "<!--lobe-icons:end-->"


def symbol(name, path):
    svg = open(path, encoding="utf-8").read()
    m = re.search(r"<svg([^>]*)viewBox=\"([^\"]+)\"([^>]*)>(.*)</svg>", svg, re.S)
    attrs = m.group(1) + m.group(3)
    inner = re.sub(r"<title>.*?</title>", "", m.group(4), flags=re.S).replace("currentColor", MONO).strip()
    # root-level presentation attributes (fill / fill-rule / clip-rule) move onto a group so the symbol keeps them
    pres = "".join(f' {k}="{v.replace("currentColor", MONO)}"' for k, v in re.findall(r'\b(fill|fill-rule|clip-rule)="([^"]*)"', attrs))
    if pres:
        inner = f"<g{pres}>{inner}</g>"
    assert "<script" not in inner and "href=\"http" not in inner
    return f'<symbol id="l-{name}" viewBox="{m.group(2)}">{inner}</symbol>'


def patch(page, sprite):
    p = os.path.join(ROOT, page)
    s = open(p, encoding="utf-8", newline="").read()
    crlf = "\r\n" in s
    s = s.replace("\r\n", "\n")
    s = re.sub(re.escape(START) + r".*?" + re.escape(END), "", s, flags=re.S)
    s = re.sub(r'^<symbol id="b-(openai|claude|gemini|veo|deepseek|qwen|flux|seedream|kling|suno|eleven|elevenlabs|minimax)".*?</symbol>\n', "", s, flags=re.M)
    s = re.sub(r"(<body[^>]*>\n)", lambda m: m.group(1) + START + sprite + END + "\n", s, count=1)
    a = s.index("const PROVIDER_ICONS={") + len("const PROVIDER_ICONS={")
    b = s.index("\n};", a)
    body = s[a:b]
    kept = [ln for ln in body.split("\n") if ln.strip() and not re.match(r"^\s*(%s):'" % "|".join(KEYS), ln)]
    new = [f" {k}:'<svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><use href=\"#l-{v}\"/></svg>'," for k, v in KEYS.items()]
    s = s[:a] + "\n" + "\n".join(new + kept) + s[b:]
    if crlf:
        s = s.replace("\n", "\r\n")
    open(p, "w", encoding="utf-8", newline="").write(s)
    print("patched", page)


def main(src):
    syms = "".join(symbol(n, os.path.join(src, f + ".svg")) for n, f in SYMBOLS.items())
    sprite = f'<svg id="lobe-sprite" width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false">{syms}</svg>'
    for page in ("landing.html", "app.html"):
        patch(page, sprite)


if __name__ == "__main__":
    main(sys.argv[1])
