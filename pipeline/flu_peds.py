"""Pediatric flu deaths from CDC's weekly FluView report, for the flu Advanced page.

NNDSS's weekly table for influenza-associated pediatric mortality lags badly (2026's count stayed flat for weeks
while FluView reported new deaths), so this reads the FluView report itself: each week's page at
www.cdc.gov/fluview/surveillance/<year>-week-<NN>.html says how many deaths in the current season were reported
that week and the season total. The wording changes from week to week, so the parse is deliberately forgiving,
and a week it can't read is left out instead of guessed.
"""
from __future__ import annotations

import datetime as dt
import html
import logging
import re
from pathlib import Path

from .common import PROCESSED, http_get, load_json, mmwr_week_of, mmwr_weeks_in_year, now_utc, write_json

log = logging.getLogger(__name__)
OUT = PROCESSED / "flu_peds.json"
URL = "https://www.cdc.gov/fluview/surveillance/{year}-week-{week:02d}.html"
SEASON_START_WEEK = 40

WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
NUM = r"(\d[\d,]*|(?:[a-z]+-)?[a-z]+)"
SEASON = r"\d{4}[-–]\d{2,4}"
# deaths in the current season reported to CDC this week
THIS_WEEK = [
    re.compile(NUM + r" (?:influenza-associated )?pediatric deaths? (?:associated with season(?:al)? influenza virus "
               r"infection )?(?:and )?occurring (?:during|in) the " + SEASON + r" (?:influenza )?season (?:were|was) "
               r"reported to CDC this week", re.I),
    re.compile(NUM + r" deaths? (?:occurring )?(?:occurred )?during the " + SEASON + r" season(?: (?:were|was) reported)?", re.I),
]
TOTAL = [
    re.compile(r"for a total of " + NUM + r" (?:pediatric )?deaths? this season", re.I),
    re.compile(r"bringing the (?:season total|total (?:number of )?(?:pediatric deaths )?(?:for this season)?)[^.]{0,40}? to "
               + NUM, re.I),
    re.compile(r"A total of " + NUM + r" influenza-associated pediatric deaths? occurring during the " + SEASON, re.I),
]
NONE_YET = re.compile(r"No influenza-associated pediatric deaths occurring during the " + SEASON + r" season have been "
                      r"reported", re.I)
FIRST = re.compile(r"The first influenza-associated pediatric death occurring during the " + SEASON, re.I)


def to_int(word: str) -> int | None:
    w = word.lower().replace(",", "")
    if w.isdigit():
        return int(w)
    if w in WORDS:
        return WORDS[w]
    if w in TENS:
        return TENS[w]
    if "-" in w:
        a, b = w.split("-", 1)
        if a in TENS and b in WORDS and WORDS[b] < 10:
            return TENS[a] + WORDS[b]
    return None


def page_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw)))


def parse(text: str) -> dict:
    """{'reported': deaths this season reported this week, 'total': season total}; either may be None."""
    total = reported = None
    for rx in TOTAL:
        m = rx.search(text)
        if m and to_int(m.group(1)) is not None:
            total = to_int(m.group(1))
            break
    if NONE_YET.search(text):
        total, reported = 0, 0
    for rx in THIS_WEEK:
        m = rx.search(text)
        if m and to_int(m.group(1)) is not None:
            reported = to_int(m.group(1))
            break
    if FIRST.search(text):
        reported = 1 if reported is None else reported
        total = 1 if total is None else total
    return {"reported": reported, "total": total}


def season_of(year: int, week: int) -> str:
    start = year if week >= SEASON_START_WEEK else year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def update(fetch=http_get, path: Path = OUT, today: dt.date | None = None) -> bool:
    """Read every report of the current season not yet stored (and re-read the latest two, which CDC revises).
    Returns whether the file changed."""
    today = today or now_utc().date()
    year, week = mmwr_week_of(today - dt.timedelta(days=7))   # FluView for week N comes out the following week
    season = season_of(year, week)
    old = load_json(path) if path.exists() else {}
    weeks = {(w["year"], w["week"]): w for w in old.get("weeks", []) if w.get("season") == season}
    start = int(season[:4])
    want, (y, w) = [], (start, SEASON_START_WEEK)
    while (y, w) <= (year, week):
        want.append((y, w))
        y, w = (y + 1, 1) if w >= mmwr_weeks_in_year(y) else (y, w + 1)
    recent = set(want[-2:])
    for y, w in want:
        if (y, w) in weeks and (y, w) not in recent:
            continue
        url = URL.format(year=y, week=w)
        try:
            got = parse(page_text(fetch(url).decode("utf-8", "replace")))
        except Exception as exc:   # not published yet, or moved: leave the week out
            log.info("flu_peds: %s: %s", url, str(exc)[:120])
            continue
        if got["total"] is None and got["reported"] is None:
            log.warning("flu_peds: couldn't read the pediatric deaths in %s", url)
            continue
        weeks[(y, w)] = {"season": season, "year": y, "week": w, "url": url, **got}
    rows = [weeks[k] for k in sorted(weeks)]
    # fill a missing total from the week before plus this week's deaths, and a missing weekly count from the totals
    prev = None
    for r in rows:
        if r["total"] is None and prev is not None and r["reported"] is not None:
            r["total"] = prev + r["reported"]
        if r["reported"] is None and prev is not None and r["total"] is not None:
            r["reported"] = r["total"] - prev
        prev = r["total"] if r["total"] is not None else prev
    new = {"season": season, "source": "CDC FluView weekly report", "weeks": rows}
    if new == old:
        return False
    write_json(path, new)
    log.info("flu_peds: %s season, %d weeks, total %s", season, len(rows), rows[-1]["total"] if rows else None)
    return True


def run() -> bool:
    return update()
