"""Infectious disease news: three-tier ingestion, dedup, 48-hour story clustering, ranking.

Tier 1  direct RSS from agencies, journals and specialty outlets (plus site-scoped
        Google News for those without a usable feed)
Tier 2  wire and national health desks via site-scoped Google News, kept only when
        a headline or summary names a pathogen or epi term
Tier 3  keyword-first Google News and GDELT queries that can surface any outlet

Every feed is fetched independently; a dead feed is logged and skipped.
Only headline, link, outlet and date are published; article text is used for
matching and scoring, then discarded.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import time
import urllib.parse
from pathlib import Path

from .common import (AREA_NAMES, CONFIG, CONTENT, DATA, PROCESSED, http_get, is_safe_url, load_json, mmwr_week_of,
                     now_utc, write_json)
from .feeds import parse_date, parse_feed, parse_who_don, strip_html

log = logging.getLogger(__name__)
STATE = DATA / "state" / "news_state.json"
TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|mc_|ocid$|cmpid$|smid$|ref$|ref_src$|src$|cid$|_ga$|guccounter$|taid$|ito$)")
NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?![\w.]|%)")
COUNTY = re.compile(r"(?<![\w.])((?:St\.|Ste\.|Saint) [A-Z][a-z]+|[A-Z][a-z]+(?: [A-Z][a-z]+)?) County\b")   # St. Joseph County
STATES = sorted((n for c, n in AREA_NAMES.items() if c not in ("US", "NYC")), key=len, reverse=True)


# --- URLs and domains ------------------------------------------------------------

def canonical_url(url: str) -> str:
    """Lowercase host, no www, no fragment, no tracking parameters, no trailing slash."""
    p = urllib.parse.urlsplit(url.strip())
    host = p.netloc.lower().removeprefix("www.").removeprefix("m.")
    query = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k.lower())]
    path = re.sub(r"/+$", "", p.path) or "/"
    return urllib.parse.urlunsplit(("https" if p.scheme in ("http", "https") else p.scheme, host, path,
                                    urllib.parse.urlencode(sorted(query)), ""))


def registered_domain(host_or_url: str) -> str:
    host = urllib.parse.urlsplit(host_or_url).netloc if "://" in host_or_url else host_or_url
    host = host.lower().removeprefix("www.").split(":")[0]
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "gov", "ac", "net", "edu", "go", "or", "ne", "gc") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def tier_of(domain: str, cfg: dict, outlet: str = "") -> str:
    """The outlet's class. A site on none of the lists is "local" only when it looks like local news (a station's
    call letters, a newspaper's name, a known local site); anything else is "other": SEO and content farms,
    rewrite sites and the like rank well below real coverage."""
    for tier in ("agency", "trade", "wire", "national"):
        for d in cfg["domains"][tier]:
            if domain == d or domain.endswith("." + d) or registered_domain(d) == domain:
                return tier
    return "local" if local_news(domain, outlet, cfg) else "other"


_LOCAL_RX: dict = {}


def local_news(domain: str, outlet: str, cfg: dict) -> bool:
    ln = cfg.get("local_news")
    if not ln:
        return True   # no rules configured: every unlisted site counts as local, as before
    key = id(ln)
    if key not in _LOCAL_RX:
        _LOCAL_RX.clear()
        _LOCAL_RX[key] = (re.compile("|".join(f"(?:{x})" for x in ln["domain_patterns"]), re.I),
                          re.compile("|".join(f"(?:{x})" for x in ln["outlet_patterns"])),
                          re.compile(r"\b(?:" + "|".join(map(re.escape, ln["outlet_words"])) + r")\b"),
                          {d.lower() for d in ln["domains"]}, {d.lower() for d in ln.get("not_local", [])})
    dom_rx, name_rx, word_rx, known, never = _LOCAL_RX[key]
    reg = registered_domain(domain or "").lower()
    if reg in never or (domain or "").lower() in never:
        return False
    if re.search(r"\.(?:edu|gov)(?:\.[a-z]{2})?$", (domain or "").lower()):
        return True   # universities and local governments: primary sources, not content farms
    label = reg.split(".")[0]
    return bool(reg in known or (domain or "").lower() in known or dom_rx.fullmatch(label)
                or name_rx.search(outlet or "") or word_rx.search(outlet or ""))


# --- matching ----------------------------------------------------------------------

def location_terms(cfg: dict) -> dict:
    """Place names to match in headlines: the countries and regions in config, plus regions and cities that stand
    for their country (Telangana -> India)."""
    return {**{n: n for n in cfg["locations"]}, **cfg.get("location_aliases", {})}


def compile_terms(terms) -> list[tuple[re.Pattern, str]]:
    """Plain terms match as whole words; a term starting "re:" is a pattern, for a disease a headline describes
    without naming ("respiratory virus that causes ... paralysis" is enterovirus D68)."""
    items = terms.items() if isinstance(terms, dict) else ((t, t) for t in terms)
    rx = lambda k: k[3:] if k.startswith("re:") else rf"(?<![\w]){re.escape(k)}(?![\w])"
    out = []
    for k, v in sorted(items, key=lambda kv: -len(kv[0])):
        pat = re.compile(rx(k), re.I)
        if k.startswith("re:"):
            DESCRIBED.add(pat.pattern)
        out.append((pat, v))
    return out


DESCRIBED: set[str] = set()   # "re:" patterns: a disease the headline only describes


def find_pathogens(text: str, pats) -> list[str]:
    """Longest terms win and claim their text, so "Rift Valley fever" isn't also "valley fever".
    Listed in the order they first appear, so the headline's lead pathogen comes first."""
    first, taken, generic_only, described = {}, [], set(), set()
    for rx, name in pats:  # already sorted longest first
        for m in rx.finditer(text):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            taken.append(m.span())
            if rx.pattern in DESCRIBED and name not in first:
                described.add(name)
            elif rx.pattern not in DESCRIBED:
                described.discard(name)
            if name not in first:
                first[name] = m.start()
                generic_only.add(name)
            first[name] = min(first[name], m.start())
            if m.group(0).lower() not in GENERIC_FLU:
                generic_only.discard(name)
    seen = sorted(first, key=first.get)
    # a disease only described ("virus ... paralysis") gives way to one the headline names ("polio virus")
    if described and len(seen) > len(described):
        seen = [n for n in seen if n not in described]
    # "H5N5 bird flu": a named subtype beats the H5N1 that "bird flu" stands for by default
    if "H5N1" in generic_only and any(re.fullmatch(r"H\d+N\d+v?", n) and n != "H5N1" for n in seen):
        seen.remove("H5N1")
    return seen


GENERIC_FLU = {"bird flu", "avian influenza"}


# Place names that are part of a pathogen or disease name, not where the story happened:
# Salmonella serotypes (Salmonella Kentucky, S. enterica serovar Virginia), Colorado tick fever,
# Crimean-Congo hemorrhagic fever, St. Louis encephalitis.
NAMED_FOR_PLACE = re.compile(
    r"\b(?:Salmonella|S\. enterica)(?: enterica)?(?: (?:serovar|serotype|ser\.))? (?:New |North |South |West )?[A-Z][a-z]+"
    r"|(?i:\bColorado tick fever|\bCrimean[- ]Congo|\bSt\.? Louis encephalitis)")


# what a state's people are called ("Two more Pennsylvanians die from measles"); left out where the word is
# also a newspaper or something else (Oregonian, Tennessean, Oklahoman, New Yorker, Hawaiian, Georgian)
STATE_DEMONYMS = {
    "Pennsylvanian": "Pennsylvania", "Hoosier": "Indiana", "Texan": "Texas", "Ohioan": "Ohio", "Floridian": "Florida",
    "Californian": "California", "Coloradan": "Colorado", "Minnesotan": "Minnesota", "Michigander": "Michigan",
    "Wisconsinite": "Wisconsin", "Utahn": "Utah", "Arizonan": "Arizona", "Kentuckian": "Kentucky", "Iowan": "Iowa",
    "Kansan": "Kansas", "Nebraskan": "Nebraska", "Alabamian": "Alabama", "Louisianan": "Louisiana",
    "Mississippian": "Mississippi", "Nevadan": "Nevada", "Idahoan": "Idaho", "Montanan": "Montana",
    "Alaskan": "Alaska", "Marylander": "Maryland", "Vermonter": "Vermont", "Mainer": "Maine",
    "New Mexican": "New Mexico", "Arkansan": "Arkansas", "Illinoisan": "Illinois", "Delawarean": "Delaware",
    "South Carolinian": "South Carolina", "North Carolinian": "North Carolina", "Virginian": "Virginia",
    "West Virginian": "West Virginia", "Missourian": "Missouri", "Connecticuter": "Connecticut",
    "New Jerseyan": "New Jersey", "Rhode Islander": "Rhode Island", "North Dakotan": "North Dakota",
    "South Dakotan": "South Dakota", "Wyomingite": "Wyoming", "Washingtonian": "Washington",
}
_DEMONYM_RX = [(re.compile(rf"\b{re.escape(k)}s?\b"), v) for k, v in sorted(STATE_DEMONYMS.items(), key=lambda kv: -len(kv[0]))]


