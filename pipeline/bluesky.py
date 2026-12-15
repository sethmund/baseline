"""Post the news list's new top stories to Bluesky, once per update.

Every 3 hours (its own workflow) it posts the two highest-ranked stories in news.json that haven't been
posted before, from two different sources, as one post: their headlines, with a link card to the site's News page (most story links are
Google News redirects, which make bad link cards). With nothing left to post, it posts nothing. Needs BSKY_HANDLE and BSKY_APP_PASSWORD; without them it does nothing.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import urllib.request
from pathlib import Path

from .common import CONFIG, DATA, PROCESSED, USER_AGENT, load_json, now_utc, write_json

log = logging.getLogger(__name__)
STATE = DATA / "state" / "bsky_posted.json"
IMAGE = Path(__file__).resolve().parent.parent / "web" / "assets" / "img" / "og-default.png"
TOP = 2              # stories per post; posts go out every 3 hours, two per 6-hour news update
LIMIT = 300          # Bluesky's limit, in graphemes; headlines are almost all plain text, so characters
KEEP_DAYS = 14       # how long a posted story is remembered


def story_line(item: dict) -> str:
    return item["title"].strip()   # headline only; the outlet would eat into the 300 characters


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


def new_top(items: list[dict], posted: dict, n: int = TOP) -> list[dict]:
    """The n highest-ranked stories not posted before, from n different sources."""
    return top_by_source([i for i in items if i["id"] not in posted], n)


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


def build_record(text: str, site: dict, thumb: dict | None, now: dt.datetime) -> dict:
    external = {"uri": site["base_url"].rstrip("/") + "/news/", "title": f"News · {site['title']}",
                "description": "Infectious disease news and health politics, updated every six hours."}
    if thumb:
        external["thumb"] = thumb
    return {"$type": "app.bsky.feed.post", "text": text, "langs": ["en"],
            "createdAt": now.isoformat().replace("+00:00", "Z"),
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
    items = load_json(news_path) if news_path.exists() else []
    fresh = new_top(items, state["posted"])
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
    record = build_record(post_text(fresh), site, thumb, now)
    client.post(record)
    for i in fresh:
        state["posted"][i["id"]] = now.isoformat()
    write_json(state_path, state)
    log.info("bluesky: posted %d stories", len(fresh))
    return record
