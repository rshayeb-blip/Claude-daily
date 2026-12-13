"""Telegram access through your own account (MTProto user API, via Telethon).

The session file in data/ is your logged-in session: treat it like a password.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from .config import DATA_DIR, telegram_credentials, telegram_session_string
from .models import Item

TELEGRAM_LIMIT = 4096


def client():
    from telethon import TelegramClient

    api_id, api_hash, _ = telegram_credentials()
    session = telegram_session_string()
    if session:
        from telethon.sessions import StringSession
        return TelegramClient(StringSession(session), api_id, api_hash)
    DATA_DIR.mkdir(exist_ok=True)
    return TelegramClient(str(DATA_DIR / "claude_daily"), api_id, api_hash)


async def login() -> None:
    """Interactive first-time login: Telegram sends a code to your app."""
    _, _, phone = telegram_credentials()
    c = client()
    await c.start(phone=phone or None)  # prompts for phone/code/2FA password in the terminal
    me = await c.get_me()
    print(f"Logged in as {me.first_name} (@{me.username}). Session saved in data/.")
    await c.disconnect()


async def export_session() -> None:
    """Log in and print a session string to store as the TG_SESSION GitHub secret."""
    import shutil
    import subprocess
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    api_id, api_hash, phone = telegram_credentials()
    c = TelegramClient(StringSession(), api_id, api_hash)
    await c.start(phone=phone or None)
    me = await c.get_me()
    session = c.session.save()
    await c.disconnect()
    print(f"\nLogged in as {me.first_name}. This is your TG_SESSION secret.")
    print("It works like a password to your Telegram: paste it ONLY into GitHub secrets.\n")
    print(session)
    if shutil.which("termux-clipboard-set"):
        subprocess.run(["termux-clipboard-set"], input=session.encode(), check=False)
        print("\n(Copied to your clipboard.)")


def _title(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    if first.endswith(":") and len(first) < 90 and len(lines) > 1:  # 'Speaker:' line: add what they said
        first = first + " " + lines[1]
    if len(first) > 140:  # long first line: use its first sentence
        m = re.match(r"(.{30,140}?[.!?])\s", first + " ")
        first = m.group(1) if m else first[:137].rsplit(" ", 1)[0] + "…"
    return first


_SIG = re.compile(r"^\s*(?:[\W_]*\s*)?(?:@\w+|https?://\S+|t\.me/\S+|(?:join|follow|subscribe)\b.*)\s*$", re.I)


def _strip_sig(text: str) -> str:
    """Drop channel signature lines ('@Channel', 'Join us: t.me/...', bare links) from a post."""
    return "\n".join(ln for ln in text.splitlines() if not _SIG.match(ln)).strip()


def _media(m) -> str:
    if getattr(m, "video", None) or getattr(m, "gif", None) or getattr(m, "video_note", None):
        return "video"
    if getattr(m, "photo", None):
        return "photo"
    return ""


_EMO = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\uFE0F\u200D]+")
_GENERIC_HEAD = re.compile(r"^(breaking|urgent|update|just in|developing|now|watch|video|exclusive|alert|عاجل|متابعة)\b", re.I)
_CONT_END = re.compile(r"(\.\.\.|…|:|,|\(\d+/\d+\)|\b\d+/\d+)\s*$")
_CONT_START = re.compile(r"^(\.\.\.|…|\(?\d+/\d+\)?|part \d|cont(inued|\.)|and |but |[a-z])", re.I)


def _head(text: str) -> str:
    """A post's 'Speaker:' header line (e.g. 'Israeli Foreign Minister Yair Lapid:'), normalised; '' if none."""
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    h = _EMO.sub("", first).strip(" *_-")
    if not h.endswith(":") or len(h) > 120 or len(h.split()) < 2 or _GENERIC_HEAD.match(h):
        return ""
    return re.sub(r"\W+", " ", h).strip().lower()


def _continues(prev: dict, nxt: dict, gap_min: float) -> bool:
    """Is `nxt` the next part of the same speech/story as `prev` (same channel, posted right after)?"""
    if prev["gid"] and prev["gid"] == nxt["gid"]:
        return True  # one album
    if gap_min > 20:
        return False
    if prev["head"] and prev["head"] == nxt["head"]:
        return True  # same 'Speaker:' header repeated on each part
    return bool(_CONT_END.search(prev["text"]) and _CONT_START.match(nxt["text"].lstrip()))


