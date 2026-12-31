"""Build the swipe-card web app: a static shell (site/) plus the day's stories as feed.json.

If FEED_PASSWORD is set, feed.json is encrypted (AES-GCM, key from PBKDF2-SHA256) so the
page can live on a public URL while only someone with the password can read the stories.
"""
from __future__ import annotations

import base64
import gzip
import re
import json
import os
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT, load_env
from .models import Story
from .rank import tokens
from .sports import settle

PBKDF2_ITERATIONS = 250_000


def _cls(item) -> str:
    return "telegram" if item.kind == "telegram" else (item.stance or "other")


_LEB = re.compile(r"\b(leban\w*|beirut\w*|hezbollah|hizbullah|litani|nabatieh|sidon|saida|baalbek|bekaa|dahieh|dahiyeh|aoun|berri|nawaf salam|unifil|marjayoun|bint jbeil|naqoura)\b|لبنان|اللبناني|بيروت|حزب الله|الضاحية|الجنوب اللبناني|صيدا|صور|بعلبك|البقاع", re.I)
_FOOT = re.compile(r"\b(football|soccer|premier league|la liga|serie a|bundesliga|ligue 1|champions league|europa league|uefa|fifa|world cup|"
                   r"liverpool|arsenal|chelsea|tottenham|man(chester)? (united|city|utd)|newcastle|aston villa|barcelona|bar[cç]a|real madrid|"
                   r"atletico|atleti|bayern|juventus|inter milan|ac milan|psg|anfield|salah|lfc|transfer|striker|midfielder|goalkeeper|penalty|hat-?trick|ballon d.or|players? of the year|goals?|cup final|derby)\b", re.I)

# AI tab: the headline has to be about AI. Upper-case terms are matched case-sensitively so "ai" inside names doesn't count.
_AI_CS = re.compile(r"\b(AI|A\.I\.|AGI|LLMs?|GPT-?\d*\w*|xAI|GenAI)\b")
_AI = re.compile(r"\b(artificial intelligence|generative|chatbots?|chatgpt|openai|anthropic|deepmind|machine learning|neural net\w*|"
                 r"large language models?|superintelligen\w*|deepfakes?|copilot|grok|perplexity|mistral ai|scale ai|hugging ?face|"
                 r"sam altman|altman|dario amodei|demis hassabis|alexandr wang|mustafa suleyman|jensen huang|nvidia|data cent(er|re)s?|"
                 r"humanoid robots?|robotaxis?|self-driving|autonomous (cars?|vehicles?|agents?)|ai agents?)\b", re.I)


def is_ai(title: str) -> bool:
    return bool(_AI_CS.search(title) or _AI.search(title))


_AI_CHANNEL = re.compile(r"\b(AI|GPT|ChatGPT|Gemini|OpenAI|Claude|LLM|Artificial Intelligence)\b", re.I)
AI_CHANNEL_POSTS = [0]


def _ai_by_source(st) -> bool:
    """An AI outlet or AI Telegram channel whose post talks about AI in its opening lines,
    even if the headline doesn't ("Bill Gates: we will see a huge number of cyberattacks...")."""
    for it in st.items:
        if it.stance == "ai" or (it.kind == "telegram" and _AI_CHANNEL.search(it.source)):
            if is_ai((it.body or it.summary)[:500]):
                AI_CHANNEL_POSTS[0] += 1
                return True
    return False


from collections import Counter
_LEB_WHY: Counter = Counter()


def _about_lebanon(st, from_leb: bool) -> bool:
    """Lebanon has to be the subject: named in the lead headline, or (for a Lebanese outlet or a
    headline-less Telegram post) in the lead's opening line. A passing mention further down, or in
    another outlet's copy, doesn't count."""
    lead = st.lead
    if _LEB.search(lead.title):
        _LEB_WHY["headline"] += 1
        return True
    opening = re.split(r"(?<=[.!?\n])\s", lead.summary.strip(), maxsplit=1)[0][:220]
    short_head = len(lead.title.split()) < 6
    ok = (from_leb or short_head) and bool(_LEB.search(opening))
    _LEB_WHY["opening line" if ok else ("rejected, Lebanese outlet" if from_leb else "rejected, passing mention")] += bool(ok or from_leb or _LEB.search(lead.summary))
    return ok


