"""Turn SHOUTED text back into normal case for the email.

Some channels write whole headlines in capitals. Plain lower-casing would lose names and acronyms, so the right
form of each word ("Putin", "missile", "UAE") is learned from how the day's other stories write it.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
_SEGMENT = re.compile(r"((?<=[.!?…])\s+|\n+)")
# Words whose lower-case twin is so common that counting would pick the wrong one.
_ALWAYS = {w.lower(): w for w in ("US", "UK", "UN", "EU", "UAE", "AI", "IDF", "IRGC", "NATO", "FBI", "CIA", "NSA", "IMF", "OPEC", "GDP", "CEO", "USA", "TV", "I")}
_SMALL = set("a an and are as at be been but by for from has have he her his how in into is it its no not of off on or our out over she so than that "
             "the their they this to up was we were what when where who why will with you your".split())


def _is_caps(w: str) -> bool:
    return w.isupper() and w.lower() != w


def shouted(text: str) -> bool:
    """Two or more words, mostly in capitals. A lone acronym or two in a normal sentence doesn't count."""
    words = _WORD.findall(text)
    letters = [c for w in words for c in w if c.lower() != c.upper()]
    return len(words) >= 2 and len(letters) >= 10 and sum(c.isupper() for c in letters) / len(letters) > 0.6


def learn(texts) -> dict[str, tuple[str, int]]:
    """{word in lower case: (its usual form, how often that form was seen)}, from mid-sentence words in normal text."""
    seen: dict[str, Counter] = defaultdict(Counter)
    for text in texts:
        for seg in _SEGMENT.split(text or ""):
            if shouted(seg):
                continue
            for w in _WORD.findall(seg)[1:]:  # the first word is capitalised whatever it is
                seen[w.lower()][w] += 1
    return {k: c.most_common(1)[0] for k, c in seen.items()}


def _restore(w: str, usual: dict) -> str:
    low = w.lower()
    if low in _ALWAYS:
        return _ALWAYS[low]
    if low in _SMALL:
        return low
    if low in usual:
        return usual[low][0]
    m = re.fullmatch(r"(.+)(['’]s)", low)
    if m:
        return _restore(m.group(1).upper(), usual) + m.group(2)
    for end, swap in (("ies", "y"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"), ("ing", ""), ("ing", "e")):
        stem = low.removesuffix(end) + swap
        if low.endswith(end) and len(stem) >= 3 and usual.get(stem, ("X",))[0].islower():
            return low  # "hits" when only "hit" was seen
    if len(w) == 1 or (len(w) <= 4 and not re.search(r"[aeiouy]", low)):
        return w  # an initial, or an acronym like DWTC
    return w.capitalize()  # not seen anywhere else today: most likely a name


def calm(text: str, usual: dict) -> str:
    """The text with shouted sentences in normal case, and shouted single words ("a HUGE blast") too."""
    out = []
    for seg in _SEGMENT.split(text or ""):
        if shouted(seg):
            seg = _WORD.sub(lambda m: _restore(m.group(), usual) if _is_caps(m.group()) else m.group(), seg)
            seg = re.sub(r"^(\W*)([^\W\d_])", lambda m: m.group(1) + m.group(2).upper(), seg)
        else:
            def one(m):
                w = m.group()
                form, n = usual.get(w.lower(), (w, 0))
                return form if len(w) >= 5 and _is_caps(w) and n >= 3 else w
            seg = _WORD.sub(one, seg)
        out.append(seg)
    return "".join(out)
