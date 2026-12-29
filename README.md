# Claude Daily

Your personal news feed, as swipeable cards you add to your phone's home screen. It reads the Telegram channels you follow (through your own account) plus the news sites in `config/sources.yaml`, merges duplicate stories, ranks them, and gives you:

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

## Run it daily on GitHub, set up from your phone (Android)

GitHub can run the digest for you every morning at 08:00 Dubai time, so nothing needs to stay running on your phone. You set it up once:

**1. Get a Telegram session on your phone (Termux)**

Install **Termux** from F-Droid (https://f-droid.org/packages/com.termux/). The Play Store version is outdated. Optional: also install **Termux:API** from F-Droid and run `pkg install termux-api`, so the session gets copied to your clipboard automatically. Then in Termux:

```bash
pkg update && pkg install python git
git clone https://github.com/rshayeb-blip/claude-daily
cd claude-daily
pip install telethon pyyaml python-dotenv
python -m claude_daily export-session
```

When asked, enter your api_id, api_hash and phone number. Then enter the code Telegram sends you, plus your 2FA password if you have one. It prints a long line of text: that's your **session string**. Copy it (long-press it in Termux). It's as sensitive as a password, so don't paste it anywhere except step 2.

(Cloning a private repo asks for your GitHub username, and a personal access token as the password. Make one at github.com > Settings > Developer settings > Personal access tokens.)

**2. Add three secrets on GitHub**

In your phone's browser, open https://github.com/rshayeb-blip/claude-daily/settings/secrets/actions and tap **New repository secret** three times:

| Name | Value |
|---|---|
| `TG_API_ID` | your api_id |
| `TG_API_HASH` | your api_hash |
| `TG_SESSION` | the session string from step 1 |

**3. Test it**

Open https://github.com/rshayeb-blip/claude-daily/actions/workflows/daily.yml and tap **Run workflow**. In a minute or two the digest lands in your Telegram Saved Messages. From then on it runs every day at 08:00 Dubai time. The full web page is saved with each run under **Artifacts**, for 7 days.

To stop it, disable the workflow on that same page. To cut off access completely, end the session in Telegram > Settings > Devices.

## Swipe-card app

Each run also builds a small web app (`site/` + the day's stories) and publishes it to GitHub Pages at
https://rshayeb-blip.github.io/claude-daily/ . The stories are encrypted with the `FEED_PASSWORD` secret, so the
page is public but only readable with your password. Open it in Chrome and use **Add to home screen**.
It refreshes every 3 hours.

To turn the Telegram Saved Messages digest off, set `digest.send_to_saved_messages: false` in `config/settings.yaml`.

### Card features

- **Thumbs up / down** on each card. Up boosts stories with similar words and sources; down hides the card and pushes similar ones down. This is stored on your phone only.
- **Fuller text** from each feed and **How others cover it**: the other outlets' headlines for the same story.
- **AI briefing** (optional): add an `ANTHROPIC_API_KEY` secret and the top 40 stories get a summary, key points and why it matters. Model and limits are under `ai:` in `config/settings.yaml`.

## Morning email

The first run after 03:30 Dubai time (in practice the overnight one, about 4:00 to 6:30) emails the day's best stories (`claude_daily/mail.py`, settings under `email:` in
`config/settings.yaml`). It needs three repository secrets: `EMAIL_USER` (the Gmail address that sends), `EMAIL_APP_PASSWORD`
(a Google app password) and `EMAIL_TO`. Without them it is skipped. To try it, use **Run workflow** with "Send a test email now" ticked.