def _tags(st, srcs) -> list[str]:
    """Source kinds, but Lebanon and Football go by what the story is about, not by who published it."""
    tags = {s["cls"] for s in srcs}
    from_leb = "lebanon" in tags
    tags.discard("lebanon")
    is_foot = bool(_FOOT.search(st.lead.title))
    if (from_leb or tags & {"critical", "factual", "other", "telegram"}) and _about_lebanon(st, from_leb):
        tags.add("lebanon")
    elif from_leb and not tags:
        tags.add("factual")  # a Lebanese outlet's other non-Lebanon story: regular news
    tags = settle(st.lead.title, tags)
    if is_foot and "sports" in tags:
        tags.add("football")
    if "football" in tags:
        tags.add("sports")
        if not is_foot:
            tags.discard("football")  # a football outlet's non-football item
    ai = is_ai(st.lead.title) or _ai_by_source(st)
    if "ai" in tags and not ai:
        tags.discard("ai")  # an AI search hit that isn't really about AI: plain tech
        tags.add("tech")
    elif ai and not tags & {"literature", "magazine", "sports", "fitness"}:
        tags.add("ai")
    return sorted(tags)


# Author/newsletter boilerplate that is never news ("I did not use AI to write this...", "Subscribe...").
_BOILER = re.compile(r"[^.!?\n]*(did not use AI|didn.t use AI|forgive any (errors|typos)|\bsubscribe\b|paid subscri|share this post|leave a comment|"
                     r"thanks for reading|support (my|our|this) (work|newsletter)|become a (paid )?(member|supporter)|this post is (public|free)|"
                     r"follow us on|join (our|us on)|sign up for)[^.!?\n]*[.!?)]*\)?", re.I)
_VIDEO = re.compile(r"\b(videos? (below|above|here)|watch (the |this )?(video|clip|footage)|footage (below|above|shows)|in the (video|clip)s? below|see (the )?(video|footage|clip))", re.I)


# Database / index pages that search feeds sometimes return (WHO indicator pages, country lists, regional-office stubs).
_JUNK_TITLE = re.compile(r"displaying indicators|sub[- ]?national units|data portal|country profile|indicator metadata|"
                         r"\| ?OMS ?\||bureau r[ée]gional|regional office for|^(country|region)s?:|global health observatory|"
                         r"\bdashboard\b|^page not found|^index of\b", re.I)


def is_junk_page(item) -> bool:
    if _JUNK_TITLE.search(item.title):
        return True
    if item.kind == "telegram":
        return False  # some channels post in all caps; that's style, not a data page
    text = (item.body or item.summary)[:600]
    letters = [c for c in text if c.isalpha()]
    return len(letters) > 120 and sum(c.isupper() for c in letters) / len(letters) > 0.6  # a shouted list of countries/names


def deboiler(text: str) -> str:
    return re.sub(r"[ \t]{2,}", " ", _BOILER.sub("", text)).strip(" \n")


def _text(item) -> str:
    """The fullest text we have for an item, without its headline repeated."""
    text = item.body if len(item.body) > len(item.summary) else item.summary
    if text.startswith(item.title):  # Telegram posts and some feeds repeat the headline
        text = text[len(item.title):].lstrip(" .:-\n")
    return deboiler(text)


def _media(st) -> dict | None:
    """Video or photos to show: the Telegram post itself, or an article that says its videos are below."""
    for it in st.items:
        if it.media:
            return {"kind": it.media, "url": it.url, "where": "telegram" if it.kind == "telegram" else "article"}
    for it in st.items:
        if _VIDEO.search(it.body or it.summary):
            return {"kind": "video", "url": it.url, "where": "article"}
    return None


_PICTO = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\u2190-\u21FF\u2B00-\u2BFF\uFE0F\u200D]+")


def clean_title(t: str) -> str:
    """Headlines without emoji, flags or 'BREAKING:' style prefixes."""
    t = _PICTO.sub("", t)
    t = re.sub(r"^\s*(breaking|urgent|just in|update|exclusive)\s*[:|\-–]+\s*", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -–|:•*")


def dek(text: str, n: int = 230) -> str:
    """A short, punchy summary: the first sentence or two."""
    text = _PICTO.sub("", re.sub(r"\s+", " ", text)).strip()
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“‘])", text)
    out = ""
    for snt in sents:
        if out and len(out) + len(snt) > n:
            break
        out = (out + " " + snt).strip()
        if len(out) >= 120:
            break
    return out if len(out) <= n + 40 else _trim(out, n)


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", clean_title(t).lower()).strip()