def find_location(title: str, countries) -> str:
    title = NAMED_FOR_PLACE.sub(" ", title)
    for s in STATES:
        if re.search(rf"\b{re.escape(s)}\b", title):
            return s
    for rx, state in _DEMONYM_RX:
        if rx.search(title):
            return state
    for rx, state in us_city_terms():
        if rx.search(title):
            return state
    hits = [(m.start(), -len(m.group(0)), name) for rx, name in countries if (m := rx.search(title))]
    if hits:   # the first country the headline names ("outbreak in Japan ...; Singapore on alert" is Japan)
        name = min(hits)[2]   # and at the same spot, the longer name ("South Sudan", not "Sudan")
        return {"DRC": "Congo", "UK": "United Kingdom", "NYC": "New York City"}.get(name, name)
    m = COUNTY.search(title)
    return f"{m.group(1)} County" if m else ""


_US_CITIES: list | None = None


def us_city_terms() -> list:
    """config/news.json us_cities, compiled once: "Typhus outbreaks in Los Angeles" is a California story."""
    global _US_CITIES
    if _US_CITIES is None:
        path = CONFIG / "news.json"
        _US_CITIES = compile_terms(load_json(path).get("us_cities", {})) if path.exists() else []
    return _US_CITIES


US_RX = re.compile(r"\bU\.S\.|\bUS\b|\bUnited States\b|\bAmericans?\b")


WORLD_BODY = re.compile(r"\bWHO\b|\bW\.H\.O\.|\bUNICEF\b|\bU\.?N\.? |\bUnited Nations\b|\bAfrica CDC\b")   # their news isn't the outlet's country


def is_us(location: str, title: str) -> bool:
    return location in STATES or location.endswith(" County") or bool(US_RX.search(NAMED_FOR_PLACE.sub(" ", title)))


ORDINAL_WORDS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
                 "eighth": 8, "ninth": 9, "tenth": 10}
_N = r"(\d{1,3}(?:,\d{3})+|\d+)"
DEATH_RX = [
    re.compile(_N + r"(?:st|nd|rd|th)\b[\w\s-]{0,30}?\bdeath", re.I),                       # 4th measles death
    re.compile(r"\b(" + "|".join(ORDINAL_WORDS) + r")\b[\w\s-]{0,30}?\bdeath", re.I),          # third measles-related death
    re.compile(r"\bdeaths?\s+(?:in\s+[A-Z][\w.]*(?:\s+[A-Z][\w.]*)?\s+|have\s+|now\s+)?"
               r"(?:tops?|exceeds?|surpass(?:es)?|reach(?:es)?|rises? to|climbs? to|hits?|pass(?:es)?)\s+"
               + _N + r"(?!\d|,\d)(?!\s*(?:cases|infections|people|patients))", re.I),                  # deaths top 6,000
    re.compile(r"\bdeath toll\b[\w\s]{0,12}?\b(?:to|at|reaches|hits|of|now|is)\s+" + _N + r"(?!\s*(?:cases|infections))", re.I),  # death toll reaches 535, death toll now 11
    re.compile(r"(?<![\w.,-])" + _N + r"\s+(?!(?:more|new|additional|further|other)\b)(?:[A-Za-z]+\s){0,2}?deaths?\b", re.I),    # 83 deaths, 1 death
]


NATIONAL_RX = re.compile(r"\bU\.?S\.?\b|\bnation(?:al|wide)\b|\bcountry\b", re.I)


def death_count(title: str) -> tuple[int, bool]:
    """The cumulative death count a headline reports (0 if none), and whether it's a national total
    ("CDC tallies 12 US deaths" is about the US, not the state the headline starts with).
    "2 more deaths" (or new, additional, further) is an increment, so it's skipped."""
    best, national = 0, False
    for rx in DEATH_RX:
        for m in rx.finditer(title):
            g = m.group(1).lower()
            n = ORDINAL_WORDS.get(g) or int(g.replace(",", ""))
            if (1900 <= n <= 2100 and "," not in g) or n <= best:
                continue
            # "Texas: CDC says US measles deaths reach 3": the US can come just before the count's own words
            best, national = n, bool(NATIONAL_RX.search(title[max(0, m.start() - 25):m.end()]))
    return best, national


def headline_number(title: str) -> int:
    best = 0
    for m in NUMBER.finditer(title):
        n = int(m.group(1).replace(",", ""))
        if 1900 <= n <= 2100 and "," not in m.group(1):  # a year, not a count
            continue
        best = max(best, n)
    return best


# --- fetching -------------------------------------------------------------------------

def google_news_items(data: bytes) -> list[dict]:
    """Google News RSS: the real outlet is in <source url=...>; the title ends with ' - Outlet'."""
    try:
        from defusedxml import ElementTree as ET  # type: ignore
    except ImportError:  # pragma: no cover
        import xml.etree.ElementTree as ET  # noqa: S405
    root = ET.fromstring(data)
    out = []
    for it in root.iter("item"):
        src = it.find("source")
        outlet = (src.text or "").strip() if src is not None else ""
        src_url = src.get("url", "") if src is not None else ""
        title = strip_html(it.findtext("title", ""))
        if outlet and title.endswith(" - " + outlet):
            title = title[: -len(outlet) - 3]
        out.append({"title": title, "link": (it.findtext("link", "") or "").strip(), "outlet": outlet,
                    "domain": registered_domain(src_url) if src_url else "",
                    "published": parse_date(it.findtext("pubDate")), "text": strip_html(it.findtext("description", ""))})
    return out


