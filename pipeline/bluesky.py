"""Post the news list's new top stories to Bluesky, once per update.

Every 3 hours (its own workflow) it posts the two highest-ranked stories in news.json that haven't been
posted before, from two different sources, as one post: each headline under a tag line naming the disease (as a
hashtag) and the place, with a link card to the site's News page (most story links are
Google News redirects, which make bad link cards). With nothing left to post, it posts nothing. Needs BSKY_HANDLE and BSKY_APP_PASSWORD; without them it does nothing.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import urllib.request
from pathlib import Path

from . import article_date, news
from .common import CONFIG, DATA, PROCESSED, USER_AGENT, load_json, now_utc, write_json

log = logging.getLogger(__name__)
STATE = DATA / "state" / "bsky_posted.json"
IMAGE = Path(__file__).resolve().parent.parent / "web" / "assets" / "img" / "og-default.png"
TOP = 2              # stories per post; posts go out every 3 hours
LIMIT = 300          # Bluesky's limit, in graphemes; headlines are almost all plain text, so characters
KEEP_DAYS = 14       # how long a posted story is remembered


# hashtags for disease labels whose plain form makes a poor tag; others drop spaces and punctuation
HASHTAGS = {"E. coli": "Ecoli", "Unknown illness": "", "COVID-19": "COVID19", "Rift Valley fever": "RiftValleyFever",
            "Lyme disease": "LymeDisease", "Yellow fever": "YellowFever", "Lassa fever": "LassaFever"}


def hashtag(label: str) -> str:
    """'Hepatitis B' -> 'HepatitisB'; '' when the disease makes no useful tag."""
    if label in HASHTAGS:
        return HASHTAGS[label]
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", label) if w)


def tag_line(item: dict) -> str:
    """'#Chikungunya · Cuba': what the story is about and where, before the headline."""
    label = (item.get("pathogens") or [""])[0]
    tag = hashtag(label) if label else ""
    what = f"#{tag}" if tag else (label or ("Health policy" if item.get("topic") == "policy" else ""))
    return " · ".join(x for x in (what, item.get("location") or "") if x)


def story_line(item: dict) -> str:
    head = tag_line(item)   # no outlet: it would eat into the 300 characters
    return f"{head}\n{item['title'].strip()}" if head else item["title"].strip()


def tag_facets(text: str, items: list[dict]) -> list[dict]:
    """Bluesky only links a hashtag given its byte range in the post's text."""
    out, raw = [], text.encode("utf-8")
    for tag in dict.fromkeys(hashtag(i["pathogens"][0]) for i in items if i.get("pathogens")):
        if not tag:
            continue
        for m in re.finditer(rb"(?<![\w#])#" + re.escape(tag.encode()) + rb"(?![\w])", raw):
            out.append({"index": {"byteStart": m.start(), "byteEnd": m.end()},
                        "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": tag}]})
    return out


def shorten(title: str, n: int) -> str:
    if len(title) <= n:
        return title
    cut = title[: n - 1].rsplit(" ", 1)[0].rstrip(",;:-–—")
    return cut + "…"


def post_text(items: list[dict], limit: int = LIMIT) -> str:
    """The stories, one paragraph each. When they don't fit, the longest headlines are shortened."""
    lines = [story_line(i) for i in items]
    text = "\n\n".join(lines)
    while len(text) > limit:
        k = max(range(len(items)), key=lambda j: len(items[j]["title"]))
        over = len(text) - limit
        items = [dict(i) for i in items]
        items[k]["title"] = shorten(items[k]["title"], max(20, len(items[k]["title"]) - over))
        lines = [story_line(i) for i in items]
        new = "\n\n".join(lines)
        if new == text:   # nothing left to shorten
            return new[: limit - 1] + "…"
        text = new
    return text


def source_of(item: dict) -> str:
    return (item.get("domain") or item.get("outlet") or "").lower()


MAX_AGE_HOURS = 48   # a story older than this isn't news to post
MIN_SCORE = 5.5      # the news list goes down to 2; with nothing this strong left, nothing is posted
OLD_DAYS = 3         # the article's own page may be this much older than the date Google News gave it
MAX_LINKS = 10       # pages opened in one run, at most
SAME_PLACE_HOURS = 72   # one post per disease and place in this long, unless a count went up

# A post can't be taken back, so its rules are stricter than the news page's: a story these turn away can still be listed there.
OFF_TOPIC = re.compile(
    r"\bsettle(?:s|d|ment)\b|\blawsuits?\b|\bsu(?:es|ed|ing)\b|\bverdict\b|\bfined\b|\bsentenced\b|\bpleads?\b|\bconvicted\b|"
    r"\b(?:to )?tours?\b (?!operator)|\bribbon.cutting\b|\bhonou?red\b|\bobituary\b|\bfundraiser\b", re.I)
EVERGREEN = re.compile(
    r"^(?:why|what|how|is|are|can|should|could|do|does|will)\b[^?]*\?|\bexplained\b|\bwhat (?:are|is) the (?:symptoms|signs)\b|"
    r"\binside look\b|\bgaining access\b|\?\s*$", re.I)


