"""Shared helpers: paths, JSON I/O, HTTP, MMWR weeks, areas."""
from __future__ import annotations

import datetime as dt
import gzip
import http.client
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
CONTENT = ROOT / "content"
DATA = ROOT / "data"
PROCESSED = DATA / "processed"
SAMPLE = DATA / "sample"
RAW = DATA / "raw"
WEB = ROOT / "web"
SITE = ROOT / "site"

USER_AGENT = "endemicity-baseline/1.0 (+https://github.com/sethmund/baseline)"
MAX_RESPONSE_BYTES = 20 * 1024 * 1024


def load_json(path: Path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, obj, *, compact: bool = False) -> None:
    """Write JSON atomically so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":") if compact else None,
                      indent=None if compact else 2, sort_keys=False)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.write("\n")
    os.replace(tmp, path)


def write_if_changed(path: Path, obj, *, ignore: tuple[str, ...] = ("generated",), compact: bool = False) -> bool:
    """Write only when something other than the ignored keys changed (keeps git history quiet)."""
    if path.exists():
        try:
            old = load_json(path)
        except (OSError, ValueError):
            old = None
        if isinstance(old, dict) and isinstance(obj, dict):
            strip = lambda d: {k: v for k, v in d.items() if k not in ignore}  # noqa: E731
            if strip(old) == strip(json.loads(json.dumps(obj))):
                return False
    write_json(path, obj, compact=compact)
    return True


def write_json_gz(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))


def http_get(url: str, *, headers: dict | None = None, timeout: int = 60, attempts: int = 4) -> bytes:
    """GET a URL over HTTPS with a size cap, retrying dropped connections and server errors."""
    if urllib.parse.urlparse(url).scheme != "https":
        raise ValueError(f"refusing non-https URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (https enforced above)
                data = resp.read(MAX_RESPONSE_BYTES + 1)
            break
        except urllib.error.HTTPError as exc:
            if exc.code < 500 and exc.code != 429 or attempt == attempts:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            # HTTPException covers IncompleteRead: the server closed the connection partway through the body
            if attempt == attempts:
                raise
        time.sleep(5 * attempt)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError(f"response from {url} exceeds {MAX_RESPONSE_BYTES} bytes")
    return data


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def is_safe_url(url: str) -> bool:
    """Only http(s) links with a host make it onto the page."""
    try:
        p = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc)


# --- MMWR weeks -------------------------------------------------------------

def mmwr_week1_start(year: int) -> dt.date:
    """MMWR week 1 is the first Sunday-to-Saturday week with at least 4 days in the year."""
    jan1 = dt.date(year, 1, 1)
    dow = (jan1.weekday() + 1) % 7  # Sunday=0
    start = jan1 - dt.timedelta(days=dow)
    if dow > 3:  # Jan 1 is Thu-Sat, so that week belongs to the previous year
        start += dt.timedelta(days=7)
    return start


def mmwr_week_end(year: int, week: int) -> dt.date:
    return mmwr_week1_start(year) + dt.timedelta(days=7 * (week - 1) + 6)


def mmwr_weeks_in_year(year: int) -> int:
    return (mmwr_week1_start(year + 1) - mmwr_week1_start(year)).days // 7


def mmwr_week_of(day: dt.date) -> tuple[int, int]:
    year = day.year + 1
    while mmwr_week1_start(year) > day:
        year -= 1
    return year, (day - mmwr_week1_start(year)).days // 7 + 1


# --- Reporting areas ----------------------------------------------------------

# NNDSS 'states' values vary in case and punctuation by year ("US RESIDENTS",
# "U.S. Residents"). Areas are matched on a normalized key.
AREAS = [
    ("US", "US RESIDENTS", "United States"),
    ("AL", "ALABAMA", "Alabama"), ("AK", "ALASKA", "Alaska"), ("AZ", "ARIZONA", "Arizona"),
    ("AR", "ARKANSAS", "Arkansas"), ("CA", "CALIFORNIA", "California"), ("CO", "COLORADO", "Colorado"),
    ("CT", "CONNECTICUT", "Connecticut"), ("DE", "DELAWARE", "Delaware"),
    ("DC", "DISTRICT OF COLUMBIA", "District of Columbia"), ("FL", "FLORIDA", "Florida"),
    ("GA", "GEORGIA", "Georgia"), ("HI", "HAWAII", "Hawaii"), ("ID", "IDAHO", "Idaho"),
    ("IL", "ILLINOIS", "Illinois"), ("IN", "INDIANA", "Indiana"), ("IA", "IOWA", "Iowa"),
    ("KS", "KANSAS", "Kansas"), ("KY", "KENTUCKY", "Kentucky"), ("LA", "LOUISIANA", "Louisiana"),
    ("ME", "MAINE", "Maine"), ("MD", "MARYLAND", "Maryland"), ("MA", "MASSACHUSETTS", "Massachusetts"),
    ("MI", "MICHIGAN", "Michigan"), ("MN", "MINNESOTA", "Minnesota"), ("MS", "MISSISSIPPI", "Mississippi"),
    ("MO", "MISSOURI", "Missouri"), ("MT", "MONTANA", "Montana"), ("NE", "NEBRASKA", "Nebraska"),
    ("NV", "NEVADA", "Nevada"), ("NH", "NEW HAMPSHIRE", "New Hampshire"), ("NJ", "NEW JERSEY", "New Jersey"),
    ("NM", "NEW MEXICO", "New Mexico"), ("NY", "NEW YORK", "New York (excluding NYC)"),
    ("NYC", "NEW YORK CITY", "New York City"), ("NC", "NORTH CAROLINA", "North Carolina"),
    ("ND", "NORTH DAKOTA", "North Dakota"), ("OH", "OHIO", "Ohio"), ("OK", "OKLAHOMA", "Oklahoma"),
    ("OR", "OREGON", "Oregon"), ("PA", "PENNSYLVANIA", "Pennsylvania"), ("RI", "RHODE ISLAND", "Rhode Island"),
    ("SC", "SOUTH CAROLINA", "South Carolina"), ("SD", "SOUTH DAKOTA", "South Dakota"),
    ("TN", "TENNESSEE", "Tennessee"), ("TX", "TEXAS", "Texas"), ("UT", "UTAH", "Utah"),
    ("VT", "VERMONT", "Vermont"), ("VA", "VIRGINIA", "Virginia"), ("WA", "WASHINGTON", "Washington"),
    ("WV", "WEST VIRGINIA", "West Virginia"), ("WI", "WISCONSIN", "Wisconsin"), ("WY", "WYOMING", "Wyoming"),
]
AREA_BY_KEY = {key: code for code, key, _ in AREAS}
AREA_NAMES = {code: name for code, _, name in AREAS}


def normalize_area(raw: str) -> str:
    return " ".join(raw.upper().replace(".", "").replace("NON-US", "NON-US").split())


def area_code(raw: str) -> str | None:
    return AREA_BY_KEY.get(normalize_area(raw))