def dedupe(stories: list[Story]) -> list[Story]:
    """Second, stricter pass against repeats: once article text is in, fold together stories
    that share a link, the same headline, or a similar headline plus similar opening text.
    Keeps the order (best first) and merges later copies into the earlier story."""
    out: list[tuple[Story, set, set, set, set]] = []
    merged = 0
    for st in stories:
        urls = {i.url for i in st.items}
        heads = {_norm(i.title) for i in st.items}
        tt = tokens(st.lead.title)  # lead headline only: a union over many items would match almost anything
        bt = set(list(tokens(" ".join(_text(i)[:400] for i in st.items[:2])))[:80])
        home = None
        for o in out:
            if urls & o[1] or heads & o[2]:
                home = o
                break
            if tt and o[3]:
                shared = len(tt & o[3])
                st_ = shared / min(len(tt), len(o[3]))
                sb = len(bt & o[4]) / max(1, min(len(bt), len(o[4]))) if bt and o[4] else 0.0
                if (st_ >= 0.6 and shared >= 3) or (st_ >= 0.25 and shared >= 2 and sb >= 0.5):
                    home = o
                    break
        if home:
            home[0].items.extend(i for i in st.items if i.url not in home[1])
            home[0].breaking = max(getattr(home[0], "breaking", 0), getattr(st, "breaking", 0))
            home[1].update(urls); home[2].update(heads)
            merged += 1
        else:
            out.append((st, set(urls), set(heads), set(tt), set(bt)))
    print(f"  · Dedupe: merged {merged} repeated stories")
    return [o[0] for o in out]


_SENT = re.compile(r"(?<=[.!?])[\"”’]?\s+(?=[A-Z\"“‘])")


def auto_brief(st, body: str) -> dict | None:
    """A free, no-AI briefing: the outlet's own summary as the hook, plus the next few
    informative sentences of the article as key points."""
    lead_sum = max((deboiler(i.summary) for i in st.items if len(i.summary) > 60 and not i.summary.startswith(i.title)),
                   key=len, default="")
    summary = dek(lead_sum, 260) if lead_sum else dek(body, 260)
    if not summary:
        return None
    seen = set(tokens(summary))
    points = []
    for snt in _SENT.split(body):
        snt = snt.strip()
        if not (60 <= len(snt) <= 240) or snt in summary:
            continue
        t = set(tokens(snt))
        if not t or len(t & seen) / len(t) > 0.6:  # skip sentences that repeat the summary
            continue
        points.append(snt)
        seen |= t
        if len(points) == 3:
            break
    return {"summary": summary, "key_points": points, "why_it_matters": ""}


