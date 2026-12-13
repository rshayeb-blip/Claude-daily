"""Optional AI briefings for the cards: summary, key points, why it matters.

Runs only when ANTHROPIC_API_KEY is set. Each story is summarised once and cached in
data/ai_cache.json, so a story that stays in the feed across runs costs nothing extra.
"""
from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor

from .config import DATA_DIR, load_env
from .models import Story

CACHE_FILE = DATA_DIR / "ai_cache.json"
MAX_CACHE = 3000

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "why_it_matters": {"type": "string"},
    },
    "required": ["summary", "key_points", "why_it_matters"],
    "additionalProperties": False,
}

SYSTEM = (
    "You write short news briefings for a phone card, from the reports given. "
    "Use only facts in the reports; attribute contested claims to the outlet that made them "
    "(e.g. 'per Al Jazeera', 'Israel's military says'). Plain English, no hype.\n"
    "summary: 2-3 sentences on what happened.\n"
    "key_points: 2-4 short bullets with the concrete specifics (numbers, names, places, dates). "
    "If outlets disagree or frame it differently, one bullet says how.\n"
    "why_it_matters: one sentence on the consequence or context."
)


def story_key(st: Story) -> str:
    urls = sorted(i.url for i in st.items)
    return hashlib.sha1((st.lead.title + "|" + (urls[0] if urls else "")).encode()).hexdigest()[:16]


def _material(st: Story) -> str:
    parts = []
    for it in st.items[:6]:
        text = it.body or it.summary
        parts.append(f"### {it.source} ({it.lean})\nHeadline: {it.title}\n{text[:6000 if it.parts > 1 else 1800]}")
    return "\n\n".join(parts)


def _load() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text())
    except Exception:
        return {}


def _call(client, model: str, effort: str, material: str) -> dict | None:
    import anthropic

    kwargs = dict(
        model=model, max_tokens=4000, system=SYSTEM,
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": material}],
    )
    try:
        # Server-side fallback: if the model declines (e.g. graphic war reporting), another model retries.
        resp = client.beta.messages.create(**kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    except (TypeError, anthropic.BadRequestError):
        resp = client.messages.create(**kwargs)
    if resp.stop_reason in ("refusal", "max_tokens"):
        return None
    text = next((b.text for b in resp.content if b.type == "text"), "")
    return json.loads(text)


def briefings(stories: list[Story], cfg: dict) -> dict[str, dict]:
    load_env()
    acfg = cfg.get("ai", {})
    if not acfg.get("enabled", True) or not os.environ.get("ANTHROPIC_API_KEY"):
        return {}
    try:
        import anthropic
    except ImportError:
        print("  ! AI briefings: the anthropic package is not installed")
        return {}

    cache = _load()
    top = stories[: int(acfg.get("max_stories", 40))]
    todo = [(story_key(s), s) for s in top if story_key(s) not in cache]
    client = anthropic.Anthropic()
    model, effort = acfg.get("model", "claude-opus-5-5"), acfg.get("effort", "low")

    def work(pair):
        key, st = pair
        try:
            return key, _call(client, model, effort, _material(st))
        except Exception as e:
            print(f"  ! AI briefing failed for '{st.lead.title[:60]}': {type(e).__name__}: {e}")
            return key, None

    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key, result in pool.map(work, todo):
            if result:
                cache[key] = result
                done += 1
    print(f"  · AI briefings: {done} new, {len(top) - len(todo)} from cache")

    if len(cache) > MAX_CACHE:  # keep the file small: drop the oldest entries
        cache = dict(list(cache.items())[-MAX_CACHE:])
    DATA_DIR.mkdir(exist_ok=True)
    CACHE_FILE.write_text(json.dumps(cache))
    return {k: cache[k] for k in (story_key(s) for s in top) if k in cache}
