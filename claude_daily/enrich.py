"""Fill in article text for stories whose feed gave us only a headline.

Google News feeds (and some outlets) carry no description, so the popup had nothing to show.
For the stories that make it into the app, we resolve the real article URL and read the
page's own summary (og:description) and opening paragraphs (or JSON-LD articleBody).
Results are cached in data/enrich_cache.json so each article is only fetched once.
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser

from .config import DATA_DIR

CACHE_FILE = DATA_DIR / "enrich_cache.json"
UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36"
MIN_TEXT = 600          # stories with less text than this get the article page read (whole article in the app)
DEADLINE_S = 300        # total time budget per run
KEEP_S = 11 * 86400     # forget cached entries after 11 days (posts stay 10 days)
_JUNK = re.compile(r"(cookie|subscribe|sign up|newsletter|all rights reserved|javascript|advertisement|"
                   r"log in|privacy policy|terms of (use|service)|follow us|read more:|click here)", re.I)


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.paras: list[str] = []
        self.ld: list[str] = []
        self._p = None
        self._skip = 0
        self._ld = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k in ("og:description", "description", "twitter:description", "og:url") and a.get("content"):
                self.meta.setdefault(k, a["content"])
        elif tag == "link" and (a.get("rel") or "").lower() == "canonical" and a.get("href"):
            self.meta.setdefault("canonical", a["href"])
        elif tag == "script" and "ld+json" in (a.get("type") or ""):
            self._ld = []
        elif tag in ("script", "style", "nav", "footer", "aside", "form", "figcaption", "header"):
            self._skip += 1
        elif tag == "p" and not self._skip:
            self._p = []

    def handle_endtag(self, tag):
        if tag == "script" and self._ld is not None:
            self.ld.append("".join(self._ld))
            self._ld = None
        elif tag in ("script", "style", "nav", "footer", "aside", "form", "figcaption", "header"):
            self._skip = max(0, self._skip - 1)
        elif tag == "p" and self._p is not None:
            t = re.sub(r"\s+", " ", "".join(self._p)).strip()
            if len(t) >= 70 and not _JUNK.search(t):
                self.paras.append(t)
            self._p = None

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
        elif self._p is not None:
            self._p.append(data)


def _article_body(blocks: list[str]) -> str:
    for raw in blocks:
        try:
            data = json.loads(raw)
        except Exception:
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                if isinstance(d.get("articleBody"), str) and len(d["articleBody"]) > 200:
                    return d["articleBody"]
                stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
    return ""


def extract(page: str) -> tuple[str, str]:
    """(summary, body) from an article page."""
    p = _Page()
    try:
        p.feed(page)
    except Exception:
        pass
    summary = html.unescape(p.meta.get("og:description") or p.meta.get("description") or p.meta.get("twitter:description") or "").strip()
    ld = html.unescape(_article_body(p.ld))
    ld = "\n\n".join(x for x in (re.sub(r"[ \t\r\f\v]+", " ", y).strip() for y in re.split(r"\n\s*\n|\n", ld)) if x)
    paras = "\n\n".join(p.paras[:40])
    # keep the paragraphs: the page's own <p>s when the JSON-LD copy is one unbroken block of about the same text
    body = paras if ("\n" not in ld and len(paras) >= 0.6 * len(ld)) else (ld or paras)
    return summary, body[:6000]


def _get(url: str) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=10) as r:
        final = r.geturl()
        raw = r.read(1_500_000)
        enc = r.headers.get_content_charset() or "utf-8"
    return final, raw.decode(enc, "replace")


def _decode_google(urls: list[str]) -> dict[str, str]:
    """Google News redirect links -> real article URLs."""
    out: dict[str, str] = {}
    if not urls:
        return out
    try:
        from googlenewsdecoder import gnewsdecoder
    except ImportError:
        print("  ! enrich: googlenewsdecoder not installed")
        return out
    for i in range(0, len(urls), 40):
        chunk = urls[i:i + 40]
        try:
            res = gnewsdecoder(chunk, timeout=10)
        except Exception as e:
            print(f"  ! enrich: Google News decode failed: {e}")
            continue
        for u, r in zip(chunk, res):
            if r.get("success") and r.get("decoded_url"):
                out[u] = r["decoded_url"]
    return out


def _load() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text())
    except Exception:
        return {}


def enrich(items: list) -> None:
    """Give each Item in `items` a body (and its real URL) when its feed text is thin."""
    cache, now = _load(), time.time()
    # keep successes for 11 days; retry failures after 6 hours (Google sometimes rate-limits link decoding)
    cache = {k: v for k, v in cache.items()
             if now - v.get("t", 0) < (KEEP_S if (v.get("summary") or v.get("body")) else 6 * 3600)}
    todo = [i for i in items if len(max(i.body, i.summary, key=len)) < MIN_TEXT and i.url.startswith("http")]
    fresh = [i for i in todo if i.url not in cache]
    start = time.time()

    real = _decode_google([i.url for i in fresh if "news.google.com" in i.url])

    def work(it):
        url = real.get(it.url, it.url)
        if "news.google.com" in url:
            return it.url, {"t": now, "url": "", "summary": "", "body": ""}
        try:
            final, page = _get(url)
            summary, body = extract(page)
            return it.url, {"t": now, "url": final, "summary": summary, "body": body}
        except Exception:
            return it.url, {"t": now, "url": url, "summary": "", "body": ""}

    ok = 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        futs = [pool.submit(work, i) for i in fresh]
        for f in as_completed(futs):
            if time.time() - start > DEADLINE_S:
                break
            try:
                k, v = f.result()
            except Exception:
                continue
            cache[k] = v
            ok += bool(v["summary"] or v["body"])
        for f in futs:
            f.cancel()

    filled = 0
    for it in todo:
        c = cache.get(it.url)
        if not c:
            continue
        if c.get("summary") and not _same(c["summary"], it.title):
            it.summary = c["summary"][:500]
        if c.get("body"):
            it.body = c["body"]
        if c.get("url") and "news.google.com" not in c["url"]:
            it.url = c["url"]
        filled += bool(c.get("summary") or c.get("body"))
    print(f"  · Enrich: {len(todo)} thin stories, {len(fresh)} fetched ({ok} with text), {filled} filled, "
          f"{len(real)} Google links resolved, {time.time() - start:.0f}s")
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(cache))
    except Exception:
        pass


def _same(a: str, b: str) -> bool:
    n = lambda s: re.sub(r"\W+", " ", s.lower()).strip()
    return n(a) == n(b) or n(b).startswith(n(a))
