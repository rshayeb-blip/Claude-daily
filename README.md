# Claude Daily

Your personal news feed. It reads the Telegram channels you follow (through your own account) plus the news sites in `config/sources.yaml`, merges duplicate stories, ranks them, and gives you:

1. **A daily digest in your Telegram Saved Messages** (default 08:00 Dubai time), top 25 stories with links and which sources covered each.
2. **A local web page** (`output/index.html`) with every story, a search box, and toggles for *Your lean / Wire-factual / Other view / Telegram*.

## Setup (once, about 5 minutes)

You need Python 3.10+.

```bash
cd claude-daily
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

Open `.env` and fill in `TG_API_ID`, `TG_API_HASH` (from https://my.telegram.org > API development tools) and your phone number. `.env` is gitignored, so it never gets committed.

Then log in once:

```bash
python -m claude_daily login
```

Telegram sends a code to your Telegram app; type it in (and your 2FA password if you have one). This creates `data/claude_daily.session`. **That file is your logged-in session, so keep it private** (it's gitignored too).

## Use it

```bash
python -m claude_daily run --open       # build now, send digest, open the page
python -m claude_daily run --no-send    # build the page only
python -m claude_daily check-sources    # see which news feeds respond
python -m claude_daily schedule         # keep running; digest daily at digest.run_at
```

To run it daily without keeping a terminal open, add a cron job (Mac/Linux, `crontab -e`):

```
0 8 * * * cd /path/to/claude-daily && .venv/bin/python -m claude_daily run
```

On Windows, use Task Scheduler with the action `.venv\Scripts\python.exe -m claude_daily run` and "Start in" set to this folder.

## Tuning

- **Sources:** `config/sources.yaml`. Each outlet is tagged with `lean` and `stance` (`critical`, `factual`, `other`). Flip `enabled`, change `weight`, or add any site with an RSS feed.
- **Telegram:** `config/settings.yaml > telegram`. By default it reads every broadcast channel you follow. Add names to `exclude` to skip some, or `extra` for public channels you don't follow.
- **Ranking:** a story scores higher when it's recent, covered by several independent sources, from a higher-weight source, or mentions your `priority_keywords`. `muted_keywords` drops stories entirely.
- **Dedupe:** `dedupe_threshold` (0-1). Lower merges more aggressively.

## How it works

```
Telegram channels ─┐
                   ├─> items ─> cluster by headline overlap ─> score ─> digest + web page
RSS news sites ────┘
```

Code lives in `claude_daily/`: `tg.py` (Telegram), `rss.py` (feeds), `rank.py` (dedupe and scoring), `render.py` (digest and page).
