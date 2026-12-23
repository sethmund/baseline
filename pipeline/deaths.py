"""Deaths for the In focus cards, where a source has them. NNDSS's weekly tables carry cases, not deaths, so:

- measles: CDC's measles page, "U.S. Deaths" table (deaths so far this year, updated weekly). The page gives
  no deaths by week, so each rise in the total is saved under the MMWR week it was seen, in
  data/processed/measles_deaths.json, for the measles page's deaths chart. That file is also edited by hand:
  "unplaced" holds deaths not yet put in a week (this year's first 22, which predate the saving).
- COVID-19 and influenza: NCHS provisional death certificate counts by week (data.cdc.gov r8kw-7aab), summed
  over the respiratory season from MMWR week 40. The latest weeks are incomplete and fill in over the next
  weeks. RSV has no weekly death count there.
- influenza in children: the season total from CDC FluView (flu_peds.json)

The NCHS weeks also go, for the US and each state, to resp_deaths.json: the COVID-19 and flu pages' deaths
chart (last 26 weeks). NCHS suppresses state weeks with 1-9 deaths (the field is missing); those are kept as null.

A source that can't be read keeps its last value, so one failure never blanks a card.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path

from .common import PROCESSED, http_get, load_json, mmwr_week_of, now_utc, write_if_changed
from .flu_peds import SEASON_START_WEEK, page_text, season_of

log = logging.getLogger(__name__)
OUT = PROCESSED / "deaths.json"
MEASLES_WEEKS = PROCESSED / "measles_deaths.json"
RESP_OUT = PROCESSED / "resp_deaths.json"
RESP_WEEKS = 26
MEASLES_URL = "https://www.cdc.gov/measles/data-research/index.html"
NCHS_DATASET = "r8kw-7aab"
NCHS_URL = f"https://data.cdc.gov/d/{NCHS_DATASET}"


def measles_deaths(text: str, year: int) -> int | None:
    """Deaths this year from the measles page's "U.S. Deaths" table: columns this year, last year; row
    "Total Deaths". None if the table isn't there or its first column isn't this year."""
    m = re.search(r"U\.S\. Deaths\b(.{0,300}?)Total Deaths\s*([\d,]+)", text, re.S)
    if not m:
        return None
    head = re.findall(r"\b(20\d\d)\b", m.group(1))
    if not head or int(head[0]) != year:
        return None
    return int(m.group(2).replace(",", ""))


def record_measles_weeks(total: int, year: int, today: dt.date, path: Path = MEASLES_WEEKS) -> dict:
    """Put any rise in CDC's measles death total into this MMWR week, and return the year's record:
    {"<week>": deaths reported that week, ..., "unplaced": deaths not yet put in a week}. A total lower than
    what's recorded (CDC took a death back) changes nothing: fix the file by hand."""
    data = load_json(path) if path.exists() else {}
    rec = {k: int(v) for k, v in data.get(str(year), {}).items()}
    have = sum(rec.values())
    if total > have:
        wy, week = mmwr_week_of(today)
        week = 1 if wy < year else week   # the first days of January can fall in last year's week 52/53
        rec[str(week)] = rec.get(str(week), 0) + total - have
        data[str(year)] = dict(sorted(rec.items(), key=lambda kv: (kv[0] == "unplaced", int(kv[0]) if kv[0].isdigit() else 0)))
        write_if_changed(path, data)
    elif total < have:
        log.warning("deaths: CDC's measles total (%s) is below the %s saved by week; fix %s by hand", total, have, path.name)
    return rec


def season_deaths(rows: list[dict], start: str) -> dict | None:
    """Sum NCHS weekly rows for the US from the season's first week."""
    weeks = sorted((r for r in rows if r.get("group") == "By Week" and r.get("state") == "United States"
                    and (r.get("end_date") or "")[:10] >= start), key=lambda r: r["end_date"])
    if not weeks:
        return None
    num = lambda v: int(float(v)) if v not in (None, "") else 0
    return {"covid": sum(num(r.get("covid_19_deaths")) for r in weeks),
            "flu": sum(num(r.get("influenza_deaths")) for r in weeks),
            "since": weeks[0]["start_date"][:10] if weeks[0].get("start_date") else start,
            "through": weeks[-1]["end_date"][:10], "weeks": len(weeks),
            "as_of": (weeks[-1].get("data_as_of") or "")[:10]}