def gdelt_items(data: bytes) -> list[dict]:
    obj = json.loads(data or b"{}")
    out = []
    for a in obj.get("articles", []):
        seen = a.get("seendate", "")
        try:
            published = dt.datetime.strptime(seen, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
        except ValueError:
            published = None
        url = a.get("url", "")
        out.append({"title": strip_html(a.get("title", "")), "link": url, "outlet": a.get("domain", ""),
                    "domain": registered_domain(a.get("domain", "") or url), "published": published, "text": ""})
    return out


def site_query(domains: list[str], terms: str) -> str:
    return "(" + " OR ".join(f"site:{d}" for d in domains) + ") " + terms + " when:7d"


def build_requests(cfg: dict) -> list[dict]:
    reqs = []
    for f in cfg["tier1_direct"]:
        reqs.append({"id": f["id"], "url": f["url"], "kind": f.get("type", "rss"), "tier_hint": 1, "domain": f["domain"],
                     "outlet": f.get("outlet", "")})
    gn = cfg["google_news"]
    for i, group in enumerate(cfg["tier1_site_groups"]):
        q = site_query(group, cfg["tier1_topic_query"])
        reqs.append({"id": f"t1_sites_{i}", "url": gn + urllib.parse.quote(q), "kind": "gnews", "tier_hint": 1})
    for i, group in enumerate(cfg["tier2_site_groups"]):
        for j, chunk in enumerate(cfg["tier3_pathogen_chunks"]):
            q = site_query(group, "(" + " OR ".join(chunk) + ")")
            reqs.append({"id": f"t2_{i}_{j}", "url": gn + urllib.parse.quote(q), "kind": "gnews", "tier_hint": 2})
    for j, chunk in enumerate(cfg["tier3_pathogen_chunks"]):
        q = "(" + " OR ".join(chunk) + ") " + cfg["tier3_triggers"] + " when:2d"
        reqs.append({"id": f"t3_gnews_{j}", "url": gn + urllib.parse.quote(q), "kind": "gnews", "tier_hint": 3})
        if cfg.get("gdelt", {}).get("enabled"):
            gq = "(" + " OR ".join(chunk) + ") sourcelang:english"
            reqs.append({"id": f"t3_gdelt_{j}", "url": cfg["gdelt"]["url"] + urllib.parse.quote(gq), "kind": "gdelt",
                         "tier_hint": 3})
    for k, q in enumerate(cfg.get("policy", {}).get("queries", [])):
        reqs.append({"id": f"t3_policy_{k}", "url": gn + urllib.parse.quote(q + " when:2d"), "kind": "gnews", "tier_hint": 3})
    return reqs


def fetch_all(cfg: dict, fetch=http_get, pause: float = 1.0) -> tuple[list[dict], list[dict]]:
    items, errors = [], []
    for r in build_requests(cfg):
        try:
            data = fetch(r["url"]) if fetch is not http_get else http_get(r["url"], timeout=30, attempts=2)
            if r["kind"] == "gnews":
                got = google_news_items(data)
            elif r["kind"] == "gdelt":
                got = gdelt_items(data)
            elif r["kind"] == "who_don":
                got = [{**x, "outlet": "WHO", "domain": r["domain"]} for x in parse_who_don(data)]
            else:
                got = [{**x, "outlet": r.get("outlet", ""), "domain": r["domain"]} for x in parse_feed(data)]
        except Exception as exc:  # one dead feed never stops the run
            log.warning("feed %s failed: %s", r["id"], str(exc)[:200])
            errors.append({"feed": r["id"], "error": str(exc)[:200]})
            continue
        for g in got:
            g["feed"], g["tier_hint"] = r["id"], r["tier_hint"]
        items.extend(got)
        if pause and r["kind"] in ("gnews", "gdelt"):
            time.sleep(pause * (6 if r["kind"] == "gdelt" else 1))  # GDELT allows one request per 5 seconds
    return items, errors


# --- scoring --------------------------------------------------------------------------

def compile_scoring(cfg: dict) -> dict:
    """boosts and penalties with their patterns compiled; a penalty's optional "unless" pattern exempts a headline."""
    return {k: [{**s, "rx": re.compile(s["pattern"], re.I),
                 "unless_rx": re.compile(s["unless"], re.I) if s.get("unless") else None} for s in cfg[k]]
            for k in ("boosts", "penalties")}


def score_item(item: dict, cfg: dict, compiled: dict) -> tuple[float, list[str]]:
    hay = item["title"] + " " + item.get("text", "")
    score = cfg["tier_weights"][item["tier"]]
    hits = []
    for s in compiled["boosts"]:
        if s["rx"].search(hay):
            score += s["weight"]
            hits.append(s["name"])
    policy = item.get("topic") == "policy"
    if policy and item["tier"] not in ("local", "other"):
        score += cfg.get("policy", {}).get("boost", 0.0)
        hits.append("policy_topic")
    for s in compiled["penalties"]:
        if policy and s["name"] == "research_coverage":   # a study on exemptions or a trial result is the story here
            continue
        if s["rx"].search(item["title"]) and not (s.get("unless_rx") and s["unless_rx"].search(item["title"])):
            score += s["weight"]
            hits.append(s["name"])
    if item["domain"] in cfg["press_wire_domains"] and not re.search(cfg["press_wire_exempt"], hay, re.I):
        score += cfg["press_wire_penalty"]
        hits.append("press_wire")
    if is_aggregator(item["domain"], cfg):
        score += cfg.get("aggregator_penalty", 0.0)
        hits.append("aggregator")
    return score, hits


def is_aggregator(domain: str, cfg: dict) -> bool:
    """Sites that repost or rewrite other outlets' stories (NewsBreak and the like)."""
    agg = {d.lower() for d in cfg.get("aggregator_domains", [])}
    return registered_domain(domain or "").lower() in agg or (domain or "").lower() in agg


def policy_head(title: str) -> str:
    """The part of a headline that says what the story is about. "Leprosy cases surge amid falling vaccination
    rates" is about leprosy cases; the vaccine clause after "amid" is background, not the story."""
    return re.split(r"\samid\s", title, maxsplit=1, flags=re.I)[0]


# --- state ------------------------------------------------------------------------------

def load_state(path: Path = STATE) -> dict:
    if path.exists():
        try:
            st = load_json(path)
            st.setdefault("urls", {}), st.setdefault("pairs", {}), st.setdefault("pathogens", {}), st.setdefault("items", [])
            st.setdefault("rules", "")
            # pathogen sightings were one latest time each; now a list, so a story isn't judged against itself
            st["pathogens"] = {k: ([v] if isinstance(v, str) else v) for k, v in st["pathogens"].items()}
            return st
        except (OSError, ValueError):
            log.warning("state file unreadable; starting fresh")
    return {"urls": {}, "pairs": {}, "pathogens": {}, "items": [], "rules": ""}


def prune_state(st: dict, now: dt.datetime, keep_days: int) -> None:
    cutoff = (now - dt.timedelta(days=keep_days)).isoformat()
    st["urls"] = {k: v for k, v in st["urls"].items() if v >= cutoff}
    st["pairs"] = {k: v for k, v in st["pairs"].items() if v["last_seen"] >= cutoff}
    st["pathogens"] = {k: kept for k, v in st["pathogens"].items() if (kept := sorted(t for t in v if t >= cutoff)[-30:])}


# --- main pipeline -------------------------------------------------------------------------

def same_death_place(pairs: dict, pathogen: str, deaths: int, when: dt.datetime, want_state: bool) -> str:
    """A county headline ("Grant County infant dies, state's 4th death") and a state headline ("Wisconsin's 4th
    measles death") about the same death: find the other place that reported the same count within 3 days."""
    for key, p in pairs.items():
        path, place = key.split("|", 1)
        if path != pathogen or p.get("max_deaths") != deaths or not p.get("deaths_ref"):
            continue
        if (place in STATES) != want_state or (not want_state and not place.endswith(" County")):
            continue
        if abs(dt.datetime.fromisoformat(p["deaths_ref"]["published_at"]) - when) <= dt.timedelta(days=3):
            return place
    return ""


def track_outbreak(pairs: dict, key: str, item: dict, deaths: int, death_update: bool, county: str = "") -> None:
    """Running record of one (pathogen, place): when it was last reported, the counties its stories named and
    when, and its highest death count so far."""
    p = pairs.setdefault(key, {"item_id": item["id"], "tier": item["tier"], "max_number": 0})
    if item["published_at"] >= p.get("last_seen", ""):
        p["last_seen"] = item["published_at"]
    if county and item["published_at"] >= p.setdefault("counties", {}).get(county, ""):
        p["counties"][county] = item["published_at"]
    if death_update:
        p["max_deaths"] = deaths
        p["deaths_ref"] = {k: item[k] for k in ("title", "url", "outlet", "published_at")}


URL_IN_TITLE = re.compile(r"\s*(?:(?:full story|read more|more|link|details|via)\s*:?\s*)?(?:https?://|www\.)\S+", re.I)


def clean_title(title: str) -> str:
    """Drop links pasted into a headline (and a 'Full story:' lead-in), which also widen the page on phones."""
    out = URL_IN_TITLE.sub("", title or "").strip()
    return re.sub(r"\s*[:\-–—|]+$", "", out).strip()


def blocked_source(domain: str, outlet: str, blocked: set[str], names: set[str] = frozenset()) -> bool:
    """Social media posts: by domain, or by outlet name (Google News gives 'Instagram', not the domain)."""
    if registered_domain(domain or "") in blocked or (domain or "").lower() in blocked:
        return True
    return (outlet or "").strip().lower() in names


def video_clip(title: str, cfg: dict | None) -> bool:
    """A video listed as a story ('Watch Dr. Siegel warns...', '... | Vantage'): nothing to read or check."""
    pattern = (cfg or {}).get("video_clip")
    return bool(pattern and re.search(pattern, title or "", re.I))


def title_key_of(title: str) -> str:
    return re.sub(r"\W+", " ", title.lower()).strip()


def freshness(item: dict, now: dt.datetime, half_life_h: float) -> float:
    """1 for a story published now, 0.5 after one half-life, 0.25 after two."""
    if not half_life_h:
        return 1.0
    age_h = max(0.0, (now - dt.datetime.fromisoformat(item["published_at"])).total_seconds() / 3600)
    return 0.5 ** (age_h / half_life_h)


def rank(items: list[dict], repeat_penalty: float, now: dt.datetime | None = None, half_life_h: float = 0.0,
         disease_penalty: float = 0.0) -> list[dict]:
    """Highest score first, discounted by age. Each further item from an outlet already listed counts
    repeat_penalty less, and each further item about a disease already listed counts disease_penalty less,
    so one busy outbreak can't fill the list and push out smaller stories."""
    now = now or dt.datetime.now(dt.timezone.utc)
    eff = {id(i): i["score"] * freshness(i, now, half_life_h) for i in items}
    order = sorted(items, key=lambda i: (eff[id(i)], i["published_at"]), reverse=True)
    lead = lambda i: (i.get("pathogens") or [None])[0] or ("", id(i))   # no pathogen: never a repeat
    out, used, seen = [], {}, {}
    while order:
        best = max(order, key=lambda i: (eff[id(i)] - repeat_penalty * used.get(i["domain"], 0)
                                         - disease_penalty * seen.get(lead(i), 0), i["published_at"]))
        order.remove(best)
        out.append(best)
        used[best["domain"]] = used.get(best["domain"], 0) + 1
        seen[lead(best)] = seen.get(lead(best), 0) + 1
    return out


STOP = {"the", "a", "an", "of", "to", "for", "in", "on", "and", "as", "with", "over", "at", "by", "from", "is", "after",
        "it", "its", "says", "said", "say", "new", "be", "are", "was", "were", "will", "has", "have", "that", "this", "s"}


def same_story(a: str, b: str) -> bool:
    """Two headlines tell the same story: half their content words in common, or the shorter one
    (five words or more) mostly contained in the longer, as when one outlet adds a quote to the headline."""
    stem = lambda w: w[:-1][:5] if w.endswith("s") and len(w) > 3 else w[:5]   # vaccine/vaccination, case/cases
    wa, wb = ({stem(w) for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP} for s in (a, b))
    if not (wa and wb):
        return False
    shared = len(wa & wb)
    return shared / len(wa | wb) >= 0.5 or (min(len(wa), len(wb)) >= 5 and shared / min(len(wa), len(wb)) >= 0.7)


# words outlets swap when rewriting the same headline ("death toll" / "death tally", "raises" / "revises")
SYN = {"toll": "count", "tally": "count", "total": "count", "totals": "count", "number": "count",
       "raises": "update", "revises": "update", "changes": "update", "updates": "update", "updated": "update",
       "adjusts": "update", "acknowledges": "update", "recognizes": "update",
       "reports": "report", "reported": "report", "reporting": "report",
       "deaths": "death", "died": "death", "dies": "death", "fatalities": "death", "fatal": "death"}


def story_words(title: str) -> set[str]:
    t = title.lower().replace("c.d.c.", "cdc").replace("u.s.", "us")
    out = set()
    for w in re.findall(r"[a-z0-9]+", t):
        w = SYN.get(w, w)
        if w in STOP or (len(w) < 3 and not w.isdigit()):
            continue
        out.add(SYN.get(w, w[:-1][:6] if w.endswith("s") and len(w) > 3 else w[:6]))
    return out


def story_twin(a: dict, b: dict) -> bool:
    """Same news event under different headlines (twenty outlets on one CDC update): same lead pathogen,
    no conflicting place, and at least half of the shorter headline's other content words in common
    (3 words, or 4 when a local report meets a national one). Pathogen and place words don't count."""
    pa, pb = (a.get("pathogens") or [""])[0], (b.get("pathogens") or [""])[0]
    la, lb = a.get("location") or "", b.get("location") or ""
    if pa != pb or (la and lb and la != lb):
        return False
    given = story_words(f"{pa} {la} {lb}")      # already matched above; don't count them again
    wa, wb = story_words(a["title"]) - given, story_words(b["title"]) - given
    shared = len(wa & wb)
    return shared >= (3 if la == lb else 4) and shared / max(1, min(len(wa), len(wb))) >= 0.5


CC_OK = {"us", "tv", "fm", "io"}   # two-letter endings US outlets use
CC_COUNTRY = {
    "my": "Malaysia", "ng": "Nigeria", "in": "India", "uk": "United Kingdom", "au": "Australia", "ph": "Philippines",
    "pk": "Pakistan", "bd": "Bangladesh", "ke": "Kenya", "za": "South Africa", "sg": "Singapore", "ca": "Canada",
    "nz": "New Zealand", "ie": "Ireland", "gh": "Ghana", "ug": "Uganda", "tz": "Tanzania", "zm": "Zambia",
    "zw": "Zimbabwe", "lk": "Sri Lanka", "np": "Nepal", "vn": "Vietnam", "th": "Thailand", "id": "Indonesia",
    "cn": "China", "hk": "Hong Kong", "tw": "Taiwan", "jp": "Japan", "kr": "South Korea", "br": "Brazil",
    "mx": "Mexico", "ar": "Argentina", "co": "Colombia", "pe": "Peru", "cl": "Chile", "de": "Germany",
    "fr": "France", "es": "Spain", "it": "Italy", "nl": "Netherlands", "gr": "Greece", "pl": "Poland",
    "ru": "Russia", "ua": "Ukraine", "tr": "Turkey", "il": "Israel", "eg": "Egypt", "sa": "Saudi Arabia",
    "ae": "United Arab Emirates", "jm": "Jamaica", "et": "Ethiopia", "rw": "Rwanda", "mw": "Malawi",
}


_US_COUNTIES: set[str] | None = None


def unplaceable_county(location: str, domain: str, outlet: str) -> bool:
    """A headline that names only a county ("Mayom County records 100 cholera cases"): keep it as US news only
    when the county exists in the US and the outlet isn't foreign. Otherwise we can't place it on a map."""
    global _US_COUNTIES
    if not location.endswith(" County"):
        return False
    if _US_COUNTIES is None:
        path = CONFIG / "us_counties.json"
        _US_COUNTIES = set(load_json(path)["counties"]) if path.exists() else set()
    return foreign_outlet(domain, outlet) or (bool(_US_COUNTIES) and location not in _US_COUNTIES)


def outlet_country(domain: str, outlet: str, cfg: dict, countries) -> str:
    """Where a foreign outlet is based, for a headline that names no place ("Dengue cases surge 80%" from
    The Malaysian Reserve). Empty for US outlets and anything we can't tell."""
    domain = (domain or "").lower()
    for d, country in cfg.get("outlet_countries", {}).items():
        if domain == d or domain.endswith("." + d):
            return country
    parts = domain.rsplit(".", 2)
    for tld in (parts[-1], ".".join(parts[-2:])):   # thestar.com.my, abc.net.au
        if tld in CC_COUNTRY:
            return CC_COUNTRY[tld]
    for word, country in cfg.get("outlet_demonyms", {}).items():
        if re.search(rf"(?<![\w]){re.escape(word)}(?![\w])", outlet or ""):
            return country
    for rx, name in countries:
        if name not in CONTINENTS and name not in ("New York City", "NYC") and rx.search(outlet or ""):
            return {"DRC": "Congo", "UK": "United Kingdom"}.get(name, name)
    return ""


CONTINENTS = {"Africa", "Asia", "Europe", "Latin America"}


def place(title: str, domain: str, outlet: str, tier: str, cfg: dict, countries) -> str:
    """The headline's place; failing that, a foreign outlet's country. Agencies (WHO, PAHO) stay unplaced."""
    loc = find_location(title, countries)
    if loc or tier == "agency" or WORLD_BODY.search(title) or US_RX.search(NAMED_FOR_PLACE.sub(" ", title.replace("US$", " "))):   # "US cuts to HIV funds": not the outlet's country
        return loc
    return outlet_country(domain, outlet, cfg, countries)


def us_story(location: str, title: str, tier: str, domain: str, outlet: str) -> bool:
    """US news: a US place or US words in the headline, or a local US outlet's story that names no place it can
    be pinned to ("Tuberculosis cases confirmed at Appleton immigration prison", MPR)."""
    return is_us(location, title) or (tier == "local" and not location and not foreign_outlet(domain, outlet))


def foreign_outlet(domain: str, outlet: str) -> bool:
    """A country-code domain (asiae.co.kr) or a non-Latin outlet name."""
    tld = domain.rsplit(".", 1)[-1].lower()
    return (len(tld) == 2 and tld not in CC_OK) or bool(re.search(r"[^\x00-\u024f]", outlet or ""))


def reserve(ranked: list[dict], n: int, slots: int) -> list[dict]:
    """The top n, with up to `slots` policy stories kept even if outbreak news would crowd them out."""
    top = ranked[:n]
    have = sum(1 for i in top if i.get("topic") == "policy")
    extra = [i for i in ranked[n:] if i.get("topic") == "policy"][: max(0, slots - have)]
    if not extra:
        return top
    drop = set()
    for i in reversed(top):
        if len(drop) == len(extra):
            break
        if i.get("topic") != "policy":
            drop.add(i["id"])
    return [i for i in top if i["id"] not in drop] + extra[: len(drop)]


def rules_version(cfg: dict) -> str:
    """Changes whenever the news config or this file changes."""
    h = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode())
    h.update(Path(__file__).read_bytes())
    return h.hexdigest()[:12]


