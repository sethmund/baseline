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


def top_by_source(items: list[dict], n: int = TOP) -> list[dict]:
    """The n highest-ranked stories from n different sources: a second CIDRAP story gives way to the next outlet's."""
    out, used = [], set()
    for i in items:
        if source_of(i) in used:
            continue
        out.append(i)
        used.add(source_of(i))
        if len(out) == n:
            break
    return out


MAX_AGE_HOURS = 48   # a story older than this isn't news to post


def new_top(items: list[dict], posted: dict, n: int = TOP, stories: dict | None = None,
            now: dt.datetime | None = None) -> list[dict]:
    """The n highest-ranked stories not posted before, from n different sources. Agency notices (WHO, PAHO, CDC,
    ECDC) are left out: their titles ("Nipah virus infection-India") don't read as posts. So are sites not known as
    news outlets (tier other), stories older than MAX_AGE_HOURS, and another outlet's headline for news already
    posted ("Two more Pennsylvanians die from measles" after "Pennsylvania confirms 2 more measles deaths")."""
    from .news import story_twin
    done = list((stories or {}).values())
    cut = ((now or now_utc()) - dt.timedelta(hours=MAX_AGE_HOURS)).isoformat()
    ok = [i for i in items if i["id"] not in posted and i.get("tier") not in ("agency", "other")
          and i.get("published_at", cut) >= cut
          and not (i.get("pathogens") and any(d.get("pathogens") and story_twin(i, d) for d in done))]
    return top_by_source(ok, n)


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
        env: dict | None = None) -> dict | None:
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
    fresh = new_top(items, state["posted"], stories=state["stories"], now=now)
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