def _trim(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[:n]
    end = max(cut.rfind(". "), cut.rfind("\n"))
    return (cut[: end + 1] if end > n * 0.6 else cut.rstrip() + "…").strip()


def feed(stories: list[Story], top: int, briefs: dict | None = None) -> dict:
    from .ai import story_key

    briefs = briefs or {}
    # Top stories overall, plus the best 40 of each kind so every filter has something in it.
    chosen = stories[:top] + [s for s in stories[top:] if getattr(s, "breaking", 0)]  # breaking stories always make it in
    picked = {id(x) for x in chosen}
    per_kind: dict[str, int] = {}
    for st in stories[top:]:
        kinds = {_cls(i) for i in st.items}
        if any(per_kind.get(k, 0) < 70 for k in kinds) and id(st) not in picked:  # extra candidates; thin ones are dropped below
            chosen.append(st)
            picked.add(id(st))
            for k in kinds:
                per_kind[k] = per_kind.get(k, 0) + 1
    for st in chosen[:top]:
        for k in {_cls(i) for i in st.items}:
            per_kind[k] = per_kind.get(k, 0)
    if os.environ.get("CLAUDE_DAILY_NO_ENRICH") != "1":
        from .enrich import enrich
        enrich([i for st in chosen for i in st.items[:3]])
    chosen = dedupe(chosen)
    # Keep every top story, but fill each tab only with stories we can actually summarise.
    head = {id(s) for s in chosen[:top]}
    kept, per_kind = [s for s in chosen if id(s) in head or getattr(s, "breaking", 0)], {}
    keep_ids = {id(s) for s in kept}
    for st in [s for s in chosen if id(s) not in keep_ids]:
        kinds = {_cls(i) for i in st.items}
        if any(len(_text(i)) >= 80 for i in st.items) and any(per_kind.get(k, 0) < 40 for k in kinds):
            kept.append(st)
            for k in kinds:
                per_kind[k] = per_kind.get(k, 0) + 1
    chosen = kept
    out = []
    for st in chosen:
        lead = st.lead
        seen, srcs, angles = set(), [], []
        for it in st.items:
            if it.source in seen:
                continue
            seen.add(it.source)
            srcs.append({"name": it.source, "url": it.url, "cls": _cls(it), "lean": it.lean})
            if it is not lead and it.title.lower() != lead.title.lower() and len(angles) < 4:
                angles.append({"name": it.source, "title": it.title, "url": it.url, "cls": _cls(it)})
        body = max((_text(i) for i in st.items), key=len, default="")
        # a Telegram post, or a speech/thread joined from several posts: show all of it
        full = any(i.parts > 1 or i.kind == "telegram" for i in st.items) and len(body) > 200
        brief = briefs.get(story_key(st)) or auto_brief(st, body)
        out.append({
            "title": clean_title(lead.title) or lead.title, "url": lead.url, "body": body[:12000] if full else _trim(body, 6000), "full": full,
            "dek": dek(body) if body else "",
            "brief": brief, "angles": angles,
            "time": st.latest.isoformat(), "sources": srcs, "score": round(st.score, 4),
            "kw": sorted(tokens(" ".join(i.title for i in st.items)))[:25],
            "tags": _tags(st, srcs),
            # Two+ hidden-angle signals (e.g. dormant wallets + panic, or a federal directive + sell-off) = "Under the radar"
            "radar": len(getattr(st, "angles", [])) >= 2,
            "breaking": getattr(st, "breaking", 0) > 0,
            "media": _media(st),
        })
    print(f"  · AI tab: {sum('ai' in o['tags'] for o in out)} stories ({AI_CHANNEL_POSTS[0]} via AI channels/outlets)")
    print("  · Lebanon tab check: " + ", ".join(f"{k} {v}" for k, v in sorted(_LEB_WHY.items())))
    cov: dict[str, list[int]] = {}
    for o in out:
        for t in o["tags"]:
            c = cov.setdefault(t, [0, 0, 0])
            c[0] += 1
            c[1] += bool(o["brief"] and o["brief"]["summary"])
            c[2] += bool(o["brief"] and o["brief"]["key_points"])
    print("  · Popups (stories / with summary / with key points): " + ", ".join(f"{k} {a}/{b}/{c}" for k, (a, b, c) in sorted(cov.items())))
    return {"generated": datetime.now(timezone.utc).isoformat(), "stories": out + magazine_cards() + _literature()}


MAGAZINE_DIR = ROOT / "content" / "magazines"
MAGAZINE_DAYS = 60


def magazine_cards() -> list[dict]:
    """Card-style summaries of magazine issues, dropped in content/magazines/*.json.

    File format: {"magazine": "...", "issue": "December 2026", "date": "2026-12-01",
                  "stories": [{"title", "summary", "key_points": [...], "why_it_matters",
                               "details" (optional longer text), "section" (optional), "url" (optional)}]}
    """
    from datetime import timedelta

    cutoff = datetime.now(timezone.utc) - timedelta(days=MAGAZINE_DAYS)
    out = []
    files = sorted(MAGAZINE_DIR.glob("*.json")) + sorted(MAGAZINE_DIR.glob("*.json.sealed"))
    if any(f.suffix == ".sealed" for f in files) and not os.environ.get("MAGAZINE_KEY"):
        print("  ! Magazines: MAGAZINE_KEY secret not set, sealed issues skipped")
    for f in files:
        try:
            if f.suffix == ".sealed":
                if not os.environ.get("MAGAZINE_KEY"):
                    continue
                from .sealed import open_sealed
                issue = json.loads(open_sealed(json.loads(f.read_text())))
            else:
                issue = json.loads(f.read_text(encoding="utf-8"))
            when = datetime.fromisoformat(issue.get("date", "")).replace(tzinfo=timezone.utc)
        except Exception as e:
            print(f"  ! magazine file {f.name}: {e}")
            continue
        if when < cutoff:
            continue
        label = " · ".join(x for x in (issue.get("magazine"), issue.get("issue")) if x)
        for st in issue.get("stories", []):
            if not st.get("title"):
                continue
            url = st.get("url") or issue.get("url") or ""
            name = label + (f" · {st['section']}" if st.get("section") else "")
            out.append({
                "title": st["title"], "url": url, "body": st.get("details", ""), "dek": st.get("summary", ""),
                "brief": {"summary": st.get("summary", ""), "key_points": st.get("key_points", []),
                          "why_it_matters": st.get("why_it_matters", "")},
                "angles": [], "time": when.isoformat(),
                "sources": [{"name": name, "url": url, "cls": "magazine", "lean": "magazine"}],
                "score": 0.5, "kw": sorted(tokens(st["title"]))[:25], "tags": ["magazine"],
            })
    if out:
        print(f"  · Magazines: {len(out)} stories")
    return out


def _literature() -> list[dict]:
    try:
        from .literature import passages
        return passages()
    except Exception as e:  # never let the reading corner break the news build
        print(f"  ! literature: {e}")
        return []


_SWORD = re.compile(r"[^\W_]{3,}")


def search_words(st, cap: int = 160) -> str:
    """Every distinct word of the story's full text (all outlets), so search finds names buried deep in a post."""
    text = " ".join(f"{i.title} {i.summary} {i.body}" for i in st.items).lower()
    seen: dict[str, None] = {}
    for w in _SWORD.findall(text):
        if w not in seen and not w.isdigit():
            seen[w] = None
            if len(seen) >= cap * 4:
                break
    # rarer (longer) words first: names and places matter more than "said" or "with"
    return " ".join(sorted(seen, key=len, reverse=True)[:cap])


def light_card(st) -> dict:
    """A short card for a story that didn't make today's feed, kept in the 10-day archive for search."""
    lead = st.lead
    seen, srcs = set(), []
    for it in st.items:
        if it.source not in seen:
            seen.add(it.source)
            srcs.append({"name": it.source, "url": it.url, "cls": _cls(it), "lean": it.lean})
    body = max((_text(i) for i in st.items), key=len, default="")
    saved = dict(_LEB_WHY)
    tags = _tags(st, srcs)
    _LEB_WHY.clear(); _LEB_WHY.update(saved)  # keep the Lebanon log line about the feed only
    # Telegram posts (and speeches joined from several posts) keep their whole text; articles keep a longer excerpt
    full = any(i.kind == "telegram" or i.parts > 1 for i in st.items) and len(body) > 200
    return {"title": clean_title(lead.title) or lead.title, "url": lead.url, "dek": dek(body, 170) if body else "",
            "body": body[:8000] if full else _trim(body, 3000), "full": full,
            "time": st.latest.isoformat(), "sources": [{k: x[k] for k in ("name", "cls")} for x in srcs[:4]], "score": round(st.score, 4),
            "tags": tags,
            "radar": len(getattr(st, "angles", [])) >= 2, "media": _media(st)}


def encrypt(payload: bytes, password: str) -> dict:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    salt, iv = secrets.token_bytes(16), secrets.token_bytes(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERATIONS).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, payload, None)  # ciphertext || 16-byte tag, as WebCrypto expects
    b64 = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "iter": PBKDF2_ITERATIONS, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def build_site(stories: list[Story], top: int, out_dir: Path, briefs: dict | None = None, probe: list | None = None) -> Path:
    load_env()
    password = os.environ.get("FEED_PASSWORD", "").strip()
    if os.environ.get("GITHUB_ACTIONS") and not password:
        print("FEED_PASSWORD secret not set: not publishing the card app (it would be readable by anyone).")
        return out_dir / "index.html"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    shutil.copytree(ROOT / "site", out_dir)
    fd = feed(stories, top, briefs)
    from . import mail
    mail.save_feed(fd)  # plain copy for the morning email; stays on the build machine
    data = json.dumps(fd, ensure_ascii=False).encode()
    body = encrypt(data, password) if password else {"v": 0, "plain": json.loads(data)}
    (out_dir / "feed.json").write_text(json.dumps(body), encoding="utf-8")
    # 10-day archive for search and "Earlier" (gzipped before encrypting: it is large)
    from . import archive
    in_feed = {s.get("url") or s.get("title") for s in fd["stories"]}
    others = [light_card(st) for st in stories if (st.lead.url or st.lead.title) not in in_feed]
    words = {(st.lead.url or st.lead.title): search_words(st) for st in stories}
    arc = archive.update(fd["stories"], others, password, words, probe)
    raw = gzip.compress(json.dumps(arc, ensure_ascii=False).encode())
    abody = dict(encrypt(raw, password), z=1) if password else {"v": 0, "z": 0, "plain": arc}
    (out_dir / "archive.json").write_text(json.dumps(abody), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("")
    return out_dir / "index.html"