def below_min(i: dict, cfg: dict) -> bool:
    """Too weak to list. Local outlets' extra tier weight (local_favor) ranks them above other coverage of the same
    news; it doesn't lower the bar a story must clear to be listed at all."""
    favor = cfg.get("local_favor", 0.0) if i.get("tier") == "local" else 0.0
    return i["score"] - favor < cfg["min_score"]


_AGENCY = r"(?:u\.?s\.? )?(?:cdc|fda|acip|hhs|nih)"
AGENCY_ACTION = re.compile(
    rf"^(?:the )?{_AGENCY}(?:(?:, | and |, and | & |/){_AGENCY})*(?:'s)?(?: (?:vaccine )?(?:advis(?:ers|ors|ory \w+)|panel|committee|officials))? "
    r"(?:recommend|paus|approv|authori[sz]|recall|warn|revok|withdr[ae]w|end|drop|chang|updat|vot|urg|advis|call|halt|suspend|"
    r"limit|restrict|lift|add|remov|issu|announc|clear|grant|reject|den(?:y|ies)|back|endors|delay|shorten|expand|say|to )", re.I)


def lone_agency_story(i: dict) -> bool:
    """A national CDC or FDA action that only one local outlet has. Real ones are everywhere within hours; a lone one is
    usually an old article Google News gave today's date (a 2021 Johnson & Johnson vaccine pause, listed in Dec 2026).
    A headline that names a place is that outlet's own local story."""
    return (i.get("topic") == "policy" and i.get("tier") == "local" and not i.get("related") and not i.get("location")
            and bool(AGENCY_ACTION.search(i["title"])))


def vaccine_misinformation(title: str, cfg: dict | None) -> bool:
    """An anti-vaccine claim presented as news ("Dr McCullough, Johnson expose COVID vaccine 'lies'")."""
    m = (cfg or {}).get("vaccine_misinformation")
    return bool(m and re.search(m["pattern"], title, re.I) and not re.search(m["unless"], title, re.I))


