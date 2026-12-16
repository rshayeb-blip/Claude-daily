from __future__ import annotations

import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from calendar import timegm

import feedparser

from .models import Item

UA = "Mozilla/5.0 (compatible; ClaudeDaily/1.0; personal news reader)"
_TAG = re.compile(r"<[^>]+>")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", text or ""))).strip()


def clean_body(text: str) -> str:
    """Article text with its paragraphs kept (so the app can show the whole piece, not one long block)."""
    text = re.sub(r"(?i)</p\s*>|<br\s*/?>|</h\d>|</li>|</blockquote>", "\n\n", text or "")
    text = html.unescape(_TAG.sub(" ", text))
    paras = [re.sub(r"[ \t\r\f\v]+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    return "\n\n".join(p for p in paras if p)


def _when(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime.fromtimestamp(timegm(t), tz=timezone.utc)
    return None


def _not_article(title: str, source: str) -> bool:
    """Homepages, section fronts and other non-stories that some feeds return."""
    t = title.lower().strip()
    s = re.sub(r"\s*\(.*?\)", "", source).lower().strip()
    return (" :: " in t or t in (s, "home", "homepage") or re.match(r"^(home|homepage|latest news|news)\b\s*[|:\-–]", t) is not None
            or (t.startswith(s) and len(t) - len(s) < 12))


def _summary(e, title: str, src: dict) -> str:
    text = clean(e.get("summary", ""))
    if "news.google.com" in src["url"]:
        return ""  # Google News descriptions are just the headline and outlet name again
    if text.lower().startswith(title.lower()):
        text = text[len(title):].strip(" .:-")
    return text[:500]


def fetch_source(src: dict, since: datetime) -> tuple[dict, list[Item], str | None]:
    try:
        feed = feedparser.parse(src["url"], agent=UA)
    except Exception as e:  # network errors etc.
        return src, [], str(e)
    if feed.bozo and not feed.entries:
        return src, [], str(feed.get("bozo_exception", "unreadable feed"))
    items = []
    for e in feed.entries:
        when = _when(e) or datetime.now(timezone.utc)
        if when < since:
            continue
        title = clean(e.get("title", ""))
        # Google News titles end with " - Outlet"
        if "news.google.com" in src["url"]:
            title = re.sub(r"\s+-\s+[^-]+$", "", title)
        if not title or _not_article(title, src["name"]):
            continue
        content = e.get("content") or []
        body = clean_body(content[0].get("value", "")) if content else ""
        items.append(Item(
            body=body[:6000],
            source=src["name"], kind="rss", title=title, url=e.get("link", ""),
            published=when, summary=_summary(e, title, src),
            lean=src.get("lean", ""), stance=src.get("stance", ""),
            weight=float(src.get("weight", 1.0)),
        ))
    return src, items, None


def fetch_all(sources: list[dict], lookback_hours: int, only_enabled: bool = True, cap: int | None = None):
    since = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    chosen = [s for s in sources if s.get("enabled", True) or not only_enabled]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(
            lambda s: fetch_source(s, datetime.now(timezone.utc) - timedelta(hours=int(s.get("lookback_hours", lookback_hours)))),
            chosen))
    if cap:
        results = [(s, sorted(i, key=lambda x: x.published, reverse=True)[:cap], e) for s, i, e in results]
    return results
