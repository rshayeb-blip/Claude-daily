"""Dedupe items into stories and rank them."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from .models import Item, Story

STOP = set("""a an the and or but of to in on at for from by with as is are was were be been
has have had it its this that these those after before over under into amid says said say
new news live update updates breaking video watch report reports latest""".split())
_WORD = re.compile(r"[a-z0-9؀-ۿ]+")


def tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in STOP and len(w) > 2}


def similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    # overlap coefficient: robust when one headline is much shorter
    return len(a & b) / min(len(a), len(b))


def cluster(items: list[Item], threshold: float) -> list[Story]:
    stories: list[tuple[Story, set[str]]] = []
    seen_urls: set[str] = set()
    for it in sorted(items, key=lambda i: i.published, reverse=True):
        if it.url and it.url in seen_urls:
            continue
        seen_urls.add(it.url)
        toks = tokens(it.title)  # titles only: summaries share boilerplate that causes false merges
        best, best_sim = None, 0.0
        for st, stoks in stories:
            s = similarity(toks, stoks)
            if s > best_sim:
                best, best_sim = (st, stoks), s
        if best and best_sim >= threshold and len(toks) >= 3:
            best[0].items.append(it)
            best[1].update(toks)
        else:
            stories.append((Story(items=[it]), set(toks)))
    return [s for s, _ in stories]


def _matches(text: str, kw: str) -> bool:
    return re.search(r"\b" + re.escape(kw.lower()) + r"\b", text) is not None


def score(stories: list[Story], rcfg: dict, now: datetime | None = None) -> list[Story]:
    now = now or datetime.now(timezone.utc)
    half_life = float(rcfg.get("recency_half_life_hours", 8))
    bonus = float(rcfg.get("corroboration_bonus", 0.6))
    kboost = float(rcfg.get("keyword_boost", 0.5))
    priority = [k.lower() for k in rcfg.get("priority_keywords", [])]
    muted = [k.lower() for k in rcfg.get("muted_keywords", [])]
    aboost = float(rcfg.get("angle_boost", 0.7))
    signals = {g: re.compile(r"\b(" + "|".join(p) + r")\b", re.I) for g, p in (rcfg.get("angle_signals") or {}).items()}

    kept = []
    for st in stories:
        text = " ".join(i.title + " " + i.summary for i in st.items).lower()
        if any(_matches(text, m) for m in muted):
            continue
        age_h = max(0.0, (now - st.latest).total_seconds() / 3600)
        recency = 0.5 ** (age_h / half_life)
        n_sources = len(st.sources)
        base = max(i.weight for i in st.items)
        kw = sum(1 for k in priority if _matches(text, k))
        views = max((i.views or 0) for i in st.items)
        popularity = math.log10(views + 1) / 10  # small nudge for widely viewed Telegram posts
        st.angles = [g for g, rx in signals.items() if rx.search(text)]
        st.score = base * recency * (1 + bonus * (n_sources - 1) + kboost * kw + popularity
                                     + aboost * min(3, len(st.angles)))
        kept.append(st)
    return sorted(kept, key=lambda s: s.score, reverse=True)
