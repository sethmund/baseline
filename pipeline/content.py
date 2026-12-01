"""Hand-written content: weekly note, selected papers, emerging events."""
from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import re
import urllib.parse
from pathlib import Path

from .common import (CONTENT, PROCESSED, RAW, http_get, is_safe_url, load_json, mmwr_week_end, mmwr_week_of,
                     now_utc, write_if_changed)
from .feeds import strip_html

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
# content/papers.md: one block per paper, blank line between blocks, "key: value" lines.
# Only url (or doi) is required; title, journal, date and authors are looked up from Crossref
# by DOI and cached in data/raw/papers_meta.json. Anything you write yourself wins.

PAPER_FIELDS = ("url", "doi", "added", "why", "pathogen", "place", "type", "title", "journal", "published", "authors")
DOI_RX = re.compile(r"(10\.\d{4,9}/[^\s?#]+)", re.I)
META_CACHE = RAW / "papers_meta.json"


def parse_papers_md(text: str) -> list[dict]:
    entries, cur = [], {}
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s.startswith("#"):
            continue
        if not s:
            if cur:
                entries.append(cur)
            cur = {}
            continue
        if s.lower().startswith("https://") and "url" not in cur:
            cur["url"] = s
            continue
        key, sep, val = s.partition(":")
        key = key.strip().lower()
        if sep and key in PAPER_FIELDS:
            cur[key] = val.strip()
        elif cur.get("why"):            # a long "why" wrapped onto the next line
            cur["why"] += " " + s
        else:
            log.warning("papers.md line %d not understood: %s", n, s[:60])
    if cur:
        entries.append(cur)
    return entries


def doi_of(entry: dict) -> str:
    for src in (entry.get("doi", ""), urllib.parse.unquote(entry.get("url", ""))):
        m = DOI_RX.search(src)
        if m:
            doi = re.sub(r"(v\d+)?(\.full(\.pdf)?|\.abstract)?$", "", m.group(1).rstrip("./"))
            return doi.lower()
    return ""


def crossref_meta(msg: dict) -> dict:
    """Pull what the page needs out of a Crossref /works message."""
    title = strip_html((msg.get("title") or [""])[0])
    preprint = msg.get("type") == "posted-content"
    journal = ((msg.get("short-container-title") or [""])[0] if len((msg.get("container-title") or [""])[0]) > 40
               else "") or (msg.get("container-title") or [""])[0]
    if preprint:
        journal = ((msg.get("institution") or [{}])[0].get("name") or msg.get("publisher") or "Preprint")
    date = ""
    for k in ("published-online", "published-print", "posted", "published", "issued"):
        parts = ((msg.get(k) or {}).get("date-parts") or [[]])[0]
        if parts and parts[0]:
            date = "-".join(f"{x:02d}" if i else str(x) for i, x in enumerate((parts + [1, 1])[:3]))
            break
    authors = msg.get("author") or []
    first = (authors[0].get("family") or authors[0].get("name") or "") if authors else ""
    if first and len(authors) > 1:
        first += " et al."
    return {"title": title, "journal": strip_html(journal), "published": date, "authors": first, "preprint": preprint}


def lookup_doi(doi: str, fetch=None) -> dict | None:
    fetch = fetch or (lambda u: http_get(u, headers={"User-Agent": "Baseline (https://endemicity.org)"},
                                        timeout=20, attempts=2))
    try:
        return crossref_meta(json.loads(fetch("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/:;()._-")))["message"])
    except Exception as e:   # offline, rate limited, or an unknown DOI: the paper waits for the next run
        log.warning("Crossref lookup failed for %s: %s", doi, e)
        return None


def build_papers(entries: list[dict], cache: dict, fetch=None) -> list[dict]:
    papers = []
    for e in entries:
        doi = doi_of(e)
        url = e.get("url") or (f"https://doi.org/{doi}" if doi else "")
        if not url.startswith("https://") or not is_safe_url(url):
            log.warning("skipping paper without an https url: %s", e.get("title") or url)
            continue
        if doi and doi not in cache:
            meta = lookup_doi(doi, fetch)
            if meta:
                cache[doi] = meta
        meta = cache.get(doi, {}) if doi else {}
        title = clean(e.get("title") or meta.get("title"), 300)
        if not title:
            log.warning("skipping %s: no title (add a title: line, or check the DOI)", url)
            continue
        added = e.get("added", "")
        try:
            dt.date.fromisoformat(added)
        except ValueError:
            if added:
                log.warning("papers.md: added date %r isn't YYYY-MM-DD", added)
            added = meta.get("published", "")
        papers.append({"title": title, "url": url, "doi": doi,
                       "journal": clean(e.get("journal") or meta.get("journal"), 120),
                       "published": clean(e.get("published") or meta.get("published"), 10),
                       "authors": clean(e.get("authors") or meta.get("authors"), 120),
                       "preprint": bool(meta.get("preprint")) and not e.get("journal"),
                       "added": added, "why": clean(e.get("why"), 600),
                       "pathogen": clean(e.get("pathogen"), 80), "place": clean(e.get("place"), 80),
                       "study_type": clean(e.get("type"), 80)})
    papers.sort(key=lambda p: (p["added"], p["published"]), reverse=True)
    return papers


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


def run(out_dir: Path = PROCESSED, content_dir: Path = CONTENT, fetch=None) -> None:
    note_path = content_dir / "note.md"
    note = parse_note(note_path.read_text(encoding="utf-8")) if note_path.exists() else {"paragraphs": []}
    write_if_changed(out_dir / "note.json", note)
    papers_md = content_dir / "papers.md"
    cache_path = META_CACHE if out_dir == PROCESSED else out_dir / "papers_meta.json"
    cache = load_json(cache_path) if cache_path.exists() else {}
    entries = parse_papers_md(papers_md.read_text(encoding="utf-8")) if papers_md.exists() else []
    papers = build_papers(entries, cache, fetch)
    write_if_changed(out_dir / "papers.json", {"papers": papers})
    if cache:
        write_if_changed(cache_path, dict(sorted(cache.items())))
    events = load_json(content_dir / "emerging" / "events.json")
    write_if_changed(out_dir / "emerging.json", build_emerging(events, content_dir / "emerging", dt.date.today()))
    log.info("content built")