def resp_series(rows: list[dict], start: str, season_start_date: str) -> dict:
    """NCHS weekly rows (all areas) as {"areas": {code: {"covid": [[end_date, n|None], ...], "flu": [...]}}}.
    New York City is added into New York; a week where either is suppressed is suppressed."""
    from .resp import STATE_NAMES
    by_name = {v: k for k, v in STATE_NAMES.items() if k != "NYC"}
    by_name.update({"United States": "US", "New York City": "NYC"})
    num = lambda v: int(float(v)) if v not in (None, "") else None   # noqa: E731
    got: dict = {}
    for r in rows:
        code, end = by_name.get(r.get("state", "")), (r.get("end_date") or "")[:10]
        if r.get("group") != "By Week" or not code or end < start:
            continue
        got.setdefault(code, {})[end] = (num(r.get("covid_19_deaths")), num(r.get("influenza_deaths")))
    if "NYC" in got and "NY" in got:
        nyc = got.pop("NYC")
        add = lambda a, b: None if a is None or b is None else a + b   # noqa: E731
        got["NY"] = {d: tuple(add(a, b) for a, b in zip(v, nyc.get(d, (0, 0)))) for d, v in got["NY"].items()}
    got.pop("NYC", None)
    areas = {}
    for code, weeks in got.items():
        days = sorted(weeks)[-RESP_WEEKS:]
        areas[code] = {"covid": [[d, weeks[d][0]] for d in days], "flu": [[d, weeks[d][1]] for d in days]}
    return {"season_start": season_start_date, "areas": areas}


def season_start(today: dt.date) -> tuple[str, str]:
    """The season name and the end date of its MMWR week 40."""
    year, week = mmwr_week_of(today)
    season = season_of(year, week)
    first = int(season[:4])
    day = dt.date(first, 9, 1)
    while mmwr_week_of(day) != (first, SEASON_START_WEEK):
        day += dt.timedelta(days=1)
    while mmwr_week_of(day + dt.timedelta(days=1)) == (first, SEASON_START_WEEK):
        day += dt.timedelta(days=1)
    return season, day.isoformat()


def update(fetch=http_get, soql=None, path: Path = OUT, peds_path: Path = PROCESSED / "flu_peds.json",
           today: dt.date | None = None, measles_path: Path = MEASLES_WEEKS,
           resp_path: Path = RESP_OUT) -> bool:
    today = today or now_utc().date()
    old = load_json(path) if path.exists() else {}
    out = {"generated": now_utc().isoformat(), "measles": old.get("measles"), "resp": old.get("resp"),
           "flu_peds": old.get("flu_peds")}

    try:
        n = measles_deaths(page_text(fetch(MEASLES_URL).decode("utf-8", "replace")), today.year)
        if n is None:
            log.warning("deaths: couldn't read the measles deaths table")
        else:
            out["measles"] = {"year": today.year, "deaths": n, "source": "CDC", "url": MEASLES_URL}
            record_measles_weeks(n, today.year, today, measles_path)
    except Exception as exc:
        log.warning("deaths: measles page: %s", str(exc)[:160])

    season, start = season_start(today)
    try:
        if soql is None:
            from .resp import soql
        first = min(start, (today - dt.timedelta(weeks=RESP_WEEKS + 2)).isoformat())
        # group is a reserved word in SoQL: without the backticks the query is refused (HTTP 400)
        rows = soql(NCHS_DATASET, {"$where": f"`group` = 'By Week' AND end_date >= '{first}'", "$limit": "10000"})
        got = season_deaths(rows, start)
        series = resp_series(rows, first, start)
        if series["areas"].get("US"):
            as_of = max((r.get("data_as_of") or "")[:10] for r in rows)
            write_if_changed(resp_path, {"generated": now_utc().isoformat(), "as_of": as_of, **series,
                                         "source": "NCHS provisional death certificates", "url": NCHS_URL})
        if got:
            out["resp"] = {"season": season, **got, "source": "NCHS provisional death certificates", "url": NCHS_URL}
    except Exception as exc:
        log.warning("deaths: NCHS: %s", str(exc)[:160])
    if out["resp"] and out["resp"].get("season") != season:
        out["resp"] = None   # last season's totals never stand in for this one's

    if peds_path.exists():
        peds = load_json(peds_path)
        totals = [w["total"] for w in peds.get("weeks", []) if w.get("total") is not None]
        if peds.get("season") == season and totals:
            out["flu_peds"] = {"season": season, "deaths": totals[-1], "source": "CDC FluView"}
    if (out["measles"] or {}).get("year") not in (None, today.year):
        out["measles"] = None
    changed = write_if_changed(path, out)
    log.info("deaths: measles %s, resp %s, children (flu) %s", (out["measles"] or {}).get("deaths"),
             {k: (out["resp"] or {}).get(k) for k in ("covid", "flu")}, (out["flu_peds"] or {}).get("deaths"))
    return changed


def run() -> bool:
    return update()