def new_count(item: dict, earlier: list[dict]) -> bool:
    """The headline gives a higher death or case count for its own place than the ones already posted."""
    def counts(i: dict) -> tuple[int, int]:
        deaths, national = news.death_count(i["title"])
        cases = 0
        for m in news.NUMBER.finditer(i["title"]):
            n = int(m.group(1).replace(",", ""))
            if (1900 <= n <= 2100 and "," not in m.group(1)) or news.NATIONAL_RX.search(i["title"][max(0, m.start() - 25):m.start()]):
                continue
            cases = max(cases, n)
        return (0 if national else deaths), cases
    d, c = counts(item)
    was = [counts(i) for i in earlier]
    return d > max(w[0] for w in was) if d else c > max(w[1] for w in was)


def date_problem(item: dict, date_of) -> tuple[str, str]:
    """(why the article's own page rules it out, its date): it's old, or a local story's page wouldn't say. National,
    wire and trade outlets block robots more often and are rarely misdated, so theirs can go without."""
    found = date_of(item["url"])
    if found is None:
        return ("couldn't check the article's date", "") if item.get("tier") == "local" else ("", "")
    listed = dt.datetime.fromisoformat(item["published_at"]).date()
    return ("old article", found.isoformat()) if (listed - found).days > OLD_DAYS else ("", found.isoformat())


def why_not(item: dict, done: list[dict], now: dt.datetime) -> str:
    """Why a story shouldn't be posted, or "" when it can be. `done` holds posted stories: title, pathogens, location, at."""
    if item.get("score", MIN_SCORE) < MIN_SCORE:
        return "low score"
    title, pathogen, loc = item["title"], (item.get("pathogens") or [""])[0], item.get("location") or ""
    if item.get("topic") != "policy" and OFF_TOPIC.search(title):   # a suit over the vaccine schedule is health policy news
        return "legal or ceremonial news"
    if EVERGREEN.search(title):
        return "explainer or question"
    if item.get("topic") == "policy" and item.get("tier") == "local" and not pathogen and not loc and not item.get("related"):
        return "only one local outlet has it"
    if not pathogen:
        return "same story already posted" if any(news.same_story(title, d["title"]) for d in done) else ""
    same = [d for d in done if (d.get("pathogens") or [""])[0] == pathogen]
    if any(news.story_twin(item, d) for d in same):
        return "same story already posted"
    deaths, _ = news.death_count(title)
    here = [d for d in same if loc and d.get("location") == loc]
    if deaths > 1 and any(news.death_count(d["title"])[0] == deaths for d in here):
        return "death count already posted"
    cut = (now - dt.timedelta(hours=SAME_PLACE_HOURS)).isoformat()
    recent = [d for d in here if d.get("at", "") >= cut]
    if recent and not new_count(item, recent):
        return "disease and place posted recently, no higher count"
    return ""


def new_top(items: list[dict], posted: dict, n: int = TOP, stories: dict | None = None,
            now: dt.datetime | None = None, held: dict | None = None, date_of=None) -> list[dict]:
    """The n highest-ranked stories not posted before, from n different sources. Agency notices (WHO, PAHO, CDC,
    ECDC) are left out: their titles ("Nipah virus infection-India") don't read as posts. So are sites not known as
    news outlets (tier other), stories older than MAX_AGE_HOURS, and anything why_not() turns away, which goes in
    `held` with the reason. date_of(url) reads the date on the article's own page, the last check."""
    now = now or now_utc()
    done = [{**s, "at": posted.get(k, "")} for k, s in (stories or {}).items()]
    cut = (now - dt.timedelta(hours=MAX_AGE_HOURS)).isoformat()
    ok = [i for i in items if i["id"] not in posted and i.get("tier") not in ("agency", "other")
          and i.get("published_at", cut) >= cut]
    out: list[dict] = []
    opened = 0
    for i in ok:
        if source_of(i) in {source_of(o) for o in out}:   # a second CIDRAP story gives way to the next outlet's
            continue
        reason = why_not(i, done + [{**o, "at": now.isoformat()} for o in out], now)
        if reason:
            if held is not None and reason != "low score":   # low scores are most of the list, not worth logging
                held[i["id"]] = {"title": i["title"], "outlet": i.get("outlet", ""), "reason": reason}
            continue
        if date_of:
            if opened == MAX_LINKS:
                break
            opened += 1
            reason, found = date_problem(i, date_of)
            if reason:
                if held is not None:
                    held[i["id"]] = {"title": i["title"], "outlet": i.get("outlet", ""), "reason": reason,
                                     **({"dated": found, "url": i["url"]} if found else {})}
                continue
        out.append(i)
        if len(out) == n:
            break
    return out


