"""Literature section: a few passages a day from public-domain books (Project Gutenberg).

Only public-domain texts are used, because the app's repo and page are public. Books are
downloaded once and cached in data/literature/. A book is skipped if the downloaded file's
title doesn't match, so a wrong ID can never put the wrong text on a card.
"""
from __future__ import annotations

import hashlib
import random
import re
import urllib.request
from datetime import datetime, timezone

from .config import DATA_DIR

BOOKS = [
    # (gutenberg id, must appear in Title:, author label, book label)
    (58585, "The Prophet", "Kahlil Gibran", "The Prophet (1923)"),
    (7164, "Gitanjali", "Rabindranath Tagore", "Gitanjali (1912)"),
    (2680, "Meditations", "Marcus Aurelius", "Meditations"),
    (216, "Tao Teh King", "Lao Tzu", "Tao Te Ching (Legge translation)"),
]
PER_BOOK = 8  # passages per book each day (4 books -> ~32), rotating daily
CACHE = DATA_DIR / "literature"
UA = "Mozilla/5.0 (compatible; ClaudeDaily/1.0; personal reader)"


def _fetch(book_id: int, must_title: str) -> str | None:
    path = CACHE / f"{book_id}.txt"
    if path.exists():
        cached = path.read_text(encoding="utf-8", errors="replace")
        if _title_ok(cached, must_title):
            return cached
        path.unlink()  # a bad copy (e.g. an error page) got cached earlier
    d = "/".join(str(book_id)[:-1])  # mirror folder layout: 58585 -> 5/8/5/8/58585
    urls = [
        f"https://www.gutenberg.org/cache/epub/{book_id}/pg{book_id}.txt",
        f"https://gutenberg.pglaf.org/{d}/{book_id}/{book_id}-0.txt",
        f"https://mirrors.xmission.com/gutenberg/{d}/{book_id}/{book_id}-0.txt",
        f"https://gutenberg.pglaf.org/{d}/{book_id}/{book_id}.txt",
        f"https://mirrors.xmission.com/gutenberg/{d}/{book_id}/{book_id}.txt",
    ]
    text, errors = None, []
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            got = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", errors="replace")
            if _title_ok(got, must_title):
                text = got
                break
            errors.append(f"{url.split('/')[2]}: not the expected book ({got[:150]!r})")
        except Exception as e:
            errors.append(f"{url.split('/')[2]}: {e}")
    if text is None:
        print(f"  ! literature: could not download book {book_id}: {'; '.join(errors)}")
        return None
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return text


def _title_ok(text: str, must_title: str) -> bool:
    head = text[:20000]  # older Gutenberg files put the licence before the header
    m = re.search(r"^\s*Title:\s*(.+)$", head, re.M)
    if m:
        return must_title.lower() in m.group(1).lower()
    # some mirror copies have no Title: line, only "Project Gutenberg eBook of <title>"
    m = re.search(r"Project Gutenberg (?:e[Bb]ook|EBook|Etext) of ([^\n]+)", head)
    if m:
        return must_title.lower() in m.group(1).lower()
    # mirror copies that start straight at "*** START ... ***" then the title page
    start = re.search(r"\*\*\* ?START OF[^\n]*", head)
    return bool(start) and must_title.lower() in head[start.end(): start.end() + 400].lower()


def _body(text: str, must_title: str) -> str | None:
    if not _title_ok(text, must_title):
        return None
    start = re.search(r"\*\*\* ?START OF.*?\*\*\*", text)
    end = re.search(r"\*\*\* ?END OF", text)
    return text[start.end() if start else 0 : end.start() if end else len(text)]


def _paras(body: str) -> list[str]:
    paras = [re.sub(r"[ \t]+", " ", p.strip()) for p in re.split(r"\n\s*\n", body.replace("\r", ""))]
    return [p for p in paras if p]


def _prophet(paras: list[str]) -> list[tuple[str, str]]:
    """The Prophet: one passage per 'Speak to us of X' sermon."""
    out, title, buf = [], None, []
    for p in paras:
        m = re.search(r"[Ss]peak (?:to us |unto us )?of ([A-Za-z][\w ]+?)[.,]", p.replace("\n", " ").replace("_", ""))
        if m:
            if title and buf:
                out.append((f"On {title}", "\n\n".join(buf)))
            title, buf = m.group(1).strip().title(), []
            continue
        if title:
            buf.append(p)
    if title and buf:
        out.append((f"On {title}", "\n\n".join(buf)))
    return [(t, b) for t, b in out if 300 <= len(b) <= 6000]


def _chunks(paras: list[str]) -> list[tuple[str, str]]:
    """Generic: group paragraphs into 400-1400 character passages, skipping headings and notes."""
    out, buf = [], []
    for p in paras:
        flat = p.replace("\n", " ")
        if len(flat) < 40 and (flat.isupper() or re.fullmatch(r"[IVXLC\d.\s]+", flat)):
            if buf:
                out.append(buf)
            buf = []
            continue
        if re.match(r"(?i)(produced by|transcriber|footnote|\[)", flat):
            continue
        buf.append(p)
        if sum(len(x) for x in buf) >= 400:
            out.append(buf)
            buf = []
    texts = ["\n\n".join(b) for b in out]
    texts = [t for t in texts if 400 <= len(t) <= 1400]
    return [(t.split("\n")[0][:70].rstrip(" ,;:") + ("…" if len(t.split("\n")[0]) > 70 else ""), t) for t in texts]


def passages() -> list[dict]:
    pool = []
    for book_id, must, author, book in BOOKS:
        text = _fetch(book_id, must)
        body = _body(text, must) if text else None
        if not body:
            print(f"  ! literature: skipped {book} (download failed or title didn't match)")
            continue
        paras = _paras(body)
        found = (_prophet(paras) if book_id == 58585 else []) or _chunks(paras)
        print(f"  · Literature: {book}: {len(found)} passages")
        pool += [(author, book, book_id, t, b) for t, b in found]
    if not pool:
        return []
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rng = random.Random(int(hashlib.sha1(today.encode()).hexdigest(), 16))
    picks = []
    for bid in dict.fromkeys(p[2] for p in pool):
        mine = [p for p in pool if p[2] == bid]
        picks += rng.sample(mine, min(PER_BOOK, len(mine)))
    rng.shuffle(picks)
    now = datetime.now(timezone.utc).isoformat()
    return [{
        "title": title, "url": f"https://www.gutenberg.org/ebooks/{bid}", "body": text,
        "dek": text.split("\n\n")[0][:240],
        "brief": None, "angles": [], "time": now,
        "sources": [{"name": f"{author} · {book}", "url": f"https://www.gutenberg.org/ebooks/{bid}",
                     "cls": "literature", "lean": "public-domain book"}],
        "score": 0.4, "kw": [], "tags": ["literature"],
    } for author, book, bid, title, text in picks]
