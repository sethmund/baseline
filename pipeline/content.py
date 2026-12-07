"""Hand-written content: the weekly note."""
from __future__ import annotations

import logging
from pathlib import Path

from .common import CONTENT, PROCESSED, load_json, write_if_changed

log = logging.getLogger(__name__)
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


def run(out_dir: Path = PROCESSED, content_dir: Path = CONTENT, fetch=None) -> None:
    note_path = content_dir / "note.md"
    note = parse_note(note_path.read_text(encoding="utf-8")) if note_path.exists() else {"paragraphs": []}
    write_if_changed(out_dir / "note.json", note)
    if note.get("issue") and note.get("paragraphs"):   # every issue's note, for the weekly archive
        notes_path = out_dir / "notes.json"
        notes = [n for n in (load_json(notes_path) if notes_path.exists() else []) if n.get("issue") != note["issue"]]
        notes.append(note)
        write_if_changed(notes_path, sorted(notes, key=lambda n: n["issue"]))
    log.info("content built")