def old_death_report(i: dict, pairs: dict, cfg: dict) -> str:
    """For a stored story: the death count its headline gives (exactly; a smaller count from another province isn't
    a repeat) was first reported by another story at least repeat_hours earlier. "First death" stories aren't
    checked: those are usually about what came after it. Returns a note saying when, or "" when the story is news (or is that first report)."""
    deaths, national = death_count(i["title"])
    if not deaths or national or not i.get("pathogens") or not i.get("location"):
        return ""
    p = pairs.get(f"{i['pathogens'][0]}|{i['location']}") or {}
    ref = p.get("deaths_ref") or {}
    if deaths < 2 or p.get("max_deaths", 0) != deaths or not ref.get("url") or ref["url"] == i.get("url"):
        return ""
    cut = (dt.datetime.fromisoformat(i["published_at"]) - dt.timedelta(hours=cfg.get("repeat_hours", 24))).isoformat()
    if ref.get("published_at", i["published_at"]) > cut:
        return ""
    return f"{deaths} deaths first reported {ref['published_at'][:10]} ({ref.get('outlet', '')})"


LEGACY_WEIGHTS = {"local": 1.0}   # tier weights stories were scored with before an item recorded its own


def retier(i: dict, cfg: dict) -> None:
    """Re-class a stored story's outlet under the current rules and move its score by the change in tier weight."""
    tier = tier_of(i["domain"], cfg, i.get("outlet", ""))
    weights = cfg["tier_weights"]
    old = i.get("tier_w", LEGACY_WEIGHTS.get(i.get("tier"), weights.get(i.get("tier"), 1.0)))
    delta = weights[tier] - old
    i["tier"], i["tier_w"] = tier, weights[tier]
    if delta:
        i["score"] = round(i["score"] + delta, 3)
        if "base_score" in i:
            i["base_score"] = round(i["base_score"] + delta, 3)


def rescore_headline(i: dict, cfg: dict, compiled: dict, st: dict, listed: dict | None = None) -> None:
    """Apply headline rules a stored story wasn't scored with (only its headline is kept): penalties added
    since, and novelty it was denied when an earlier run found its own listing as the pathogen's last news."""
    policy = i.get("topic") == "policy"
    reasons = i.setdefault("score_reasons", [])
    delta = 0.0
    for pen in compiled["penalties"]:
        if pen["name"] in reasons or (policy and pen["name"] == "research_coverage"):
            continue
        if pen["rx"].search(i["title"]) and not (pen.get("unless_rx") and pen["unless_rx"].search(i["title"])):
            delta += pen["weight"]
            reasons.append(pen["name"])
    if "aggregator" not in reasons and is_aggregator(i.get("domain", ""), cfg):
        delta += cfg.get("aggregator_penalty", 0.0)
        reasons.append("aggregator")
    primary = (i.get("pathogens") or [""])[0]
    if primary and "novel" not in reasons:
        own = i["published_at"]
        cut = (dt.datetime.fromisoformat(own) - dt.timedelta(days=cfg["novelty_days"])).isoformat()
        # Stored stories have lost the record of what came before them, so be strict: novel only if no
        # other story about this pathogen, earlier or later, is in the window (its own sighting doesn't count)
        seen = st["pathogens"].get(primary, []) + (listed or {}).get(primary, [])
        if not any(t >= cut and t != own for t in seen):
            delta += 3.0
            reasons.append("novel")
            i["is_novel"] = True
    if delta:
        i["score"] = round(i["score"] + delta, 2)
        if "base_score" in i:
            i["base_score"] = round(i["base_score"] + delta, 2)


