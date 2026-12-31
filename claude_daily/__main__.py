"""Usage:
  python -m claude_daily login          first-time Telegram login (asks for the code Telegram sends you)
  python -m claude_daily export-session  log in and print the TG_SESSION secret for GitHub Actions
  python -m claude_daily run            build the feed now: web page + digest to Saved Messages
  python -m claude_daily run --no-send  build the web page only
  python -m claude_daily run --no-telegram   news sites only (no Telegram needed)
  python -m claude_daily seal-magazine F  encrypt a magazine summary file into content/magazines/
  python -m claude_daily email          send the morning email if it is due (--test: send one now)
  python -m claude_daily check-sources  test every feed in config/sources.yaml
  python -m claude_daily schedule       stay running and build the digest daily at digest.run_at
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import webbrowser
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import cards, config, rank, render, rss, sports


def build(send: bool = True, use_telegram: bool = True, open_page: bool = False) -> None:
    cfg = config.settings()
    hours = int(cfg.get("lookback_hours", 24))
    tz = cfg.get("digest", {}).get("timezone", "Asia/Dubai")

    items = []
    for src, got, err in rss.fetch_all(config.sources(), hours, cap=cfg.get("max_items_per_source")):
        print(f"  {'!' if err else '·'} {src['name']}: {err or f'{len(got)} items'}")
        items += got

    tg_on = use_telegram and cfg.get("telegram", {}).get("enabled", True)
    if tg_on:
        from . import tg
        got = asyncio.run(tg.fetch(cfg, hours))
        print(f"  · Telegram: {len(got)} posts")
        items += got

    # Niche outlets stay on their beat: a Lebanese outlet's football/sports items repeat what the
    # football sources already have, so they're dropped (unless the story is about Lebanon).
    before = len(items)
    items = [i for i in items if not (i.stance == "lebanon" and cards._FOOT.search(i.title) and not cards._LEB.search(i.title + " " + i.summary[:300]))]
    print(f"  · Off-beat items dropped: {before - len(items)}")
    before = len(items)
    items = [i for i in items if not cards.is_junk_page(i)]
    print(f"  · Data/index pages dropped: {before - len(items)}")
    before = len(items)
    items = [i for i in items if not sports.unwanted(i.title, i.summary, i.stance == "sports")]
    print(f"  · American football and how-to-watch guides dropped: {before - len(items)}")
    stories = rank.score(rank.cluster(items, float(cfg.get("dedupe_threshold", 0.55))), cfg.get("ranking", {}))
    stories = rank.merge_events(stories, cfg.get("breaking", {}), cfg.get("ranking", {}))
    rank.mark_breaking(stories, cfg.get("breaking", {}))
    print(f"{len(items)} items -> {len(stories)} stories ({sum(s.breaking > 0 for s in stories)} breaking)")
    rank.probe(items, stories, cfg.get("breaking", {}).get("probe", []))

    config.OUTPUT_DIR.mkdir(exist_ok=True)
    page = config.OUTPUT_DIR / "index.html"
    page.write_text(render.html_page(stories, tz), encoding="utf-8")
    (config.OUTPUT_DIR / "stories.json").write_text(json.dumps([
        {"score": round(s.score, 3), "title": s.lead.title, "url": s.lead.url, "sources": s.sources,
         "latest": s.latest.isoformat()} for s in stories], indent=1), encoding="utf-8")
    print(f"Web page: {page}")
    from . import ai
    briefs = ai.briefings(stories, cfg)
    app = cards.build_site(stories, int(cfg.get("cards", {}).get("top_stories", 120)), config.OUTPUT_DIR / "site", briefs, cfg.get("breaking", {}).get("probe", []))
    print(f"Swipe-card app: {app}")
    from . import push
    push.send_breaking(stories, cfg.get("breaking", {}))
    if open_page:
        webbrowser.open(page.as_uri())

    dcfg = cfg.get("digest", {})
    if send and tg_on and dcfg.get("send_to_saved_messages", True):
        from . import tg
        asyncio.run(tg.send_to_saved(render.telegram_digest(stories, int(dcfg.get("top_stories", 25)), tz)))
        print("Digest sent to your Telegram Saved Messages.")


def check_sources() -> None:
    for src, got, err in rss.fetch_all(config.sources(), 24 * 7, only_enabled=False):
        state = "on " if src.get("enabled", True) else "off"
        print(f"[{state}] {'FAIL' if err or not got else ' ok '}  {src['name']:<30} {err or f'{len(got)} items this week'}")


def schedule() -> None:
    cfg = config.settings()["digest"]
    tz = ZoneInfo(cfg.get("timezone", "Asia/Dubai"))
    hh, mm = map(int, cfg.get("run_at", "08:00").split(":"))
    while True:
        now = datetime.now(tz)
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        print(f"Next digest at {nxt:%a %d %b %H:%M %Z}")
        time.sleep((nxt - now).total_seconds())
        try:
            build()
        except Exception as e:  # keep the scheduler alive
            print(f"Run failed: {e}")


def main() -> None:
    p = argparse.ArgumentParser(prog="claude_daily", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    sub.add_parser("export-session")
    r = sub.add_parser("run")
    r.add_argument("--no-send", action="store_true", help="don't send the Telegram digest")
    r.add_argument("--no-telegram", action="store_true", help="skip Telegram entirely")
    r.add_argument("--open", action="store_true", help="open the web page when done")
    em = sub.add_parser("email", help="send the morning email if it is due")
    em.add_argument("--test", action="store_true", help="send one now, without counting it as today's")
    sub.add_parser("check-sources")
    sm = sub.add_parser("seal-magazine", help="encrypt a magazine JSON into content/magazines/")
    sm.add_argument("file")
    sub.add_parser("schedule")
    a = p.parse_args()
    if a.cmd == "login":
        from . import tg
        asyncio.run(tg.login())
    elif a.cmd == "export-session":
        from . import tg
        asyncio.run(tg.export_session())
    elif a.cmd == "run":
        build(send=not a.no_send, use_telegram=not a.no_telegram, open_page=a.open)
    elif a.cmd == "seal-magazine":
        from .cards import MAGAZINE_DIR
        from .sealed import seal_file
        print("Sealed:", seal_file(a.file, MAGAZINE_DIR))
    elif a.cmd == "email":
        from . import mail
        cfg = config.settings()
        mail.send(cfg.get("email", {}), cfg.get("digest", {}).get("timezone", "Asia/Dubai"), test=a.test)
    elif a.cmd == "check-sources":
        check_sources()
    else:
        schedule()


if __name__ == "__main__":
    main()
