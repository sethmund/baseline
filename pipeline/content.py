"""Hand-written content: weekly note, selected papers, emerging events."""
from __future__ import annotations

import csv
import datetime as dt
import logging
from pathlib import Path

from .common import (CONTENT, PROCESSED, is_safe_url, load_json, mmwr_week_end, mmwr_week_of, now_utc,
                     write_if_changed)

log = logging.getLogger(__name__)
ENDED_VISIBLE_DAYS = 60
MAX_TEXT = 600


def clean(s, limit: int = MAX_TEXT) -> str:
    return " ".join(str(s or "").split())[:limit]


# --- weekly note ---------------------------------------------------------------

def parse_note(text: str) -> dict:
    meta, body = {}, text
    if "\n---" in text:
        head, body = text.split("\n---", 1)
        for line in head.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip()
    paragraphs = [clean(p, 1200) for p in body.strip().split("\n\n") if p.strip()]
    issue = meta.get("issue", "")
    return {"issue": int(issue) if issue.isdigit() else None, "date": meta.get("date", ""),
            "paragraphs": paragraphs[:6]}


# --- papers --------------------------------------------------------------------

def build_papers(obj: dict) -> dict:
    papers = []
    for p in obj.get("papers", []):
        url = str(p.get("url", ""))
        if not url.startswith("https://") or not is_safe_url(url):
            log.warning("skipping paper without an https url: %s", p.get("title"))
            continue
        papers.append({k: clean(p.get(k, ""), 300) for k in
                       ("journal", "title", "why", "pathogen", "place", "study_type")} | {"url": url})
    digest = obj.get("digest_url", "")
    return {"label": clean(obj.get("label", "Selected papers"), 80),
            "digest_url": digest if digest.startswith("https://") else "", "papers": papers}


# --- emerging events -----------------------------------------------------------

def read_counts(path: Path) -> list[tuple[dt.date, int, int | None, str]]:
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                day = dt.date.fromisoformat(r["date"].strip())
                cases = int(float(r["cum_cases"]))
            except (KeyError, ValueError, AttributeError):
                continue
            deaths_raw = (r.get("cum_deaths") or "").strip()
            deaths = int(float(deaths_raw)) if deaths_raw else None
            rows.append((day, cases, deaths, (r.get("source_url") or "").strip()))
    return sorted(rows)


def weekly_new(rows, start: dt.date, end: dt.date) -> list[dict]:
    """Carry the latest cumulative count to each MMWR week end, then difference."""
    if not rows:
        return []
    weeks = []
    wk_end = mmwr_week_end(*mmwr_week_of(start))
    last_end = mmwr_week_end(*mmwr_week_of(end))
    prev, i, cum = 0, 0, 0
    while wk_end <= last_end:
        while i < len(rows) and rows[i][0] <= wk_end:
            cum = rows[i][1]
            i += 1
        weeks.append({"week_ending": wk_end.isoformat(), "new": max(cum - prev, 0)})
        prev = max(prev, cum)
        wk_end += dt.timedelta(days=7)
    return weeks


def trend(weeks: list[dict], threshold: float) -> tuple[str, float | None]:
    if len(weeks) < 4:
        return "holding", None
    last2 = sum(w["new"] for w in weeks[-2:])
    prev2 = sum(w["new"] for w in weeks[-4:-2])
    if prev2 == 0:
        return ("growing" if last2 > 0 else "holding"), None
    change = (last2 - prev2) / prev2
    if change > threshold:
        return "growing", change
    if change < -threshold:
        return "slowing", change
    return "holding", change


def build_emerging(cfg: dict, folder: Path, today: dt.date) -> dict:
    threshold = float(cfg.get("growth_threshold", 0.2))
    active, ended = [], []
    for ev in cfg.get("events", []):
        eid = str(ev.get("id", ""))
        if not eid.replace("-", "").replace("_", "").isalnum():
            log.warning("skipping event with unsafe id %r", eid)
            continue
        base = {"id": eid, "pathogen": clean(ev.get("pathogen"), 80), "place": clean(ev.get("place"), 80),
                "scope": clean(ev.get("scope", "international"), 30),
                "source_name": clean(ev.get("source_name"), 80),
                "source_url": ev.get("source_url", "") if is_safe_url(ev.get("source_url", "")) else ""}
        if not ev.get("active", True):
            end = ev.get("ended", "")
            try:
                if end and (today - dt.date.fromisoformat(end)).days <= ENDED_VISIBLE_DAYS:
                    ended.append({**base, "ended": end})
            except ValueError:
                pass
            continue
        path = folder / f"{eid}.csv"
        rows = read_counts(path) if path.exists() else []
        try:
            declared = dt.date.fromisoformat(ev.get("declared", ""))
        except ValueError:
            declared = rows[0][0] if rows else today
        weeks = weekly_new(rows, declared, today)
        status, change = trend(weeks, threshold)
        latest = rows[-1] if rows else None
        active.append({**base, "declared": declared.isoformat(), "day": (today - declared).days,
                       "cases": latest[1] if latest else None, "deaths": latest[2] if latest else None,
                       "updated": latest[0].isoformat() if latest else "",
                       "stale": bool(latest and (today - latest[0]).days > 14),
                       "status": status, "change": None if change is None else round(change, 3),
                       "weekly": weeks[-12:], "what_it_means": clean(ev.get("what_it_means"), 300)})
    return {"generated": now_utc().isoformat(), "active": active, "ended": ended}


def run(out_dir: Path = PROCESSED, content_dir: Path = CONTENT) -> None:
    note_path = content_dir / "note.md"
    note = parse_note(note_path.read_text(encoding="utf-8")) if note_path.exists() else {"paragraphs": []}
    write_if_changed(out_dir / "note.json", note)
    write_if_changed(out_dir / "papers.json", build_papers(load_json(content_dir / "papers.json")))
    events = load_json(content_dir / "emerging" / "events.json")
    write_if_changed(out_dir / "emerging.json", build_emerging(events, content_dir / "emerging", dt.date.today()))
    log.info("content built")
