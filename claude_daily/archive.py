"""Ten-day archive: every story the app has seen, so older posts stay findable with search.

Each hourly run adds the run's stories (full cards for the ones in the feed, a short version for
the rest) to data/archive.json, drops anything older than KEEP_DAYS, and publishes it as
archive.json next to feed.json: gzipped, then encrypted with the same password.
The archive survives between runs in the Actions cache; if the cache is gone, the last
published archive.json is downloaded and decrypted instead.
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

from .config import DATA_DIR
from .sports import settle, unwanted

KEEP_DAYS = 10
MAX_STORIES = 15000
FILE = DATA_DIR / "archive.json.gz"


def _key(card: dict) -> str:
    return card.get("url") or card.get("title", "")


def _slim(card: dict) -> dict:
    """What search and the pop-up need, without the long article text."""
    out = {k: card[k] for k in ("title", "url", "dek", "body", "full", "brief", "time", "tags", "kw", "score", "radar", "media") if card.get(k)}
    out["sources"] = [{k: s[k] for k in ("name", "url", "cls") if k in s} for s in card.get("sources", [])[:6]]
    if not card.get("brief"):  # short card: the story's own link is enough
        out["sources"] = [{k: s[k] for k in ("name", "cls") if k in s} for s in out["sources"][:4]]
    return out


def _decrypt(enc: dict, password: str) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    b = base64.b64decode
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=b(enc["salt"]), iterations=enc["iter"]).derive(password.encode())
    return AESGCM(key).decrypt(b(enc["iv"]), b(enc["ct"]), None)


def _load(password: str) -> list[dict]:
    if FILE.exists():
        try:
            return json.loads(gzip.decompress(FILE.read_bytes()))
        except Exception as e:
            print(f"  ! archive cache unreadable: {e}")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo or not password:
        return []
    owner, name = repo.split("/", 1)
    try:  # cache lost: start from the copy the app is serving
        with urllib.request.urlopen(f"https://{owner.lower()}.github.io/{name}/archive.json", timeout=30) as r:
            enc = json.loads(r.read())
        data = _decrypt(enc, password)
        return json.loads(gzip.decompress(data) if enc.get("z") else data)
    except Exception as e:
        print(f"  ! archive: no earlier copy ({e.__class__.__name__}), starting fresh")
        return []


def update(feed_cards: list[dict], other_cards: list[dict], password: str, words: dict | None = None, probe: list | None = None) -> list[dict]:
    """Merge this run's stories into the archive and return it, newest first."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    by_key: dict[str, dict] = {}
    for c in _load(password):
        tags = set(c.get("tags", []))
        if unwanted(c.get("title", ""), c.get("dek", ""), "sports" in tags):
            continue  # saved before the sports rules existed
        c["tags"] = sorted(settle(c.get("title", ""), tags))
        by_key[_key(c)] = c
    for c in other_cards:  # short versions: don't overwrite a fuller card kept from an earlier run
        k = _key(c)
        if k not in by_key or not (by_key[k].get("brief") and by_key[k].get("body")):
            by_key[k] = _slim(c)
    for c in feed_cards:
        if "magazine" in c.get("tags", []) or "literature" in c.get("tags", []):
            continue  # rebuilt every run from their own files
        by_key[_key(c)] = _slim(c)

    for k, w in (words or {}).items():  # hidden search words from the full text
        if k in by_key and w:
            by_key[k]["x"] = w

    def fresh(c):
        try:
            return datetime.fromisoformat(c["time"]) >= cutoff
        except Exception:
            return False

    kept = sorted((c for c in by_key.values() if fresh(c)), key=lambda c: c["time"], reverse=True)[:MAX_STORIES]
    DATA_DIR.mkdir(exist_ok=True)
    FILE.write_bytes(gzip.compress(json.dumps(kept, ensure_ascii=False).encode()))
    print(f"  · Archive: {len(kept)} stories from the last {KEEP_DAYS} days")
    for t in probe or []:  # counts only (logs are public)
        rx = re.compile(t, re.I)
        vis = sum(bool(rx.search(" ".join([c.get("title", ""), c.get("dek", ""), json.dumps(c.get("brief") or "")]))) for c in kept)
        print(f"  · Archive search {t!r}: {sum(bool(rx.search(c.get('x', ''))) or bool(rx.search(c.get('title', ''))) for c in kept)} stories findable ({vis} by headline/summary alone)")
    return kept