def process(raw: list[dict], cfg: dict, st: dict, now: dt.datetime, overrides: dict | None = None,
            drops: list | None = None) -> list[dict]:
    """drops, if given, collects every story turned away this run, with the rule that turned it away."""
    overrides = overrides or {}
    drops = [] if drops is None else drops

    def drop(r: dict, reason: str, detail: str = "", **extra) -> None:
        when = r.get("published") or r.get("published_at") or ""
        drops.append({"title": r.get("title", ""), "url": r.get("link") or r.get("url", ""),
                      "domain": r.get("domain", ""), "outlet": r.get("outlet", ""),
                      "published_at": when.isoformat() if hasattr(when, "isoformat") else when,
                      "feed": r.get("feed", ""), "reason": reason, "detail": detail, **extra})
    # new rules: forget stories dropped within the window, so this run scores them again
    version = rules_version(cfg)
    if st.get("rules") != version:
        listed = {canonical_url(i["url"]) for i in st.get("items", []) if i.get("url")}
        start = (now - dt.timedelta(days=cfg["window_days"])).isoformat()
        st["urls"] = {u: t for u, t in st["urls"].items() if t < start or u in listed}
        st["rules"] = version
    pats = compile_terms(cfg["pathogens"])
    epi = compile_terms(cfg["epi_terms"])
    countries = compile_terms(location_terms(cfg))
    paper_domains = {registered_domain(d) for d in cfg.get("paper_domains", [])}
    feed_only = {registered_domain(d) for d in cfg.get("feed_only_domains", [])}
    direct_ids = {f["id"] for f in cfg["tier1_direct"]}
    direct_names = {f["domain"]: f["outlet"] for f in cfg["tier1_direct"] if f.get("outlet")}
    compiled = compile_scoring(cfg)
    pol = cfg.get("policy", {})
    policy_rx = re.compile(pol["pattern"], re.I) if pol.get("pattern") else None
    anchor_rx = re.compile(pol["anchors"], re.I) if pol.get("anchors") else None
    outlet_rx = re.compile(pol["outlet_anchors"], re.I) if pol.get("outlet_anchors") else None
    non_id_rx = re.compile(cfg["non_infectious"], re.I) if cfg.get("non_infectious") else None
    # a cancer or Alzheimer's vaccine trial isn't infectious disease news; one naming a pathogen (HPV) is
    non_id = lambda text, pathogens: bool(non_id_rx and not pathogens and non_id_rx.search(text))

    def policy_topic(title: str, hay: str, pathogens: list, tier: str) -> bool:
        if not (policy_rx and policy_rx.search(policy_head(title))):
            return False
        if pathogens or (anchor_rx and anchor_rx.search(hay)):
            return True
        # agency names and USAID on their own pull in politics; trust them only from established outlets
        return tier not in ("local", "other") and bool(outlet_rx and outlet_rx.search(hay))
    window = now - dt.timedelta(days=cfg["window_days"])
    kept = {i["id"]: i for i in st["items"]
            if i["published_at"] >= window.isoformat() and registered_domain(i["domain"]) not in paper_domains}
    blocked = {d.lower() for d in cfg.get("blocked_sources", [])}
    blocked_names = {n.lower() for n in cfg.get("blocked_outlet_names", [])}
    ai_rx = re.compile(cfg["ai_generated"], re.I) if cfg.get("ai_generated") else None   # "Powered by GeneOnline AI"
    listed: dict[str, list[str]] = {}
    for i in kept.values():
        if i.get("pathogens"):
            listed.setdefault(i["pathogens"][0], []).append(i["published_at"])
    for k in list(kept):   # re-check carried-over items against the current rules
        i = kept[k]
        ov = overrides.get(i.get("url", "")) or overrides.get(canonical_url(i.get("url", ""))) or {}
        if ov.get("hide") or blocked_source(i["domain"], i["outlet"], blocked, blocked_names):
            drop(i, "hidden" if ov.get("hide") else "blocked_source", "removed from the list")
            del kept[k]
            continue
        if video_clip(i["title"], cfg):
            drop(i, "video_clip", "removed from the list")
            del kept[k]
            continue
        if vaccine_misinformation(i["title"], cfg):
            drop(i, "vaccine_misinformation", "removed from the list")
            del kept[k]
            continue
        if ai_rx and ai_rx.search(i["title"]):
            drop(i, "ai_generated", "removed from the list")
            del kept[k]
            continue
        i["title"] = clean_title(i["title"])
        if non_id(i["title"], i["pathogens"]):
            drop(i, "non_infectious", "removed from the list")
            del kept[k]
            continue
        if i["outlet"] == i["domain"]:   # stored before the direct feeds had outlet names
            i["outlet"] = direct_names.get(i["domain"], i["outlet"])
        retier(i, cfg)
        if i["tier"] == "other" and ("novel" not in i.get("score_reasons", []) or i.get("topic") == "policy"):
            drop(i, "unknown_source", "not the first report; removed from the list")
            del kept[k]
            continue
        loc = place(i["title"], i["domain"], i["outlet"], i["tier"], cfg, countries)   # place rules may have changed since it was stored
        if loc != i["location"]:
            i["location"] = loc
            if "us" in i.get("score_reasons", []) and not us_story(loc, i["title"], i["tier"], i["domain"], i["outlet"]):
                boost = cfg.get("us_boost", 0.0)
                i["score_reasons"] = [x for x in i["score_reasons"] if x != "us"]
                i["score"] = round(i["score"] - boost, 3)
                if "base_score" in i:
                    i["base_score"] = round(i["base_score"] - boost, 3)
        if unplaceable_county(i["location"], i["domain"], i["outlet"]):
            drop(i, "unplaceable_county", f"{i['location']}; removed from the list")
            del kept[k]
            continue
        stale = old_death_report(i, st["pairs"], cfg)
        if stale and not ov.get("pin"):
            drop(i, "old_news", stale + "; removed from the list")
            del kept[k]
            continue
        was = i.get("topic") == "policy"
        now_policy = policy_topic(i["title"], i["title"], i["pathogens"], i["tier"])
        if was and policy_rx and policy_rx.search(i["title"]) and not policy_rx.search(policy_head(i["title"])):
            was = False   # tagged by a background clause ("... amid falling vaccination rates")
        # only the headline is stored, so a story tagged policy from its summary keeps the tag
        i["topic"] = "policy" if (was or now_policy) else ""
        if was and not now_policy and not i["pathogens"]:   # only got in as policy
            drop(i, "no_pathogen", "no longer a policy story; removed from the list")
            del kept[k]
        elif i["topic"] and i["tier"] in ("local", "other") and any(   # weak local policy stories from before these penalties
                s["name"] in ("question_headline", "political_claim") and s["rx"].search(i["title"])
                for s in compiled["penalties"]):
            drop(i, "local_policy_take", "removed from the list")
            del kept[k]
        else:
            rescore_headline(i, cfg, compiled, st, listed)
            if below_min(i, cfg):   # pinned stories carry +100
                drop(i, "below_min_score", f"score {i['score']} after a rule change; removed from the list",
                     score=i["score"], score_reasons=i.get("score_reasons", []))
                del kept[k]
    # stored policy stories from earlier runs may repeat each other; keep the best source of each
    best = []
    for i in sorted((i for i in kept.values() if i["topic"] == "policy"),
                    key=lambda i: (-cfg["tier_rank"].get(i["tier"], 1), -i.get("base_score", i["score"]))):
        twin = next((b for b in best if same_story(b["title"], i["title"])), None)
        if twin:
            twin["related"] += i["related"] + 1
            del kept[i["id"]]
        else:
            best.append(i)
    # carried-over stories that are the same event: keep the best source, count the rest as coverage
    order = sorted(kept.values(), key=lambda i: (-cfg["tier_rank"].get(i["tier"], 1), -i.get("base_score", i["score"])))
    members: dict[str, list[dict]] = {}   # every headline folded into each kept story this run
    span = dt.timedelta(hours=cfg["cluster_hours"])
    for i in order:
        when = dt.datetime.fromisoformat(i["published_at"])
        twins = [k for k in members if abs(dt.datetime.fromisoformat(kept[k]["published_at"]) - when) <= span
                 and any(story_twin(x, i) for x in members[k])]
        if not twins:
            members[i["id"]] = [dict(i)]
            continue
        head, rest = twins[0], twins[1:]       # the first group holds the best source (sorted above)
        for k in rest:                          # this headline links two groups: they were one story
            kept[head]["related"] += kept.pop(k)["related"] + 1
            members[head] += members.pop(k)
        kept[head]["related"] += i["related"] + 1
        members[head].append(dict(i))
        del kept[i["id"]]
    seen_titles = {title_key_of(i["title"]): i["id"] for i in kept.values()}   # headline -> the story listed under it

    # oldest first, so the first report of a story claims it; a bigger number or a more authoritative source can replace it
    raw = sorted((r for r in raw if r.get("published")), key=lambda r: r["published"])
    for r in raw:
        r = {**r, "title": clean_title(r.get("title", ""))}
        if r["published"] < window or not r["title"] or not is_safe_url(r.get("link", "")):
            continue
        if r["published"] > now + dt.timedelta(hours=6):
            r["published"] = now
        canon = canonical_url(r["link"])
        ov = overrides.get(r["link"]) or overrides.get(canon) or {}
        if canon in st["urls"]:
            continue
        if ov.get("hide"):
            drop(r, "hidden")
            continue
        domain = r.get("domain") or registered_domain(canon)
        r = {**r, "domain": domain}
        if blocked_source(domain, r.get("outlet", ""), blocked, blocked_names):   # social media posts aren't news sources
            drop(r, "blocked_source")
            continue
        if video_clip(r["title"], cfg):
            drop(r, "video_clip")
            continue
        if vaccine_misinformation(r["title"], cfg):
            drop(r, "vaccine_misinformation")
            continue
        if ai_rx and ai_rx.search(r["title"] + " " + (r.get("text") or "")):   # AI-written rewrites aren't reporting
            drop(r, "ai_generated")
            continue
        if registered_domain(domain) in paper_domains:   # journal articles and preprints aren't news
            drop(r, "journal_article")
            continue
        if registered_domain(domain) in feed_only and r["feed"] not in direct_ids:   # topic pages found by search
            drop(r, "topic_page")
            continue
        title_key = title_key_of(r["title"])   # same headline from bbc.com and bbc.co.uk, or a syndicated wire story
        same = kept.get(seen_titles.get(title_key, ""))
        if title_key in seen_titles and not (
                same and cfg["tier_rank"].get(tier_of(domain, cfg, r.get("outlet", "")), 1) > cfg["tier_rank"].get(same["tier"], 1)):
            st["urls"][canon] = now.isoformat()   # a copy from a better source (AP's own site) goes on to replace it
            if same and domain != same["domain"] and lone_agency_story(same):
                same["related"] += 1   # a second outlet has it, so it isn't held back below
            drop(r, "duplicate_headline", (same or {}).get("outlet", ""))
            continue
        hay = r["title"] + " " + r.get("text", "")
        pathogens = find_pathogens(hay, pats)
        tier = tier_of(domain, cfg, r.get("outlet", ""))
        epi_hit = bool(find_pathogens(hay, epi))
        if non_id(hay, pathogens):
            drop(r, "non_infectious")
            continue
        # vaccines, policy and clinical: their own section, so they skip the outbreak filters below
        is_policy = policy_topic(r["title"], hay, pathogens, tier)
        needs_pathogen = tier in ("wire", "national", "local", "other") or domain in cfg["require_match_domains"]
        if needs_pathogen and not pathogens and not is_policy:
            drop(r, "no_pathogen", tier)
            continue
        if not pathogens and not epi_hit and not is_policy:   # even agency feeds carry non-ID news
            drop(r, "no_pathogen_or_outbreak_word", tier)
            continue
        # search results (not an outlet's own feed) also surface evergreen pages, trainings and travel
        # pages from agency sites, so those need both a pathogen and an epi term
        if r["tier_hint"] == 1 and r["feed"].startswith("t1_sites") and not (pathogens and epi_hit) and not is_policy:
            drop(r, "agency_page", ", ".join(pathogens))
            continue
        if tier in ("local", "other") and not epi_hit and not is_policy:
            drop(r, "local_no_outbreak_word", ", ".join(pathogens))
            continue
        location = place(r["title"], domain, r.get("outlet", ""), tier, cfg, countries)
        # a county with no state or country named: it has to be a real US county from a US outlet
        if unplaceable_county(location, domain, r.get("outlet", "")):
            drop(r, "unplaceable_county", location)
            continue
        # remembered from here on: a story the filters above turned away is looked at again next run,
        # so a rule change (a new term, a new search) can still pick it up
        st["urls"][canon] = now.isoformat()
        number = headline_number(r["title"])
        deaths, national = death_count(r["title"])
        if is_policy:   # a policy story never counts as an outbreak's death update
            deaths, national = 0, False
        if location.endswith(" County") and deaths and pathogens and not national:
            location = same_death_place(st["pairs"], pathogens[0], deaths, r["published"], True) or location
        item = {"id": hashlib.sha1(canon.encode()).hexdigest()[:12], "title": r["title"], "url": r["link"],
                "domain": domain, "outlet": r.get("outlet") or domain, "tier": tier, "tier_w": cfg["tier_weights"][tier],
                "published_at": r["published"].astimezone(dt.timezone.utc).replace(microsecond=0).isoformat(),
                "pathogens": pathogens, "location": location, "score": 0.0, "is_novel": False,
                "related": 0, "score_reasons": [], "ref": ov.get("ref", ""),
                "topic": "policy" if is_policy else ""}
        score, hits = score_item({**item, "text": r.get("text", "")}, cfg, compiled)
        if is_policy and tier in ("local", "other") and {"question_headline", "political_claim"} & set(hits):
            drop(r, "local_policy_take", ", ".join(hits))
            continue   # small outlets' takes on policy fights: leave those out
        if us_story(location, r["title"], tier, domain, r.get("outlet", "")):   # the site is about the US: a lift
            score += cfg.get("us_boost", 0.0)
            hits.append("us")

        # novelty and the 48-hour (pathogen, location) clustering, both measured back from this item's own time
        cluster_cut = (r["published"] - dt.timedelta(hours=cfg["cluster_hours"])).isoformat()
        novelty_cut = (r["published"] - dt.timedelta(days=cfg["novelty_days"])).isoformat()
        primary = pathogens[0] if pathogens else ""
        pair_key = f"{primary}|{location}" if primary and location else ""
        if is_policy:   # policy stories never join an outbreak's thread; they group by headline overlap instead
            pair_key = ""
        # novel: no other story about this pathogen in the novelty window before this one. Only earlier
        # sightings count: a story rescored after a rule change must not find its own earlier listing.
        own = r["published"].isoformat()
        novel = bool(primary) and not any(novelty_cut <= t < own for t in st["pathogens"].get(primary, []))
        prev = st["pairs"].get(pair_key) if pair_key else None
        prior_pair = prev if prev and prev.get("item_id") != item["id"] else None
        if pair_key and (not prior_pair or prior_pair["last_seen"] < novelty_cut):
            novel = True
        # a county the outbreak's earlier stories didn't name: measles reaching King County is news even while
        # Washington's measles is already a running story
        m_county = COUNTY.search(r["title"])
        county = m_county.group(0) if m_county else ""
        if (pair_key and prior_pair and county and not is_policy
                and prior_pair.get("counties", {}).get(county, "") < novelty_cut):
            novel = True
        if tier == "other" and (is_policy or not novel):
            # a site not known as a news outlet is kept only when it has outbreak news no one else had yet; its
            # takes on a running story (another "US measles cases reach 9,210") or a policy fight are rewrites
            drop(r, "unknown_source", "policy take" if is_policy else "not the first report")
            st["urls"].pop(canon, None)   # looked at again next run, in case the site is added to a list
            continue
        if novel:
            score += 3.0
            hits.append("novel")
        if prev and number > prev.get("max_number", 0) and prev.get("max_number", 0) > 0:
            score += 1.5
            hits.append("milestone")
        # a higher death count is the update that matters most for an ongoing outbreak
        if location in STATES and deaths and primary and not national:
            county = same_death_place(st["pairs"], primary, deaths, r["published"], False)
            if county:     # the county report came first: fold it into this state's record
                cp = st["pairs"].pop(f"{primary}|{county}")
                old = kept.pop(cp.get("item_id"), None)
                if old:
                    item["related"] += old["related"] + 1
        if national and primary:     # a US total: credit it to the US, not to the state in the headline
            us_key = f"{primary}|United States"
            if deaths > st["pairs"].get(us_key, {}).get("max_deaths", 0):
                track_outbreak(st["pairs"], us_key, item, deaths, True)
                score += cfg.get("death_update_boost", 0.0)
                hits.append("death_update")
            deaths = 0
        death_update = bool(pair_key) and deaths > (prev.get("max_deaths", 0) if prev else 0)
        if death_update:
            score += cfg.get("death_update_boost", 0.0)
            hits.append("death_update")
        # the same death count an earlier report already gave, days later: old news under a new headline (a
        # station posting Wednesday's "death toll now 11" on Sunday), unless it's the same story rescored
        ref = (prev or {}).get("deaths_ref") or {}
        if (pair_key and deaths >= 2 and deaths == (prev or {}).get("max_deaths") and not ov.get("pin")
                and ref.get("url") not in (None, r["link"])
                and ref.get("published_at", own) <= (r["published"] - dt.timedelta(hours=cfg.get("repeat_hours", 24))).isoformat()):
            drop(r, "old_news", f"{deaths} deaths first reported {ref['published_at'][:10]} ({ref.get('outlet', '')})",
                 score=round(score, 2), score_reasons=hits)
            continue
        if ov.get("pin"):
            score += 100
        item["score"], item["is_novel"], item["score_reasons"] = round(score, 2), novel, hits
        item["base_score"] = item["score"]
        # a story too weak to list never replaces one that is listed; it only counts as its coverage
        weak = below_min(item, cfg) and not ov.get("pin")

        prev_seen = prev.get("last_seen", "") if prev else ""
        if pair_key:
            track_outbreak(st["pairs"], pair_key, item, deaths, death_update, county)
        # a newer death count also retires the older report of the same outbreak, however old it is
        if prev and prev.get("item_id") in kept and (prev_seen >= cluster_cut or death_update):
            bigger = number > prev.get("max_number", 0) or death_update
            better = cfg["tier_rank"][tier] > cfg["tier_rank"].get(prev.get("tier", "local"), 1)
            if weak or not (bigger or better):
                kept[prev["item_id"]]["related"] += 1
                drop(r, "coverage_of", kept[prev["item_id"]]["title"], score=item["score"], score_reasons=hits)
                continue
            replaced = kept.pop(prev["item_id"])
            item["related"] = replaced["related"] + 1
            if replaced["is_novel"] and not item["is_novel"]:   # the story is still new; it just has a better source now
                item["is_novel"] = True
                item["score"] = round(item["score"] + 3.0, 2)
                item["base_score"] = item["score"]
                item["score_reasons"].append("novel")
        if is_policy:
            twin = next((k for k in kept.values() if k.get("topic") == "policy"   # policy stories echo for days
                         and same_story(k["title"], item["title"])), None)
            if twin:
                if weak or cfg["tier_rank"][tier] <= cfg["tier_rank"].get(twin["tier"], 1):
                    twin["related"] += 1
                    drop(r, "coverage_of", twin["title"], score=item["score"], score_reasons=hits)
                    continue
                kept.pop(twin["id"])
                item["related"] = twin["related"] + 1
        # the same event under a different headline, within the cluster window: keep the better source
        twins = [k for k, v in kept.items() if v["published_at"] >= cluster_cut
                 and any(story_twin(x, item) for x in members.get(k, [v]))]
        twin_id = None
        if twins:   # several groups matched: they are one story, under the best of their sources
            twins.sort(key=lambda k: -cfg["tier_rank"].get(kept[k]["tier"], 1))
            twin_id = twins[0]
            for k in twins[1:]:
                kept[twin_id]["related"] += kept.pop(k)["related"] + 1
                members.setdefault(twin_id, [kept[twin_id]]).extend(members.pop(k, []))
        if twin_id:
            twin = kept[twin_id]
            if weak or cfg["tier_rank"][tier] <= cfg["tier_rank"].get(twin["tier"], 1):
                twin["related"] += 1
                members.setdefault(twin_id, [twin]).append(dict(item))
                drop(r, "coverage_of", twin["title"], score=item["score"], score_reasons=hits)
                continue
            kept.pop(twin_id)
            item["related"] = twin["related"] + 1
            members[item["id"]] = members.pop(twin_id, [twin]) + [dict(item)]
            if twin.get("is_novel") and not item["is_novel"]:
                item["is_novel"] = True
                item["score"] = round(item["score"] + 3.0, 2)
                item["base_score"] = item["score"]
                item["score_reasons"].append("novel")
        if pair_key and not weak:
            st["pairs"][pair_key].update({"item_id": item["id"], "tier": tier,
                                          "max_number": max(number, prev.get("max_number", 0) if prev else 0)})
        if weak:
            drop(r, "below_min_score", f"score {item['score']} under {cfg['min_score']}",
                 score=item["score"], score_reasons=hits)
            st["urls"].pop(canon, None)   # looked at again next run, so a scoring change can still list it
            continue
        if primary:   # only a story that makes the list counts as the pathogen's latest news
            seen = st["pathogens"].setdefault(primary, [])
            if item["published_at"] not in seen:
                seen.append(item["published_at"])
                seen.sort()
        dup = kept.pop(seen_titles.get(title_key, ""), None)   # the earlier copy of this exact headline
        if dup and dup["id"] != item["id"]:
            item["related"] += dup["related"] + 1
        kept[item["id"]] = item
        seen_titles[title_key] = item["id"]

    for k in [k for k, i in kept.items() if lone_agency_story(i)]:
        i = kept[k]
        ov = overrides.get(i["url"]) or overrides.get(canonical_url(i["url"])) or {}
        if not ov.get("pin"):
            drop(i, "one_local_outlet", "a CDC or FDA action no other outlet has yet", score=i["score"])
            st["urls"].pop(canonical_url(i["url"]), None)   # looked at again next run, when others may have it
            del kept[k]

    # coverage: a story many outlets are reporting ranks a little higher (capped)
    for i in kept.values():
        base = i.setdefault("base_score", i["score"])
        i["score"] = round(base + min(i["related"] * cfg["coverage_weight"], cfg["coverage_cap"]), 2)
    full = rank(list(kept.values()), cfg.get("outlet_repeat_penalty", 0.0), now,
                cfg.get("half_life_hours", 0.0), cfg.get("disease_repeat_penalty", 0.0))
    ranked = reserve(full, cfg["max_items"], cfg.get("policy", {}).get("slots", 0))
    # carry a reserve past the published list, so a story that ages out or is hidden leaves a gap that the next
    # best one fills, instead of being lost once its URL is remembered as seen
    shown = {i["id"] for i in ranked}
    st["items"] = ranked + [i for i in full if i["id"] not in shown][: cfg["max_items"]]
    stored = {i["id"] for i in st["items"]}
    for i in full:   # cleared the cutoff but ranked below everything kept: gone, so say so
        if i["id"] not in stored and i.get("published_at", "") >= (now - dt.timedelta(days=1)).isoformat():
            drop(i, "ranked_out", f"score {i['score']}, below the {len(stored)} stories kept",
                 score=i["score"], score_reasons=i.get("score_reasons", []))
            st["urls"].pop(canonical_url(i["url"]), None)   # looked at again next run
    prune_state(st, now, cfg["novelty_days"] + 1)
    return ranked


