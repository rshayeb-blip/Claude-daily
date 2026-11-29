from __future__ import annotations

import html
from datetime import datetime
from zoneinfo import ZoneInfo

from jinja2 import Environment, BaseLoader

from .models import Story

STANCE_LABEL = {"critical": "Your lean", "factual": "Wire/factual", "other": "Other view", "": "Telegram"}


def _local(dt: datetime, tz: str) -> str:
    return dt.astimezone(ZoneInfo(tz)).strftime("%a %d %b, %H:%M")


def telegram_digest(stories: list[Story], top: int, tz: str) -> str:
    now = datetime.now(ZoneInfo(tz))
    lines = [f"<b>Claude Daily</b> · {now:%A %d %B %Y}", f"Top {min(top, len(stories))} stories from your channels and sites"]
    for n, st in enumerate(stories[:top], 1):
        lead = st.lead
        title = html.escape(lead.title)
        link = f'<a href="{html.escape(lead.url)}">{title}</a>' if lead.url else title
        srcs = st.sources
        more = f" +{len(srcs) - 3} more" if len(srcs) > 3 else ""
        lines.append(f"{n}. {link}\n<i>{html.escape(', '.join(srcs[:3]))}{more}</i>")
    return "\n\n".join(lines)


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Claude Daily</title>
<style>
:root{--bg:#fafaf8;--fg:#1b1b1b;--muted:#6b6b6b;--card:#fff;--line:#e6e4df;--accent:#0b6b4f;
--critical:#0b6b4f;--factual:#3b5b8c;--other:#8a5a12;--tg:#2a8bc9}
@media (prefers-color-scheme:dark){:root{--bg:#121212;--fg:#ececec;--muted:#9a9a9a;--card:#1c1c1c;--line:#2c2c2c;--accent:#4cc79e;
--critical:#4cc79e;--factual:#8fb2ec;--other:#e0b060;--tg:#6cbcf0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:820px;margin:0 auto;padding:24px 16px 64px}
h1{margin:0;font-size:28px}.sub{color:var(--muted);margin:4px 0 20px}
.bar{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}
.bar input{flex:1 1 220px;padding:8px 12px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg);font:inherit}
.bar button{padding:6px 12px;border:1px solid var(--line);border-radius:999px;background:var(--card);color:var(--fg);cursor:pointer;font:inherit;font-size:14px}
.bar button[aria-pressed=false]{opacity:.45}
article{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-bottom:10px}
article h2{font-size:17px;margin:0 0 6px;line-height:1.35}article h2 a{color:inherit;text-decoration:none}article h2 a:hover{text-decoration:underline}
.meta{font-size:13px;color:var(--muted)}.sum{margin:6px 0 0;font-size:14px;color:var(--muted)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.chip{font-size:12px;padding:2px 8px;border-radius:999px;border:1px solid currentColor;text-decoration:none}
.critical{color:var(--critical)}.factual{color:var(--factual)}.other{color:var(--other)}.telegram{color:var(--tg)}
</style></head><body><main>
<h1>Claude Daily</h1>
<p class="sub">{{ generated }} · {{ stories|length }} stories from {{ n_sources }} sources</p>
<div class="bar">
<input id="q" type="search" placeholder="Filter stories">
<button data-f="critical" aria-pressed="true">Your lean</button>
<button data-f="factual" aria-pressed="true">Wire/factual</button>
<button data-f="other" aria-pressed="true">Other view</button>
<button data-f="telegram" aria-pressed="true">Telegram</button>
</div>
{% for st in stories %}{% set lead = st.lead %}
<article data-tags="{{ st.tags }}">
<h2><a href="{{ lead.url }}" target="_blank" rel="noopener">{{ lead.title }}</a></h2>
<div class="meta">{{ st.when }} · {{ st.sources|length }} source{{ '' if st.sources|length == 1 else 's' }}</div>
{% if lead.summary and lead.summary != lead.title %}<p class="sum">{{ lead.summary[:280] }}{% if lead.summary|length > 280 %}…{% endif %}</p>{% endif %}
<div class="chips">{% for it in st.items_unique %}<a class="chip {{ it.cls }}" href="{{ it.url }}" target="_blank" rel="noopener" title="{{ it.lean }}">{{ it.source }}</a>{% endfor %}</div>
</article>{% endfor %}
</main>
<script>
const q=document.getElementById('q'),btns=[...document.querySelectorAll('.bar button')];
function apply(){const on=btns.filter(b=>b.getAttribute('aria-pressed')==='true').map(b=>b.dataset.f),t=q.value.toLowerCase();
document.querySelectorAll('article').forEach(a=>{const tags=a.dataset.tags.split(' ');
a.hidden=!(tags.some(x=>on.includes(x))&&a.textContent.toLowerCase().includes(t));});}
btns.forEach(b=>b.onclick=()=>{b.setAttribute('aria-pressed',b.getAttribute('aria-pressed')==='true'?'false':'true');apply();});
q.oninput=apply;
</script></body></html>"""


def _cls(item) -> str:
    return "telegram" if item.kind == "telegram" else (item.stance or "other")


def html_page(stories: list[Story], tz: str) -> str:
    view = []
    for st in stories:
        uniq, seen = [], set()
        for it in st.items:
            if it.source in seen:
                continue
            seen.add(it.source)
            uniq.append({"source": it.source, "url": it.url, "lean": it.lean, "cls": _cls(it)})
        view.append({
            "lead": st.lead, "sources": st.sources, "items_unique": uniq,
            "when": _local(st.latest, tz), "tags": " ".join(sorted({u["cls"] for u in uniq})),
        })
    n_sources = len({s for st in stories for s in st.sources})
    env = Environment(loader=BaseLoader(), autoescape=True)
    return env.from_string(PAGE).render(
        stories=view, n_sources=n_sources,
        generated=datetime.now(ZoneInfo(tz)).strftime("Updated %A %d %B %Y, %H:%M"),
    )
