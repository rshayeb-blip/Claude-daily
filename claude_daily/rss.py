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


def _when(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime.fromtimestamp(timegm(t), tz=timezone.utc)
    return None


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
        if not title:
            continue
        content = e.get("content") or []
        body = clean(content[0].get("value", "")) if content else ""
        items.append(Item(
            body=body[:2500],
            source=src["name"], kind="rss", title=title, url=e.get("link", ""),
            published=when, summary=clean(e.get("summary", ""))[:500],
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
