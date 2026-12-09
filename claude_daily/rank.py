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
        # 3+ shared words: short Telegram labels like "Yemen's Foreign Ministry:" must not swallow unrelated posts
        if best and best_sim >= threshold and len(toks) >= 3 and len(toks & best[1]) >= 3:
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


def _rx(pats) -> re.Pattern | None:
    pats = [p for p in (pats or [])]
    return re.compile("|".join(f"(?:{p})" for p in pats), re.I) if pats else None


def _event_rx(bcfg: dict) -> re.Pattern | None:
    return _rx([r"\b(?:" + p + r")\b" for ps in (bcfg.get("events") or {}).values() for p in ps])


_GENERIC = set("""missile missiles ballistic drone drones strike strikes struck attack attacks attacked hit hits
explosion explosions blast intercepted interception rocket rockets air airstrike airstrikes reported reports
video footage moment shows sources local media according breaking urgent just killed injured""".split())


def merge_events(stories: list[Story], bcfg: dict, rcfg: dict, now: datetime | None = None) -> list[Story]:
    """Fast-moving events get worded differently by every Telegram channel, so they land in many small
    stories that each look single-source. Merge recent event stories that share 2+ specific words
    (e.g. "kingdom tower") so the corroboration count is real."""
    now = now or datetime.now(timezone.utc)
    events = _event_rx(bcfg)
    if not events:
        return stories
    tab_h = float(bcfg.get("tab_hours", 8))
    cand = [st for st in stories if (now - st.latest).total_seconds() / 3600 <= tab_h
            and events.search(" ".join(i.title + " " + i.summary[:300] for i in st.items))]
    toks = {id(st): set().union(*(tokens(i.title) for i in st.items)) - _GENERIC for st in cand}
    parent = {id(st): id(st) for st in cand}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a in range(len(cand)):
        for b in range(a + 1, len(cand)):
            ta, tb = toks[id(cand[a])], toks[id(cand[b])]
            shared = ta & tb
            if len(shared) >= 2 and len(shared) / max(1, min(len(ta), len(tb))) >= 0.4:
                parent[find(id(cand[b]))] = find(id(cand[a]))
    groups: dict[int, list[Story]] = {}
    for st in cand:
        groups.setdefault(find(id(st)), []).append(st)
    drop = set()
    for g in groups.values():
        if len(g) > 1:
            g.sort(key=lambda s: -s.score)
            for other in g[1:]:
                g[0].items.extend(other.items)
                drop.add(id(other))
    if drop:
        print(f"  · Breaking: merged {len(drop)} reworded reports of the same events")
        stories = score([s for s in stories if id(s) not in drop], rcfg, now)
    return stories


def mark_breaking(stories: list[Story], bcfg: dict, now: datetime | None = None) -> None:
    """Set st.breaking: 0 = normal, 1 = Breaking tab, 2 = also worth a phone alert."""
    now = now or datetime.now(timezone.utc)
    events = _event_rx(bcfg)
    places = _rx([r"\b(?:" + p + r")\b" for p in bcfg.get("watch_places", [])])
    novelty = _rx([r"\b(?:" + p + r")\b" for p in bcfg.get("novelty", [])])
    marker = _rx(bcfg.get("marker", []))
    if not events:
        return
    tab_h, push_h = float(bcfg.get("tab_hours", 8)), float(bcfg.get("push_hours", 3))
    tab_n, push_n = int(bcfg.get("tab_sources", 3)), int(bcfg.get("push_sources", 5))
    tg_n = int(bcfg.get("tab_telegram_channels", 2))
    for st in stories:
        st.breaking = 0
        age = (now - st.latest).total_seconds() / 3600
        if age > tab_h:
            continue
        heads = [i.title for i in st.items]
        text = " ".join(i.title + " " + i.summary[:300] for i in st.items)
        if not events.search(text):
            continue
        n = len(st.sources)
        is_new = bool(novelty and novelty.search(text))
        flagged = bool(marker and any(marker.search(h) or marker.search(i.summary[:40]) for h, i in zip(heads, st.items)))
        n_tg = len({i.source for i in st.items if i.kind == "telegram"})
        near = bool(places and places.search(text))  # an attack near home surfaces even from one raw report
        if n >= tab_n or n_tg >= tg_n or is_new or flagged or near:
            st.breaking = 1
            if age <= push_h and (n >= push_n or is_new or ((flagged or near) and n >= 2)):
                st.breaking = 2


def probe(items: list[Item], stories: list[Story], terms: list[str]) -> None:
    """Counts only (logs are public): how many items/stories mention a probe term, and how many are Breaking."""
    for t in terms or []:
        rx = re.compile(t, re.I)
        its = [i for i in items if rx.search(i.title + " " + i.summary)]
        sts = [s for s in stories if any(rx.search(i.title + " " + i.summary) for i in s.items)]
        tg = sum(1 for i in its if i.kind == "telegram")
        print(f"  · Probe {t!r}: {len(its)} items ({tg} Telegram), {len(sts)} stories, {sum(s.breaking > 0 for s in sts)} breaking")
        now = datetime.now(timezone.utc)
        for s in sts[:15]:
            txt = " ".join(i.title + " " + i.summary[:300] for i in s.items)
            words = sorted(w for w in ("attack", "attacked", "targeted", "hit", "struck", "drone", "missile", "explosion", "fire", "smoke", "intercept") if w in txt.lower())
            print(f"      age {(now - s.latest).total_seconds() / 3600:.1f}h, {len(s.sources)} src, br {s.breaking}, words {words}")