def log_held(state: dict, held: dict, now: dt.datetime, cutoff: str) -> None:
    """Keep what was turned away and why, next to what was posted, so the rules can be checked."""
    old = {k: v for k, v in state.get("held", {}).items() if v.get("at", "") >= cutoff}
    for k, v in held.items():
        if k not in old or v["reason"] == "old article":
            old[k] = {**v, "at": now.isoformat()}
        log.info("bluesky: held %s: %s", v["reason"], v["title"])
    state["held"] = {k: v for k, v in old.items() if k not in state["posted"]}


class Client:
    def __init__(self, pds: str):
        self.pds = pds.rstrip("/")
        self.jwt = ""
        self.did = ""

    def call(self, method: str, body: bytes, content_type: str = "application/json") -> dict:
        headers = {"User-Agent": USER_AGENT, "Content-Type": content_type}
        if self.jwt:
            headers["Authorization"] = f"Bearer {self.jwt}"
        req = urllib.request.Request(f"{self.pds}/xrpc/{method}", data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed https host)
            return json.loads(resp.read() or b"{}")

    def login(self, handle: str, password: str) -> None:
        r = self.call("com.atproto.server.createSession", json.dumps({"identifier": handle, "password": password}).encode())
        self.jwt, self.did = r["accessJwt"], r["did"]

    def upload(self, data: bytes, mime: str) -> dict:
        return self.call("com.atproto.repo.uploadBlob", data, mime)["blob"]

    def post(self, record: dict) -> dict:
        return self.call("com.atproto.repo.createRecord", json.dumps(
            {"repo": self.did, "collection": "app.bsky.feed.post", "record": record}).encode())


def build_record(text: str, site: dict, thumb: dict | None, now: dt.datetime, facets: list | None = None) -> dict:
    external = {"uri": site["base_url"].rstrip("/") + "/news/", "title": f"News · {site['title']}",
                "description": "Infectious disease news and health politics, updated throughout the day."}
    if thumb:
        external["thumb"] = thumb
    return {"$type": "app.bsky.feed.post", "text": text, "langs": ["en"],
            "createdAt": now.isoformat().replace("+00:00", "Z"), **({"facets": facets} if facets else {}),
            "embed": {"$type": "app.bsky.embed.external", "external": external}}


def run(news_path: Path = PROCESSED / "news.json", state_path: Path = STATE, client: Client | None = None,
        env: dict | None = None, date_of=None) -> dict | None:
    env = os.environ if env is None else env
    handle, password = env.get("BSKY_HANDLE", ""), env.get("BSKY_APP_PASSWORD", "")
    if client is None and not (handle and password):
        log.info("bluesky: BSKY_HANDLE / BSKY_APP_PASSWORD not set; not posting")
        return None
    now = now_utc()
    state = load_json(state_path) if state_path.exists() else {"posted": {}}
    cutoff = (now - dt.timedelta(days=KEEP_DAYS)).isoformat()
    state["posted"] = {k: v for k, v in state.get("posted", {}).items() if v >= cutoff}
    # what was posted, so another outlet's take on the same news isn't posted as new
    state["stories"] = {k: v for k, v in state.get("stories", {}).items() if k in state["posted"]}
    items = load_json(news_path) if news_path.exists() else []
    missing = [k for k in state["posted"] if k not in state["stories"]]   # posted before stories were recorded
    if missing:
        hist = news_path.parent / "news_history.json"
        known = {r["id"]: r for v in (load_json(hist) if hist.exists() else {}).values() for r in v if "id" in r}
        known.update({i["id"]: i for i in items})
        for k in missing:
            if k in known:
                state["stories"][k] = {"title": known[k]["title"], "pathogens": known[k].get("pathogens", []),
                                       "location": known[k].get("location", "")}
    held: dict[str, dict] = {}
    old = {k for k, v in state.get("held", {}).items() if v.get("reason") == "old article"}   # checked once is enough
    items = [i for i in items if i["id"] not in old]
    pick = lambda check: new_top(items, state["posted"], stories=state["stories"], now=now, held=held, date_of=check)
    if date_of or not (handle and password):
        fresh = pick(date_of)
    else:
        with article_date.Reader() as reader:
            fresh = pick(reader)
    log_held(state, held, now, cutoff)
    if not fresh:
        log.info("bluesky: no unposted stories left")
        write_json(state_path, state)
        return None
    site = load_json(CONFIG / "site.json")
    client = client or Client(env.get("BSKY_PDS", "https://bsky.social"))
    if handle and password:
        client.login(handle, password)
    try:
        thumb = client.upload(IMAGE.read_bytes(), "image/png") if IMAGE.exists() else None
    except Exception as exc:  # a card without a picture is still a post
        log.warning("bluesky: image upload failed: %s", str(exc)[:200])
        thumb = None
    text = post_text(fresh)
    record = build_record(text, site, thumb, now, tag_facets(text, fresh))
    client.post(record)
    for i in fresh:
        state["posted"][i["id"]] = now.isoformat()
        state["stories"][i["id"]] = {"title": i["title"], "pathogens": i.get("pathogens", []),
                                     "location": i.get("location", "")}
    write_json(state_path, state)
    log.info("bluesky: posted %d stories", len(fresh))
    return record
