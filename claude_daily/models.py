from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Item:
    source: str            # outlet or channel name
    kind: str              # "rss" or "telegram"
    title: str
    url: str
    published: datetime    # timezone-aware, UTC
    summary: str = ""
    lean: str = ""
    stance: str = ""
    weight: float = 1.0
    views: int | None = None   # Telegram view count, when known
    body: str = ""             # fuller text (feed content or full Telegram post), for the cards
    media: str = ""            # "video" or "photo" when the post/article carries them
    parts: int = 1             # Telegram: how many back-to-back posts were joined into this one


@dataclass
class Story:
    """A cluster of items that report the same thing."""
    items: list[Item] = field(default_factory=list)
    score: float = 0.0
    angles: list[str] = field(default_factory=list)
    breaking: int = 0  # 1 = Breaking tab, 2 = phone alert too (rank.mark_breaking)  # hidden-angle signal groups matched by rank.score

    @property
    def lead(self) -> Item:
        return max(self.items, key=lambda i: (i.weight, len(i.summary)))

    @property
    def sources(self) -> list[str]:
        seen: list[str] = []
        for i in self.items:
            if i.source not in seen:
                seen.append(i.source)
        return seen

    @property
    def latest(self) -> datetime:
        return max(i.published for i in self.items)
