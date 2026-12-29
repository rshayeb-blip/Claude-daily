"""Morning email: the best of the app's stories, sent once a day through Gmail.

The build leaves the day's stories in output/mail_feed.json (never published). `python -m claude_daily email`
then sends the first email after email.send_at (Dubai time), and remembers the date in data/email_sent.json,
so it doesn't depend on one exact scheduled run. A failed send is tried again by the next hourly run.

Needs three secrets: EMAIL_USER (the Gmail address that sends), EMAIL_APP_PASSWORD (a Google app password)
and EMAIL_TO. The repo and its logs are public, so nothing here prints an address or a story.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from html import escape
from zoneinfo import ZoneInfo

from . import casing
from .config import DATA_DIR, OUTPUT_DIR, load_env

APP_URL = "https://rshayeb-blip.github.io/Claude-daily/"
FEED_FILE = OUTPUT_DIR / "mail_feed.json"
SENT_FILE = DATA_DIR / "email_sent.json"
KEEP_DAYS = 60  # remember sent stories this long (magazine issues stay in the app for 60 days)

# Same order and names as the app's tabs; the first match is the story's topic.
SECTIONS = [("lebanon", "Lebanon"), ("football", "Football"), ("ai", "AI"), ("magazine", "Magazines"), ("fitness", "Health"),
            ("industry", "Business"), ("finance", "Finance"), ("sports", "Sports"), ("tech", "Tech & science"), ("life", "Life")]
TAB_ORDER = ["World", "Lebanon", "AI", "Business", "Finance", "Health", "Tech & science", "Magazines", "Football", "Sports"]
NOT_ON_TOP = ("Football", "Sports", "Magazines", "Health", "Life")  # the big cards are for hard news; these stay in their rows

INK, MUTED, LINE, BG = "#1b1d2a", "#6b7090", "#e4e6f0", "#f4f5f9"
ACCENT, RED, AMBER, SOFT = "#3a36b8", "#b41e32", "#b0700a", "#f3f4fa"
FONT = "font-family:'Segoe UI',Arial,sans-serif;"
TABLE = 'role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'


# ---- choosing the stories ----

def topic(s: dict) -> str:
    return next((name for tag, name in SECTIONS if tag in s["tags"]), "World")


def _id(s: dict) -> str:
    return hashlib.sha256((s.get("url") or s["title"]).encode()).hexdigest()[:16]


def _summary(s: dict) -> str:
    return ((s.get("brief") or {}).get("summary") or s.get("dek") or "").strip()


def pick(stories: list[dict], cfg: dict, sent_ids: set[str], now: datetime) -> dict:
    """{"top": detailed cards, "radar": under-the-radar rows, "tabs": [(tab, rows)]}, with no story twice."""
    fresh = now - timedelta(hours=float(cfg.get("lookback_hours", 24)))
    pool = []
    for s in stories:
        if "literature" in s["tags"] or _id(s) in sent_ids:
            continue
        # a magazine issue carries its cover date, so its stories count until they've been sent once
        if "magazine" not in s["tags"] and datetime.fromisoformat(s["time"]) < fresh:
            continue
        pool.append(s)
    pool.sort(key=lambda s: (bool(s.get("breaking")), s["score"]), reverse=True)

    used: set[int] = set()

    def take(cands, n: int, per_topic: int | None = None) -> list[dict]:
        out, count = [], {}
        for s in cands:
            t = topic(s)
            if len(out) == n:
                break
            if id(s) in used or (per_topic and count.get(t, 0) >= per_topic):
                continue
            count[t] = count.get(t, 0) + 1
            used.add(id(s))
            out.append(s)
        return out

    hard = [s for s in pool if topic(s) not in NOT_ON_TOP]
    top = take([s for s in hard if len(_summary(s)) >= 60], int(cfg.get("top_stories", 7)), int(cfg.get("max_per_topic", 2)))
    radar = take([s for s in hard if s.get("radar")], int(cfg.get("radar_stories", 4)))
    n = int(cfg.get("per_tab", 2))
    tabs = [(t, take([s for s in pool if topic(s) == t], n)) for t in TAB_ORDER]
    return {"top": top, "radar": radar, "tabs": [(t, rows) for t, rows in tabs if rows], "pool": pool}


def normal_case(chosen: list[dict], stories: list[dict]) -> None:
    """No all-caps text in the email: some channels write whole headlines in capitals."""
    usual = casing.learn(t for s in stories for t in (s.get("body"), s.get("dek")))
    fix = lambda t: casing.calm(t, usual)
    for s in chosen:
        s["title"], s["dek"] = fix(s["title"]), fix(s.get("dek") or "")
        s["sources"] = [dict(x, name=fix(x["name"])) for x in s["sources"]]
        if s.get("brief"):
            b = s["brief"]
            s["brief"] = dict(b, summary=fix(b.get("summary") or ""), key_points=[fix(k) for k in b.get("key_points") or []],
                              why_it_matters=fix(b.get("why_it_matters") or ""))


# ---- drawing it (tables and inline styles only: Outlook ignores most other CSS) ----

_FIGURE = re.compile(r"[$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:trillion|billion|million|tn|bn|mn|[mk])\b)?|\b\d[\d,]*(?:\.\d+)?\s?%", re.I)
_UNIT = {"trillion": "tn", "billion": "bn", "million": "m", "mn": "m"}


def figure(title: str) -> str:
    """The money or percent figure in a headline ("$4.2bn", "12%"), or nothing."""
    m = _FIGURE.search(title)
    if not m:
        return ""
    return re.sub(r"\s*(trillion|billion|million|mn)\b", lambda u: _UNIT[u.group(1).lower()], m.group(0), flags=re.I).replace(" ", "")


def _short(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _link(s: dict, text: str) -> str:
    url = s.get("url") or ""
    if not url.startswith(("https://", "http://")):
        url = APP_URL
    return f'<a href="{escape(url)}" style="color:{INK};text-decoration:none">{escape(text)}</a>'


def _pill(text: str, fg: str = INK, bg: str = SOFT) -> str:
    return (f'<span style="background:{bg};color:{fg};font-size:12px;font-weight:600;border-radius:10px;'
            f'padding:2px 8px;white-space:nowrap">&nbsp;{escape(text)}&nbsp;</span>')


def _card(inner: str, top: bool = False) -> str:
    edge = f"border-top:3px solid {ACCENT};" if top else ""
    return (f'<table {TABLE} style="margin:0 0 12px"><tr><td style="{FONT}font-size:15px;line-height:1.45;color:{INK};'
            f'background:#ffffff;border:1px solid {LINE};{edge}border-radius:12px;padding:15px">{inner}</td></tr></table>')


def _sources(s: dict) -> str:
    names = [x["name"].replace(" (via Google News)", "") for x in s["sources"]]
    return ", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else "")


def _story(i: int, s: dict) -> str:
    n = len(s["sources"])
    fig, note = figure(s["title"]), ""
    if fig:
        note = "in the headline"
    elif n >= 3:
        fig, note = str(n), "outlets on it"
    right = (f'<td align="right" valign="top" nowrap style="{FONT}padding-left:10px"><div style="font-size:20px;font-weight:700;'
             f'color:{RED};line-height:1.2">{escape(fig)}</div><div style="font-size:12px;color:{MUTED};white-space:nowrap">{note}</div></td>') if fig else ""
    pills = [_pill(topic(s))]
    if s.get("breaking"):
        pills.insert(0, _pill("Breaking", RED, "#fbecee"))
    if s.get("radar"):
        pills.append(_pill("Under the radar", AMBER, "#fbf3e4"))
    brief = s.get("brief") or {}
    label, key = "Why it matters:", brief.get("why_it_matters") or ""
    if not key and brief.get("key_points"):
        label, key = "Key point:", brief["key_points"][0]
    box = (f'<table {TABLE} style="margin-top:9px"><tr><td dir="auto" style="{FONT}font-size:15px;line-height:1.45;color:{INK};background:{SOFT};'
           f'border-radius:8px;padding:10px 12px"><b style="color:{ACCENT}">{label}</b> {escape(_short(key, 240))}</td></tr></table>') if key else ""
    return _card(
        f'<table {TABLE}><tr><td dir="auto" valign="top" style="{FONT}font-size:17px;font-weight:700;line-height:1.3;color:{INK}">'
        f'{i}. {_link(s, _short(s["title"], 150))}</td>{right}</tr></table>'
        f'<div style="margin:7px 0 9px;line-height:1.9">{" ".join(pills)} <span style="font-size:12px;color:{MUTED}">{escape(_sources(s))}</span></div>'
        f'<div dir="auto">{escape(_short(_summary(s), 300))}</div>{box}')


def _rows(title: str, rows: list[tuple[str, dict]], label_width: int) -> str:
    cell = f"{FONT}font-size:14px;line-height:1.45;color:{INK};border-top:1px solid {LINE};"
    out = ""
    for label, s in rows:
        hook = _summary(s)
        out += (f'<tr><td width="{label_width}" valign="top" style="{cell}padding:8px 8px 8px 0;font-weight:700">{escape(label)}</td>'
                f'<td dir="auto" valign="top" style="{cell}padding:8px 0"><b>{_link(s, _short(s["title"], 140))}</b>'
                + (f'<div style="font-size:13px;color:{MUTED}">{escape(_short(hook, 150))}</div>' if hook else "") + "</td></tr>")
    return _card(f'<div style="font-size:17px;font-weight:700;margin-bottom:4px">{escape(title)}</div><table {TABLE}>{out}</table>')


def render(picked: dict, day: datetime, note: str = "") -> tuple[str, str, str]:
    """(subject, html, plain text)"""
    top, radar, tabs, pool = picked["top"], picked["radar"], picked["tabs"], picked["pool"]
    date = f"{day:%A} {day.day} {day:%B}"
    subject = "Claude Daily"

    def stat(label, value, sub, color):
        return (f'<td width="33%" valign="top" style="{FONT}padding-right:6px"><div style="font-size:12px;color:{MUTED};font-weight:600">{label}</div>'
                f'<div style="font-size:19px;font-weight:700;color:{color}">{value}</div><div style="font-size:12px;color:{MUTED}">{sub}</div></td>')

    most = max((len(s["sources"]) for s in pool), default=0)
    parts = [_card(
        f'<div style="font-size:17px;font-weight:700;margin-bottom:10px">{len(pool)} new stories since yesterday</div><table {TABLE}><tr>'
        + stat("Breaking", sum(bool(s.get("breaking")) for s in pool), "big sudden events", RED)
        + stat("Under the radar", sum(bool(s.get("radar")) for s in pool), "hidden angles", AMBER)
        + stat("Most covered", most, "outlet on one story" if most == 1 else "outlets on one story", ACCENT)
        + "</tr></table>", top=True)]
    parts += [_story(i, s) for i, s in enumerate(top, 1)]
    if radar:
        parts.append(_rows("Under the radar", [(topic(s), s) for s in radar], 92))
    if tabs:
        parts.append(_rows("Around your tabs", [(t if j == 0 else "", s) for t, rows in tabs for j, s in enumerate(rows)], 92))
    note_html = f'<div style="font-size:13px;color:{AMBER};font-weight:600;margin-bottom:12px">{escape(note)}</div>' if note else ""
    preview = " | ".join(_short(s["title"], 70) for s in top[:2])
    html = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape(subject)}</title></head><body style="margin:0;padding:0;background:{BG}">'
        f'<div style="display:none;max-height:0;overflow:hidden;mso-hide:all">{escape(preview)}</div>'
        f'<table {TABLE} bgcolor="{BG}" style="background:{BG}"><tr><td align="center" style="padding:16px 10px">'
        '<!--[if mso]><table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->'
        f'<div style="{FONT}max-width:640px;margin:0 auto;text-align:left;font-size:15px;line-height:1.45;color:{INK}">'
        f'<div style="font-size:23px;font-weight:700">Claude Daily</div><div style="font-size:13px;color:{MUTED};margin-bottom:12px">{date}</div>{note_html}'
        + "".join(parts) +
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr><td bgcolor="{ACCENT}" style="{FONT}background:{ACCENT};border-radius:8px;padding:10px 16px">'
        f'<a href="{APP_URL}" style="color:#ffffff;text-decoration:none;font-weight:600;font-size:15px">Open Claude Daily</a></td></tr></table>'
        f'<div style="font-size:12px;color:{MUTED};margin-top:12px">Click a headline to read the article. Full summaries and search are in the app.</div>'
        "</div><!--[if mso]></td></tr></table><![endif]--></td></tr></table></body></html>")

    line = lambda s: f"- {s['title']}\n  {s.get('url') or APP_URL}"
    text = [f"Claude Daily, {date}"] + ([note] if note else []) + [""]
    for i, s in enumerate(top, 1):
        text += [f"{i}. {s['title']} ({topic(s)})", _short(_summary(s), 300), s.get("url") or APP_URL, ""]
    for name, rows in ([("Under the radar", radar)] if radar else []) + tabs:
        text += [name] + [line(s) for s in rows] + [""]
    text.append(f"Open Claude Daily: {APP_URL}")
    return subject, html, "\n".join(text)


# ---- sending it ----

def save_feed(feed: dict) -> None:
    FEED_FILE.parent.mkdir(exist_ok=True)
    FEED_FILE.write_text(json.dumps(feed["stories"], ensure_ascii=False), encoding="utf-8")


def _load_sent() -> dict:
    try:
        return json.loads(SENT_FILE.read_text())
    except Exception:
        return {"last": "", "ids": {}}


def is_due(now_local: datetime, last_sent: str, send_at: str) -> bool:
    hh, mm = map(int, send_at.split(":"))
    return now_local.date().isoformat() != last_sent and (now_local.hour, now_local.minute) >= (hh, mm)


def _deliver(user: str, password: str, to: list[str], subject: str, html: str, text: str) -> None:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, f"Claude Daily <{user}>", ", ".join(to)
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, context=ssl.create_default_context()) as smtp:
        smtp.login(user, password)
        smtp.send_message(msg)


def send(cfg: dict, tz: str, test: bool = False) -> None:
    """Send today's email if it is due. A test goes out right away and doesn't count as today's email."""
    load_env()
    user = os.environ.get("EMAIL_USER", "").strip()
    password = re.sub(r"\s+", "", os.environ.get("EMAIL_APP_PASSWORD", ""))  # Google shows it in four groups
    to = [a.strip() for a in os.environ.get("EMAIL_TO", "").split(",") if a.strip()]
    if not cfg.get("enabled", True) or not (user and password and to):
        print("  · Email: not set up (needs EMAIL_USER, EMAIL_APP_PASSWORD and EMAIL_TO)")
        return
    now, sent = datetime.now(timezone.utc), _load_sent()
    local = now.astimezone(ZoneInfo(tz))
    if not test and not is_due(local, sent["last"], str(cfg.get("send_at", "08:00"))):
        print("  · Email: not due")
        return
    stories = json.loads(FEED_FILE.read_text(encoding="utf-8"))
    picked = pick(stories, cfg, set(sent["ids"]), now)
    chosen = picked["top"] + picked["radar"] + [s for _, rows in picked["tabs"] for s in rows]
    if not chosen:
        print("  · Email: no new stories, nothing sent")
        return
    chosen_ids = [_id(s) for s in chosen]  # before any title changes: a story without a link is known by its title
    normal_case(chosen, stories)
    subject, html, text = render(picked, local, "Test email" if test else "")
    try:
        _deliver(user, password, to, subject, html, text)
    except Exception as e:  # the message can quote the address, and this log is public: name the error only
        print(f"::warning::Morning email failed ({type(e).__name__} {getattr(e, 'smtp_code', '')}). The next run tries again.")
        return
    print(f"  · Email: sent, {len(chosen)} stories{' (test)' if test else ''}")
    if test:
        return
    today, cutoff = local.date().isoformat(), (local.date() - timedelta(days=KEEP_DAYS)).isoformat()
    ids = {k: d for k, d in sent["ids"].items() if d >= cutoff} | {i: today for i in chosen_ids}
    SENT_FILE.parent.mkdir(parents=True, exist_ok=True)
    SENT_FILE.write_text(json.dumps({"last": today, "ids": ids}))
