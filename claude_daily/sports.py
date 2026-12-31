"""Sports rules: American football and "how to watch" guides never appear; other sports stay out of Business/Finance."""
from __future__ import annotations

import re

# "How to watch X vs Y", "Where to stream ...", "Miami vs. Utah live stream". Not news about a livestream,
# and not "how to watch for / out for / your ...".
_GUIDE = re.compile(r"\b(how|where) to (watch|(live[- ]?)?stream)\b(?! (for|out|your|over)\b)|"
                    r"^(watch|(live[- ]?)?stream) .+ (vs?\.? .+|online|(for )?free|live)$|"
                    r"\bvs?\.? .*\b(live ?stream\w*|tv channel|start time)\b|\b(live ?stream\w*|tv channel|start time)\b.*\bvs?\.? |"
                    r"\blive ?stream(ing)? (free|online|info\w*|details|options|guide)\b|"
                    r"\btv channel,? (and )?(live ?stream|start time|kick-?off)", re.I)

_BOWLS = ("super|fiesta|rose|sugar|orange|cotton|peach|citrus|gator|alamo|sun|liberty|holiday|pinstripe|music city|las vegas|"
          "texas|independence|armed forces|military|fenway|birmingham|boca raton|new orleans|new mexico|pop-tarts|pro")
_TEAMS = ("arizona cardinals|atlanta falcons|baltimore ravens|buffalo bills|carolina panthers|chicago bears|cincinnati bengals|"
          "cleveland browns|dallas cowboys|denver broncos|detroit lions|green bay packers|houston texans|indianapolis colts|"
          "jacksonville jaguars|kansas city chiefs|las vegas raiders|los angeles (chargers|rams)|miami dolphins|minnesota vikings|"
          "new england patriots|new orleans saints|new york (giants|jets)|philadelphia eagles|pittsburgh steelers|"
          "san francisco 49ers|seattle seahawks|tampa bay buccaneers|tennessee titans|washington commanders|"
          "49ers|steelers|packers|seahawks|buccaneers|bengals")
_GRIDIRON = re.compile(rf"\b(nfl|american football|(college|state|university|ncaa|high school|fantasy|flag) football|football playoffs?|"
                       rf"quarterbacks?|linebackers?|wide receivers?|heisman|super bowls?|({_BOWLS}) bowl|bowl (games?|season)|{_TEAMS})\b", re.I)
# Too loose for every outlet (a storm also makes a "touchdown"), fine for a sports outlet.
_GRIDIRON_SPORTS = re.compile(r"\b(touchdowns?|qbs?|running backs?|tight ends?|cornerbacks?|offensive line\w*|field goals? (win|lift))\b", re.I)
_SOCCER = re.compile(r"\b(soccer|premier league|fifa|uefa|world cup|champions league|la liga|serie a|bundesliga|mls|"
                     r"liverpool|manchester (united|city)|arsenal|chelsea|real madrid|barcelona)\b", re.I)

_SPORT = re.compile(r"\b(football|soccer|premier league|la liga|serie a|bundesliga|champions league|europa league|world cup|liverpool fc|"
                    r"manchester (united|city)|real madrid|w?nba|mlb|nhl|ufc|mma|wwe|formula (1|one)|f1|motogp|nascar|grand prix|"
                    r"wimbledon|(us|australian|french) open|tennis|pga|liv golf|ryder cup|golfers?|cricket|ipl 20\d\d|t20|rugby|six nations|"
                    r"basketball|baseball|ice hockey|boxing (match|bout|title)|heavyweight (title|champion\w*)|world series|stanley cup|"
                    r"march madness|playoffs?|olympi(cs?|ans?)|marathon (winner|record))\b", re.I)
# The business side of sport (a club's shares, a rights deal) is still a business story.
_MONEY = re.compile(r"\b(shares?|stocks?|ipo|earnings|revenues?|profits?|investors?|valu(ation|ed)|sponsor\w*|(media|broadcast|tv|streaming) rights|"
                    r"billion\w*|\$?\d+(\.\d+)?bn|econom\w+|sales|tariffs?|markets?|ceo|advertis\w+|tourism|stake|takeover|acqui\w+|private equity|"
                    r"banks?|crypto\w*|bitcoin|airlines?|hotels?)\b", re.I)


def unwanted(title: str, opening: str = "", sports_outlet: bool = False) -> bool:
    """A viewing guide, or American football (soccer stories that mention the NFL are kept)."""
    if _GUIDE.search(title):
        return True
    if _SOCCER.search(title):
        return False
    if _GRIDIRON.search(title):
        return True
    if not sports_outlet:
        return False
    text = f"{title} {opening[:200]}"  # "Utah beat Miami 31-24": only the opening line says which sport
    return bool(_GRIDIRON.search(text) or _GRIDIRON_SPORTS.search(text)) and not _SOCCER.search(text)


def settle(title: str, tags: set[str]) -> set[str]:
    """Move a sports story published by a business outlet from Business/Finance to Sports."""
    if tags & {"industry", "finance"} and (tags & {"sports", "football"} or _SPORT.search(title)) and not _MONEY.search(title):
        return (tags - {"industry", "finance"}) | {"sports"}
    return tags
