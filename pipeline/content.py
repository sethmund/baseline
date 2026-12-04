"""Hand-written content: weekly note and selected papers."""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import urllib.parse
from pathlib import Path

from .common import (CONTENT, PROCESSED, RAW, http_get, is_safe_url, load_json,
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
    papers.sort(key=lambda p: (p["published"] or p["added"], p["added"]), reverse=True)  # newest publication first
    return papers


def run(out_dir: Path = PROCESSED, content_dir: Path = CONTENT, fetch=None) -> None:
    note_path = content_dir / "note.md"
    note = parse_note(note_path.read_text(encoding="utf-8")) if note_path.exists() else {"paragraphs": []}
    write_if_changed(out_dir / "note.json", note)
    if note.get("issue") and note.get("paragraphs"):   # every issue's note, for the weekly archive
        notes_path = out_dir / "notes.json"
        notes = [n for n in (load_json(notes_path) if notes_path.exists() else []) if n.get("issue") != note["issue"]]
        notes.append(note)
        write_if_changed(notes_path, sorted(notes, key=lambda n: n["issue"]))
    papers_md = content_dir / "papers.md"
    cache_path = META_CACHE if out_dir == PROCESSED else out_dir / "papers_meta.json"
    cache = load_json(cache_path) if cache_path.exists() else {}
    entries = parse_papers_md(papers_md.read_text(encoding="utf-8")) if papers_md.exists() else []
    papers = build_papers(entries, cache, fetch)
    write_if_changed(out_dir / "papers.json", {"papers": papers})
    if cache:
        write_if_changed(cache_path, dict(sorted(cache.items())))
    log.info("content built")
