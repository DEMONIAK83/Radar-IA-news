#!/usr/bin/env python3
"""Radar de noticias de IA.

Lee feeds RSS/Atom, avisa de las noticias nuevas en el móvil (vía ntfy)
y genera docs/index.html para leer desde el navegador del móvil.
Solo usa la biblioteca estándar de Python.
"""
import datetime as dt
import email.utils
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# Feeds a seguir. Puedes añadir o quitar líneas. Verifica que cada URL funcione.
FEEDS = [
    ("Google AI", "https://blog.google/technology/ai/rss/"),
    ("The Verge IA", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("MIT Technology Review IA", "https://www.technologyreview.com/topic/artificial-intelligence/feed"),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml"),
]

MAX_ITEMS = 150      # noticias guardadas en la página
MAX_ALERTS = 10      # si hay más nuevas en una pasada, se envía un solo aviso resumen
SEEN_LIMIT = 3000    # cuántos IDs recordar para no volver a avisar
MAX_TRANSLATE = 60  # máximo de noticias traducidas por pasada (para no saturar el servicio)
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
PAGE_URL = os.environ.get("PAGE_URL", "").strip()  # URL pública de la página (GitHub Pages)

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
SEEN_FILE = DOCS / "seen.json"
NEWS_FILE = DOCS / "news.json"
UA = "Mozilla/5.0 (compatible; radar-ia/1.0)"


def local(tag):
    return tag.split("}", 1)[-1]


def clean(text, limit=None):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] if limit else text


def parse_date(text):
    if not text:
        return None
    try:
        d = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def parse_feed(data, source):
    root = ET.fromstring(data)
    items = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        f = {}
        for child in el:
            name = local(child.tag)
            if name == "link":
                href = child.get("href")
                if href and child.get("rel", "alternate") == "alternate":
                    f.setdefault("link", href)
                elif (child.text or "").strip():
                    f.setdefault("link", child.text.strip())
            elif name in ("title", "guid", "id", "summary", "description",
                          "content", "pubDate", "published", "updated"):
                f.setdefault(name, child.text or "")
        link = (f.get("link") or "").strip()
        title = clean(f.get("title"))
        if not title or not link:
            continue
        date = parse_date(f.get("pubDate") or f.get("published") or f.get("updated"))
        items.append({
            "id": (f.get("guid") or f.get("id") or link).strip(),
            "title": title,
            "link": link,
            "source": source,
            "summary": clean(f.get("summary") or f.get("description") or f.get("content"), 280),
            "date": date.isoformat() if date else "",
        })
    return items


def translate_es(text, strict=False):
    """Traduce al español usando el endpoint público de Google Translate (sin clave).
    Si falla o el texto ya está en español, devuelve el original."""
    if not text:
        return text
    try:
        q = urllib.parse.quote(text[:1500])
        url = ("https://translate.googleapis.com/translate_a/single"
               f"?client=gtx&sl=auto&tl=es&dt=t&q={q}")
        data = json.loads(fetch(url))
        if len(data) > 2 and data[2] == "es":
            return text
        out = "".join(seg[0] for seg in data[0] if seg and seg[0])
        return out or text
    except Exception as e:  # si la traducción falla, se muestra el original
        if strict:
            raise
        print(f"[aviso] traducción: {e}", file=sys.stderr)
        return text


def translate_item(it):
    """Traduce título y resumen de una noticia. Devuelve False si el servicio falla."""
    try:
        it["title"] = translate_es(it["title"], strict=True)
        it["summary"] = translate_es(it["summary"], strict=True)
        it["es"] = True
        return True
    except Exception as e:
        print(f"[aviso] traducción: {e}", file=sys.stderr)
        return False


def notify(title, body, click=None):
    if not NTFY_TOPIC:
        print("NTFY_TOPIC no configurado: no se envía aviso.", file=sys.stderr)
        return
    headers = {"Title": title}
    if click:
        headers["Click"] = urllib.parse.quote(click, safe=":/?&=#%+@,;()'~")
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=body.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def render(items):
    cards = []
    for it in items:
        date = it["date"][:16].replace("T", " ") if it["date"] else ""
        cards.append(
            '<article>\n'
            f'<div class="meta">{html.escape(it["source"])} · {html.escape(date)}</div>\n'
            f'<h2><a href="{html.escape(it["link"], quote=True)}" target="_blank" '
            f'rel="noopener">{html.escape(it["title"])}</a></h2>\n'
            f'<p>{html.escape(it["summary"])}</p>\n'
            '</article>'
        )
    body = "\n".join(cards) or "<p>Todavía no hay noticias.</p>"
    updated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Radar de noticias de IA</title>
<style>
body{{font-family:system-ui,sans-serif;margin:0 auto;max-width:640px;padding:12px;background:#f7f7f8;color:#111}}
h1{{font-size:1.3rem}}
article{{background:#fff;border-radius:12px;padding:12px 14px;margin:10px 0;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
h2{{font-size:1.02rem;margin:4px 0}}
h2 a{{color:#111;text-decoration:none}}
.meta{{font-size:.78rem;color:#666}}
p{{font-size:.9rem;color:#333;margin:6px 0 0}}
.upd{{font-size:.8rem;color:#666}}
</style></head><body>
<h1>Radar de noticias de IA</h1>
<p class="upd">Actualizado: {updated}</p>
{body}
</body></html>
"""


def main():
    DOCS.mkdir(parents=True, exist_ok=True)
    first_run = not SEEN_FILE.exists()
    seen = [] if first_run else json.loads(SEEN_FILE.read_text())
    stored = json.loads(NEWS_FILE.read_text()) if NEWS_FILE.exists() else []
    seen_set = set(seen)

    fresh = []
    for source, url in FEEDS:
        try:
            items = parse_feed(fetch(url), source)
        except Exception as e:  # un feed caído no detiene el resto
            print(f"[aviso] {source}: {e}", file=sys.stderr)
            continue
        for it in items:
            if it["id"] in seen_set:
                continue
            seen_set.add(it["id"])
            seen.append(it["id"])
            fresh.append(it)

    fresh.sort(key=lambda x: x["date"], reverse=True)

    for it in fresh[:MAX_TRANSLATE]:
        if not translate_item(it):
            break
        time.sleep(0.3)

    if first_run:
        print(f"Primera ejecución: {len(fresh)} noticias guardadas sin avisar.")
    elif len(fresh) > MAX_ALERTS:
        notify("Noticias IA", f"{len(fresh)} noticias nuevas. Abre tu radar para verlas.",
               PAGE_URL or None)
    else:
        for it in fresh:
            notify("Noticia IA", f"{it['source']}: {it['title']}", it["link"])

    stored = (fresh + stored)[:MAX_ITEMS]

    # Noticias antiguas aún sin traducir: se traducen poco a poco en cada pasada
    for it in [x for x in stored if not x.get("es")][:MAX_TRANSLATE]:
        if not translate_item(it):
            break
        time.sleep(0.3)
    SEEN_FILE.write_text(json.dumps(seen[-SEEN_LIMIT:]))
    NEWS_FILE.write_text(json.dumps(stored, ensure_ascii=False, indent=1))
    (DOCS / "index.html").write_text(render(stored), encoding="utf-8")
    print(f"Nuevas: {len(fresh)}. Total en página: {len(stored)}.")


if __name__ == "__main__":
    main()