WEEK_KEEP = 25   # stories kept per week
WEEK_FIELDS = ("id", "title", "url", "domain", "outlet", "tier", "published_at", "pathogens", "location",
               "score", "related", "topic")


def archive_week_news(items: list[dict], week_dir: Path) -> None:
    """Keep each MMWR week's top stories (by the week they were published), as a record in the repo.
    A story seen across runs keeps its highest score and coverage count."""
    by_week: dict[str, list[dict]] = {}
    for i in items:
        y, w = mmwr_week_of(dt.date.fromisoformat(i["published_at"][:10]))
        by_week.setdefault(f"{y}-W{w:02d}", []).append(i)
    for key, new in by_week.items():
        path = week_dir / f"{key}.json"
        old = {i["id"]: i for i in (load_json(path) if path.exists() else [])}
        for i in new:
            rec = {k: i.get(k) for k in WEEK_FIELDS}
            if i["id"] in old:
                rec["score"] = max(rec["score"] or 0, old[i["id"]].get("score") or 0)
                rec["related"] = max(rec["related"] or 0, old[i["id"]].get("related") or 0)
            old[i["id"]] = rec
        top = sorted(old.values(), key=lambda r: -(r.get("score") or 0))[:WEEK_KEEP]
        week_dir.mkdir(parents=True, exist_ok=True)
        write_json(path, top)


