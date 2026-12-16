"""Build (and optionally upload) the batch-2 trend package for the existing admin importer (/api/admin/site-trends/import).
Idempotent: card ids 101-130 become refs launch-101 ... launch-130, so a repeated import updates the same cards and never duplicates;
cards whose preview picture is missing are skipped (reported), nothing is invented.

    python scripts/import_trends_batch2.py                 # build scripts/trends_batch2.zip + local dry validation (no network)
    python scripts/import_trends_batch2.py --upload https://gptstudioai.ru --cookie gs_session=... --csrf TOKEN [--commit]
The upload is a dry run unless --commit is given; the admin's cookie and CSRF token are passed as arguments, never stored."""
import argparse
import hashlib
import io
import json
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
ASSETS = os.path.join(HERE, "trends_batch2_assets")
OUT = os.path.join(HERE, "trends_batch2.zip")


def catalog():
    from trends_batch2 import T
    items, skipped = [], []
    for num, slug, title, cat, badge, key, refs, ratio, desc, prompt in T:
        name = f"{num}_{slug}.png"
        path = os.path.join(ASSETS, name)
        if not os.path.isfile(path):
            skipped.append(name)
            continue
        data = open(path, "rb").read()
        items.append({"id": num, "title": title, "category": cat, "description": desc, "prompt": prompt, "model": key,
                      "reference_count_min": refs, "status": "accepted", "publish_candidate": True,
                      "assets": [{"file": f"media/{name}", "sha256": hashlib.sha256(data).hexdigest()}]})
    return items, skipped


def build():
    items, skipped = catalog()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("launch_catalog.json", json.dumps({"items": items}, ensure_ascii=False, indent=1))
        for item in items:
            rel = item["assets"][0]["file"]
            z.write(os.path.join(ASSETS, os.path.basename(rel)), rel)
    return buf.getvalue(), items, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--upload", default="")
    ap.add_argument("--cookie", default="")
    ap.add_argument("--csrf", default="")
    ap.add_argument("--commit", action="store_true")
    args = ap.parse_args()
    blob, items, skipped = build()
    if not items:
        sys.exit("Нет готовых превью в scripts/trends_batch2_assets/ — сначала запустите generate_trends_batch2_assets.py")
    open(OUT, "wb").write(blob)
    import trend_import as ti
    pkg = ti.Package(blob, "trends_batch2.zip")
    parsed, errors = ti.parse_items(pkg)
    off = [p for p in parsed if p.get("disabled_reason")]
    print(f"пакет {OUT}: карточек {len(items)}, без превью пропущено {len(skipped)}, ошибок {len(errors)}, будут выключены {len(off)}")
    for e in errors:
        print("  ошибка", e)
    if args.upload:
        import urllib.request
        boundary = "----b2" + hashlib.sha1(blob).hexdigest()[:12]
        parts = []
        for k, v in (("mode", "commit" if args.commit else "dry"), ("overwrite", "1")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="trends_batch2.zip"\r\nContent-Type: application/zip\r\n\r\n'.encode() + blob + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        base = args.upload.rstrip("/")
        req = urllib.request.Request(base + "/api/admin/site-trends/import", data=b"".join(parts), method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Cookie": args.cookie,
                                              "X-CSRF-Token": args.csrf, "Origin": base})
        with urllib.request.urlopen(req, timeout=120) as resp:
            print(resp.status, resp.read()[:2000].decode("utf-8", "replace"))


if __name__ == "__main__":
    main()