def _join_parts(posts: list[dict]) -> list[dict]:
    """Join back-to-back parts of one speech or story into a single post (oldest first)."""
    out: list[dict] = []
    for p in sorted(posts, key=lambda x: x["date"]):
        if out and _continues(out[-1]["last"], p, (p["date"] - out[-1]["last"]["date"]).total_seconds() / 60):
            cur = out[-1]
            text = p["text"]
            if cur["head"] and p["head"] == cur["head"]:  # don't repeat the speaker line
                text = text.split("\n", 1)[1].strip() if "\n" in text else ""
            if text:
                cur["text"] += "\n\n" + text
            cur["media"] = cur["media"] or p["media"]
            cur["views"] = max(cur["views"] or 0, p["views"] or 0) or None
            cur["parts"] += 1
            cur["last"] = p
        else:
            out.append({**p, "parts": 1, "last": p})
    return out


def _link(entity, msg_id: int) -> str:
    if getattr(entity, "username", None):
        return f"https://t.me/{entity.username}/{msg_id}"
    return f"https://t.me/c/{entity.id}/{msg_id}"


async def fetch(cfg: dict, lookback_hours: int) -> list[Item]:
    tcfg = cfg.get("telegram", {})
    since = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    exclude = {e.lower().lstrip("@") for e in tcfg.get("exclude", [])}
    limit = int(tcfg.get("max_posts_per_channel", 100))
    weight = float(tcfg.get("source_weight", 1.0))
    items: list[Item] = []
    joined = 0

    c = client()
    await c.connect()
    if not await c.is_user_authorized():
        raise SystemExit("Not logged in to Telegram yet. Run: python -m claude_daily login")
    try:
        entities = []
        if tcfg.get("include_all_channels", True):
            async for d in c.iter_dialogs():
                ent = d.entity
                if d.is_channel and getattr(ent, "broadcast", False):
                    entities.append(ent)
        for extra in tcfg.get("extra", []):
            try:
                entities.append(await c.get_entity(extra))
            except Exception as e:
                print(f"  ! could not open extra channel {extra}: {e}")

        seen = set()
        for ent in entities:
            if ent.id in seen:
                continue
            seen.add(ent.id)
            name = getattr(ent, "title", "") or getattr(ent, "username", "")
            if name.lower() in exclude or (getattr(ent, "username", "") or "").lower() in exclude:
                continue
            posts = []
            async for m in c.iter_messages(ent, limit=limit):
                if m.date < since:
                    break
                text = _strip_sig((m.message or "").strip())
                media = _media(m)
                if not text and not media:
                    continue
                posts.append({"id": m.id, "date": m.date, "text": text, "media": media, "views": getattr(m, "views", None),
                              "gid": getattr(m, "grouped_id", None), "head": _head(text)})
            for p in _join_parts(posts):
                text = p["text"]
                if len(re.sub(r"[^\w]+", "", text)) < 25 and not p["media"]:
                    continue  # nothing to read and nothing to watch
                if not text:
                    continue  # media-only post with no caption at all
                joined += p["parts"] > 1
                items.append(Item(
                    source=name, kind="telegram", title=_title(text), url=_link(ent, p["id"]),
                    published=p["last"]["date"], summary=text[:500], body=text[:12000], lean="telegram", stance="",
                    weight=weight, views=p["views"], media=p["media"], parts=p["parts"],
                ))
    finally:
        await c.disconnect()
    print(f"  · Telegram: joined {joined} multi-part posts (speeches/threads) into single cards")
    return items


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > limit and cur:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{block}" if cur else block
    if cur:
        parts.append(cur)
    return parts


async def send_to_saved(text: str) -> None:
    c = client()
    await c.connect()
    if not await c.is_user_authorized():
        raise SystemExit("Not logged in to Telegram yet. Run: python -m claude_daily login")
    try:
        for part in split_message(text):
            await c.send_message("me", part, parse_mode="html", link_preview=False)
    finally:
        await c.disconnect()