HISTORY = PROCESSED / "news_history.json"
HISTORY_DAYS = 30   # how far back each disease's stories are kept
HISTORY_KEEP = 200  # and at most this many per disease, as a safeguard


def update_news_history(items: list[dict], path: Path = HISTORY, keep: int = HISTORY_KEEP, cfg: dict | None = None,
                        now: dt.datetime | None = None, days: int = HISTORY_DAYS) -> bool:
    """The last 30 days of kept stories (listed or in reserve) for each news pathogen, so a disease page keeps its news after the stories
    leave the 60-story list (Chandipura's coverage was gone within days). Returns whether the file changed."""
    old = load_json(path) if path.exists() else {}
    blocked = {d.lower() for d in (cfg or {}).get("blocked_sources", [])}
    names = {n.lower() for n in (cfg or {}).get("blocked_outlet_names", [])}
    ai_rx = re.compile(cfg["ai_generated"], re.I) if cfg and cfg.get("ai_generated") else None
    ok = lambda i: not blocked_source(i.get("domain", ""), i.get("outlet", ""), blocked, names) and not (
        ai_rx and ai_rx.search(i.get("title", ""))) and not vaccine_misinformation(i.get("title", ""), cfg) and not video_clip(i.get("title", ""), cfg)   # a site blocked later leaves the history too
    hist = {k: {i["id"]: i for i in v if ok(i)} for k, v in old.items()}
    for i in items:
        if not ok(i):
            continue
        rec = {k: i.get(k) for k in WEEK_FIELDS}
        for p in i.get("pathogens") or []:
            hist.setdefault(p, {})[i["id"]] = rec
    cutoff = ((now or now_utc()) - dt.timedelta(days=days)).isoformat()
    new = {p: rows for p, v in sorted(hist.items())
           if (rows := sorted((r for r in v.values() if (r.get("published_at") or "") >= cutoff),
                              key=lambda r: r.get("published_at") or "", reverse=True)[:keep])}
    if new == old and path.exists():
        return False
    write_json(path, new)
    return True


DROPPED = DATA / "state" / "news_dropped.json"
DROPPED_KEEP_DAYS = 3
DROPPED_MAX = 1000


def update_dropped_log(drops: list[dict], items: list[dict], cfg: dict, now: dt.datetime,
                       path: Path = DROPPED) -> dict:
    """Keep the stories turned away in the last few days, with the rule that turned each away, so a missed
    story can be found without rerunning anything. Only headlines naming a disease or an outbreak word are
    kept; the rest (search noise, mostly) is only counted. A story that later makes the list leaves the log."""
    pats, epi = compile_terms(cfg["pathogens"]), compile_terms(cfg["epi_terms"])
    counts: dict[str, int] = {}
    for d in drops:
        counts[d["reason"]] = counts.get(d["reason"], 0) + 1
    old = load_json(path) if path.exists() else {}
    log_by_url = {canonical_url(e["url"]): e for e in old.get("stories", [])}
    for d in drops:
        title = d["title"]
        if not (find_pathogens(title, pats) or find_pathogens(title, epi)):
            continue
        key = canonical_url(d["url"])
        entry = {k: v for k, v in d.items() if v not in ("", [], None)}
        entry["first_seen"] = log_by_url.get(key, {}).get("first_seen", now.replace(microsecond=0).isoformat())
        log_by_url[key] = entry
    listed = {canonical_url(i["url"]) for i in items}
    cutoff = (now - dt.timedelta(days=DROPPED_KEEP_DAYS)).isoformat()
    stories = sorted((e for k, e in log_by_url.items() if k not in listed and e["first_seen"] >= cutoff),
                     key=lambda e: (e["first_seen"], e.get("published_at", "")), reverse=True)[:DROPPED_MAX]
    out = {"_note": "Stories the news pipeline turned away in the last 3 days, newest first, with the rule that "
                    "turned each away. Search: python -m pipeline dropped TERM",
           "stories": stories}
    if stories != old.get("stories") or not path.exists():   # the workflow commits it, so it must exist
        text = "{\n" + f' "_note": {json.dumps(out["_note"])},\n "stories": [\n' + ",\n".join(
            "  " + json.dumps(e, ensure_ascii=False) for e in stories) + "\n ]\n}\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")   # one story a line, so the commits diff cleanly
    return counts


def show_dropped(term: str = "", path: Path = DROPPED) -> list[dict]:
    """Print logged drops whose headline, outlet or reason matches term (all of them if empty)."""
    stories = load_json(path).get("stories", []) if path.exists() else []
    rx = re.compile(re.escape(term), re.I) if term else None
    hits = [e for e in stories if not rx or rx.search(" ".join(str(e.get(k, "")) for k in ("title", "outlet", "reason", "detail")))]
    for e in hits:
        print(f"{e.get('published_at', '')[:16]}  {e['reason']:<28} {e.get('outlet') or e.get('domain', ''):<22} {e['title']}"
              + (f"  [{e['detail']}]" if e.get("detail") else ""))
    print(f"{len(hits)} of {len(stories)} logged")
    return hits


def old_articles(path: Path = STATE.parent / "bsky_posted.json", days: int = 30) -> dict:
    """Stories the Bluesky check opened and found to be a month old or more: hidden here too. A shorter gap can be an
    outlet updating a running story, which is fine on the news page."""
    held = load_json(path).get("held", {}) if path.exists() else {}
    return {v["url"]: {"hide": True} for v in held.values() if v.get("url") and v.get("dated")
            and (dt.datetime.fromisoformat(v["at"]).date() - dt.date.fromisoformat(v["dated"])).days >= days}


def run(fetch=http_get, out_dir: Path = PROCESSED, state_path: Path = STATE) -> list[dict]:
    cfg = load_json(CONFIG / "news.json")
    ov_path = CONTENT / "news_overrides.json"
    overrides = load_json(ov_path).get("overrides", {}) if ov_path.exists() else {}
    now = now_utc()
    overrides = {**old_articles(), **overrides}
    raw, errors = fetch_all(cfg, fetch)
    st = load_state(state_path)
    # stories an earlier run dropped for their score are looked at again (runs before this rule marked them seen)
    if DROPPED.exists():
        for e in load_json(DROPPED).get("stories", []):
            if e.get("reason") in ("below_min_score", "ranked_out"):
                st["urls"].pop(canonical_url(e["url"]), None)
    drops: list[dict] = []
    items = process(raw, cfg, st, now, overrides, drops)
    counts = update_dropped_log(drops, items, cfg, now)
    log.info("news: turned away %s", ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1])))
    out_path = out_dir / "news.json"
    previous = load_json(out_path) if out_path.exists() else None
    changed = previous != json.loads(json.dumps(items))
    # every story kept, the reserve included: a disease page lists its own stories, not only the top 60
    update_news_history(st.get("items", items), out_dir / "news_history.json", cfg=cfg)
    if changed:
        write_json(out_path, items)
        write_json(state_path, st, compact=True)
        archive_week_news(items, out_dir / "news_weeks")
    log.info("news: %d items from %d fetched (%d feed errors)%s", len(items), len(raw), len(errors),
             "" if changed else "; no change")
    return items
