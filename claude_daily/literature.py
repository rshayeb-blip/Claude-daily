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
    # (gutenberg id, must appear in Title:, author label, book label, kind)
    # kind: "verse" keeps only passages that look like poetry (drops translators' introductions),
    #       "numbered" keeps only numbered verses, "prose" skips the first 5% (front matter).
    (58585, "The Prophet", "Kahlil Gibran", "The Prophet (1923)", "prophet"),
    (7164, "Gitanjali", "Rabindranath Tagore", "Gitanjali (1912)", "prose"),
    (6524, "Stray Birds", "Rabindranath Tagore", "Stray Birds (1916)", "prose"),
    (2680, "Meditations", "Marcus Aurelius", "Meditations", "prose"),
    (216, "Tao Teh King", "Lao Tzu", "Tao Te Ching (Legge translation)", "prose"),
    (45159, "Persian Mystics", "Rumi", "The Persian Mystics: Rumi (Davis, 1907)", "verse"),
    (74883, "Divan of Hafiz", "Hafiz", "Poems from the Divan of Hafiz (Bell, 1897)", "verse"),
    (246, "Omar Khayy", "Omar Khayyam", "The Rubaiyat (FitzGerald)", "verse"),
    (2388, "Gita", "Bhagavad Gita", "The Song Celestial (Arnold)", "verse"),
    (2017, "Dhammapada", "The Buddha", "The Dhammapada (Muller)", "numbered"),
    (3330, "Analects", "Confucius", "The Analects (Legge)", "prose"),
    (45109, "Enchiridion", "Epictetus", "The Enchiridion", "prose"),
    (2944, "Essays", "Ralph Waldo Emerson", "Essays, First Series", "prose"),
    (205, "Walden", "Henry David Thoreau", "Walden", "prose"),
    (1322, "Leaves of Grass", "Walt Whitman", "Leaves of Grass", "verse"),
    (3600, "Montaigne", "Michel de Montaigne", "Essays (Cotton translation)", "prose"),
]
BOOKS_PER_DAY = 7   # a different mix of authors each day
PER_BOOK = 5        # passages from each of today's books (~35 a day)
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
        if len(flat) > 1400:  # long prose paragraph: cut it at sentence ends
            if buf:
                out.append(buf)
                buf = []
            part = ""
            for snt in re.split(r"(?<=[.!?;])\s+", flat):
                if len(part) + len(snt) > 1100 and len(part) >= 400:
                    out.append([part.strip()])
                    part = ""
                part += " " + snt
            if len(part.strip()) >= 400:
                out.append([part.strip()])
            continue
        buf.append(p)
        if sum(len(x) for x in buf) >= 400:
            out.append(buf)
            buf = []
    texts = ["\n\n".join(b) for b in out]
    texts = [t for t in texts if 400 <= len(t) <= 1400]
    return [(t.split("\n")[0][:70].rstrip(" ,;:") + ("…" if len(t.split("\n")[0]) > 70 else ""), t) for t in texts]


_HEAD = re.compile(r"^\s*(?:(?:chap(?:ter)?|book|section|part|sect)\.?\s+[ivxlcdm\d]+\.?|[ivxlcdm]+\.|\d+\.?|\[\d+\])\s*", re.I)


def _tidy(text: str, verse: bool) -> str:
    """Drop numbering/headings at the start and, for prose, undo the source's hard line breaks."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    while paras and (len(paras[0]) < 25 and not re.search(r"[a-z]{3}", paras[0])):  # "135", "IV.", "CHAP. XVI."
        paras.pop(0)
    if paras:
        paras[0] = _HEAD.sub("", paras[0], count=1).lstrip()
    if not verse:
        paras = [re.sub(r"\s*\n\s*", " ", p) for p in paras]
    out = "\n\n".join(p.replace("_", "") for p in paras)
    return out[:1].upper() + out[1:]


def _headline(text: str) -> str:
    """A title that is a whole idea: the first full sentence if short enough, else a complete clause."""
    flat = re.sub(r"\s+", " ", text).strip().strip('"“”\'')
    m = re.match(r"(.{20,140}?[.!?;])(?:\s|$)", flat)
    if m:
        return m.group(1).rstrip(";").strip()
    cut = flat[:120]
    for p in (". ", "; ", ": ", ", "):
        i = cut.rfind(p)
        if i >= 40:
            return cut[:i].rstrip(",;:") + "…"
    return cut.rsplit(" ", 1)[0] + "…"


def _is_verse(t: str) -> bool:
    lines = [l for l in t.split("\n") if l.strip()]
    return len(lines) >= 4 and sum(len(l) for l in lines) / len(lines) < 65


def passages() -> list[dict]:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rng = random.Random(int(hashlib.sha1(today.encode()).hexdigest(), 16))
    books = rng.sample(BOOKS, min(BOOKS_PER_DAY + 3, len(BOOKS)))  # a few spares in case one fails
    pool, used = [], 0
    for book_id, must, author, book, kind in books:
        if used >= BOOKS_PER_DAY:
            break
        text = _fetch(book_id, must)
        body = _body(text, must) if text else None
        if not body:
            print(f"  ! literature: skipped {book} (download failed or title didn't match)")
            continue
        paras = _paras(body)
        if kind == "prophet":
            found = _prophet(paras) or _chunks(paras)
        else:
            if kind == "prose":
                paras = paras[len(paras) // 20:]
            found = _chunks(paras)
            if kind == "verse":
                found = [(t, b) for t, b in found if _is_verse(b)]
            elif kind == "numbered":
                found = [(t, b) for t, b in found if re.match(r"\s*\d+\.", b)]
        print(f"  · Literature: {book}: {len(found)} passages")
        if not found:
            continue
        used += 1
        for t, b in rng.sample(found, min(PER_BOOK, len(found))):
            b = _tidy(b, kind == "verse")
            if len(b) < 120:
                continue
            pool.append((author, book, book_id, t if kind == "prophet" else _headline(b), b))
    if not pool:
        return []
    picks = pool
    rng.shuffle(picks)
    now = datetime.now(timezone.utc).isoformat()
    return [{
        "title": title, "url": f"https://www.gutenberg.org/ebooks/{bid}", "body": text,
        "dek": re.sub(r"\s+", " ", text)[:260],
        "brief": None, "angles": [], "time": now,
        "sources": [{"name": f"{author} · {book}", "url": f"https://www.gutenberg.org/ebooks/{bid}",
                     "cls": "literature", "lean": "public-domain book"}],
        "score": 0.4, "kw": [], "tags": ["literature"],
    } for author, book, bid, title, text in picks]
