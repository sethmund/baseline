"""USDA APHIS: HPAI (H5N1) detections in wild birds, for the H5 section.

APHIS publishes no data file or API for these. Its wild bird page loads the full table into the browser and
offers a CSV button that writes the table out, so this opens the page in headless Chrome and clicks that button.
While the page loads it also notes which responses carried the table's data, and logs them: if one of those turns
out to be a stable address, a plain download can replace the browser later.

    python -m pipeline aphis                 fetch the CSV from APHIS (needs the playwright package and Chrome)
    python -m pipeline aphis --csv FILE      summarize a CSV downloaded by hand instead

If the fetch fails, the previous data/processed/wild_birds.json stays as it is.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import tempfile
from collections import Counter
from pathlib import Path

from .common import PROCESSED, area_code, now_utc, write_if_changed

log = logging.getLogger(__name__)

PAGE = "https://www.aphis.usda.gov/livestock-poultry-disease/avian/avian-influenza/hpai-detections/wild-birds"
COLUMNS = ("State", "County", "Collection Date", "Date Detected", "HPAI Strain", "Bird Species", "WOAH Classification")
RECENT_DAYS = 30
WEEKS = 52


# --- fetching -----------------------------------------------------------------------

def fetch_csv(timeout_ms: int = 90_000) -> bytes:
    """Load the APHIS page in headless Chrome and download what its CSV button writes."""
    from playwright.sync_api import sync_playwright   # only the daily job needs it

    seen = []
    def note(resp):
        kind = resp.headers.get("content-type", "")
        if resp.request.resource_type in ("xhr", "fetch") or "json" in kind or "csv" in kind:
            seen.append((resp.status, kind.split(";")[0], resp.url))

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)   # GitHub's runners come with Chrome
        except Exception:
            browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(accept_downloads=True, user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"))
            page.on("response", note)
            page.goto(PAGE, wait_until="networkidle", timeout=timeout_ms)
            button = page.get_by_role("button", name="CSV").first
            button.wait_for(state="visible", timeout=timeout_ms)
            with page.expect_download(timeout=timeout_ms) as dl:
                button.click()
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "wild-birds.csv"
                dl.value.save_as(path)
                data = path.read_bytes()
        finally:
            browser.close()
    for status, kind, url in seen:
        log.info("APHIS page loaded %s (%s, %s)", url, kind or "no type", status)
    return data


# --- summarizing --------------------------------------------------------------------

def read_rows(data: bytes) -> list[dict]:
    text = data.decode("utf-8-sig", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    missing = [c for c in COLUMNS if rows and c not in rows[0]]
    if not rows or missing:
        raise ValueError(f"unexpected CSV (missing {', '.join(missing) or 'rows'})")
    return rows


def parse_day(v: str) -> dt.date | None:
    v = (v or "").strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(v, fmt).date()
        except ValueError:
            pass
    return None


def summarize(rows: list[dict]) -> dict:
    """Detections by the date APHIS's lab confirmed them: the last 30 days by state, and a year of weeks."""
    found = [(parse_day(r["Date Detected"]), r) for r in rows]
    found = [(d, r) for d, r in found if d]
    latest = max(d for d, _ in found)
    start = latest - dt.timedelta(days=RECENT_DAYS - 1)
    recent = [r for d, r in found if d >= start]
    by_state = Counter(r["State"].strip() for r in recent)
    # weeks end on Saturday, like MMWR weeks
    last_end = latest + dt.timedelta(days=(5 - latest.weekday()) % 7)
    ends = [last_end - dt.timedelta(weeks=k) for k in range(WEEKS - 1, -1, -1)]
    weekly = Counter((d + dt.timedelta(days=(5 - d.weekday()) % 7)) for d, _ in found if d > ends[0] - dt.timedelta(days=7))
    return {
        "generated": now_utc().isoformat(), "source": PAGE, "latest": latest.isoformat(), "total": len(found),
        "recent_days": RECENT_DAYS, "recent": len(recent), "recent_states": len(by_state),
        "states": [{"name": n, "area": area_code(n) or "", "n": c} for n, c in by_state.most_common()],
        "weeks": [e.isoformat() for e in ends], "weekly": [weekly.get(e, 0) for e in ends],
    }


def validate(obj: dict) -> None:
    if obj["total"] < 1000:
        raise ValueError(f"only {obj['total']} detections; APHIS lists thousands")
    if (now_utc().date() - dt.date.fromisoformat(obj["latest"])).days > 120:
        raise ValueError(f"newest detection is {obj['latest']}; the table looks stale")
    if len(obj["weekly"]) != WEEKS:
        raise ValueError("bad weeks")


def run(out_dir: Path = PROCESSED, csv_path: Path | None = None) -> bool:
    path = out_dir / "wild_birds.json"
    try:
        data = csv_path.read_bytes() if csv_path else fetch_csv()
        obj = summarize(read_rows(data))
        validate(obj)
    except Exception as exc:
        log.warning("APHIS wild birds failed (%s); keeping the previous %s", exc,
                    path.name if path.exists() else "file (none yet)")
        return False
    write_if_changed(path, obj, compact=True)
    log.info("wild birds: %s detections in the %s days to %s", obj["recent"], RECENT_DAYS, obj["latest"])
    return True
