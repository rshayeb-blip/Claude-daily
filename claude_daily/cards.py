"""Build the swipe-card web app: a static shell (site/) plus the day's stories as feed.json.

If FEED_PASSWORD is set, feed.json is encrypted (AES-GCM, key from PBKDF2-SHA256) so the
page can live on a public URL while only someone with the password can read the stories.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT, load_env
from .models import Story

PBKDF2_ITERATIONS = 250_000


def _cls(item) -> str:
    return "telegram" if item.kind == "telegram" else (item.stance or "other")


def feed(stories: list[Story], top: int) -> dict:
    out = []
    for st in stories[:top]:
        lead = st.lead
        seen, srcs = set(), []
        for it in st.items:
            if it.source in seen:
                continue
            seen.add(it.source)
            srcs.append({"name": it.source, "url": it.url, "cls": _cls(it), "lean": it.lean})
        summary = lead.summary or ""
        if summary.startswith(lead.title):  # Telegram posts and some feeds repeat the headline
            summary = summary[len(lead.title):].lstrip(" .:-\n")
        out.append({
            "title": lead.title, "url": lead.url, "summary": summary[:600],
            "time": st.latest.isoformat(), "sources": srcs,
            "tags": sorted({s["cls"] for s in srcs}),
        })
    return {"generated": datetime.now(timezone.utc).isoformat(), "stories": out}


def encrypt(payload: bytes, password: str) -> dict:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    salt, iv = secrets.token_bytes(16), secrets.token_bytes(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERATIONS).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, payload, None)  # ciphertext || 16-byte tag, as WebCrypto expects
    b64 = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "iter": PBKDF2_ITERATIONS, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def build_site(stories: list[Story], top: int, out_dir: Path) -> Path:
    load_env()
    password = os.environ.get("FEED_PASSWORD", "").strip()
    if os.environ.get("GITHUB_ACTIONS") and not password:
        print("FEED_PASSWORD secret not set: not publishing the card app (it would be readable by anyone).")
        return out_dir / "index.html"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    shutil.copytree(ROOT / "site", out_dir)
    data = json.dumps(feed(stories, top), ensure_ascii=False).encode()
    body = encrypt(data, password) if password else {"v": 0, "plain": json.loads(data)}
    (out_dir / "feed.json").write_text(json.dumps(body), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("")
    return out_dir / "index.html"
