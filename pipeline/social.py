"""Automatic Bluesky posts from the Endemicity account, run by the deploy workflow after each site build.

  python -m pipeline bluesky             post whatever is due (needs BLUESKY_HANDLE and BLUESKY_APP_PASSWORD)
  python -m pipeline bluesky --dry-run   print what would be posted

Three kinds of post:
  weekly   once per MMWR week, when CDC's new week lands: the headline count and the biggest moves
  focus    a disease or state that is newly in In focus, with that disease's page and chart
  story    once a day, the highest-scored US story from the news queue that hasn't been posted

There's no state file: before posting, it reads the account's recent posts and skips anything already linked.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import logging
import os
import urllib.parse
import urllib.request
from pathlib import Path

from .common import CONFIG, PROCESSED, SITE, USER_AGENT, load_json, now_utc

log = logging.getLogger(__name__)
MAX_TEXT = 300            # Bluesky's limit, in graphemes; the posts here stay well under it in characters
MAX_BLOB = 950_000        # images must be under 1 MB
FOCUS_PER_RUN = 2         # new In focus posts per run, so a big week doesn't flood the feed
STORY_GAP_HOURS = 20      # at most one story a day
STORY_AFTER_UTC = 13      # and not before about 7 am Central


class Bluesky:
    def __init__(self, handle: str, password: str, pds: str = "https://bsky.social", opener=urllib.request.urlopen):
        self.pds, self.open = pds.rstrip("/"), opener
        s = self._call("com.atproto.server.createSession", {"identifier": handle, "password": password}, auth=False)
        self.did, self.jwt = s["did"], s["accessJwt"]

    def _call(self, method: str, body=None, *, auth=True, raw: bytes | None = None, ctype="application/json", query=None):
        url = f"{self.pds}/xrpc/{method}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {self.jwt}"
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
        with self.open(req, timeout=60) as r:
            return json.loads(r.read().decode() or "{}")

    def recent_links(self, pages: int = 2) -> tuple[set, list]:
        """External links in the account's recent posts, and the times of its recent posts linking off-site."""
        links, offsite, cursor = set(), [], None
        for _ in range(pages):
            q = {"actor": self.did, "limit": 100, "filter": "posts_no_replies"}
            if cursor:
                q["cursor"] = cursor
            out = self._call("app.bsky.feed.getAuthorFeed", query=q)
            for f in out.get("feed", []):
                rec = f.get("post", {}).get("record", {})
                uri = ((rec.get("embed") or {}).get("external") or {}).get("uri")
                if uri:
                    links.add(uri)
                    if "endemicity.org" not in uri:
                        offsite.append(rec.get("createdAt", ""))
            cursor = out.get("cursor")
            if not cursor:
                break
        return links, offsite

    def upload(self, png: Path):
        data = png.read_bytes()
        ctype = "image/png"
        if len(data) > MAX_BLOB:
            from PIL import Image   # comes with matplotlib
            buf = io.BytesIO()
            Image.open(png).convert("RGB").save(buf, "JPEG", quality=85)
            data, ctype = buf.getvalue(), "image/jpeg"
        return self._call("com.atproto.repo.uploadBlob", raw=data, ctype=ctype)["blob"]

    def post(self, text: str, link: str, title: str, description: str, image: Path | None = None) -> str:
        external = {"uri": link, "title": title[:300], "description": description[:300]}
        if image and image.exists():
            external["thumb"] = self.upload(image)
        record = {"$type": "app.bsky.feed.post", "text": text[:MAX_TEXT], "langs": ["en"],
                  "createdAt": now_utc().strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                  "embed": {"$type": "app.bsky.embed.external", "external": external}}
        out = self._call("com.atproto.repo.createRecord", {"repo": self.did, "collection": "app.bsky.feed.post",
                                                            "record": record})
        return out.get("uri", "")


# ---- what to post ----------------------------------------------------------------

def _card(site: Path, prefix: str, cur: dict) -> Path | None:
    hits = sorted(site.glob(f"og/{prefix}-{cur['year']}-w{cur['week']:02d}-*.png"))
    return hits[0] if hits else None


def weekly_post(summary: dict, us: dict, base: str, site: Path) -> dict:
    cur, head = summary["current"], summary["headline"]
    names = {d["id"]: d["name"] for d in summary["diseases"]}
    total = head["total"] - head.get("other", 0)
    res = us["results"]
    above = sorted((k for k, r in res.items() if r.get("status") == "above" and r.get("ratio")), key=lambda k: -res[k]["ratio"])
    below = sorted((k for k, r in res.items() if r.get("status") == "below" and r.get("ratio")), key=lambda k: res[k]["ratio"])
    lines = [f"MMWR week {cur['week']}: {head['above']} of {total} tracked diseases are above baseline."]
    if above:
        lines.append("Highest: " + ", ".join(f"{names.get(k, k)} {res[k]['ratio']:.1f}×" for k in above[:3]) + ".")
    if below:
        lines.append("Lowest: " + ", ".join(f"{names.get(k, k)} {res[k]['ratio']:.1f}×" for k in below[:2]) + ".")
    text = "\n\n".join(lines)
    while len(text) > MAX_TEXT and len(lines) > 1:
        lines.pop()
        text = "\n\n".join(lines)
    end = dt.date.fromisoformat(cur["week_ending"])
    return {"kind": "weekly", "text": text, "link": f"{base}/week-{cur['year']}-{cur['week']:02d}.html",
            "title": f"Baseline · MMWR week {cur['week']}, {cur['year']}",
            "description": f"Week ending {end:%b} {end.day}. US case counts against each disease's own baseline.",
            "image": _card(site, "baseline", cur)}


def focus_posts(summary: dict, base: str, site: Path) -> list[dict]:
    """In focus as on the home page: watchlist diseases far above last year nationally, and states far above their
    own last year."""
    cur = summary["current"]
    prev = cur["year"] - 1
    out = []
    for w in summary.get("watchlist", []):
        if not w.get("ytd"):
            continue
        link = f"{base}/disease/{w['id']}/"
        if w.get("off_chart"):
            text = (f"In focus: {w['name']}. {w['ytd']:,} US cases this year, against {w.get('prev_ytd', 0):,} "
                    f"by this week of {prev}" + (f" ({w['ratio']}×)." if w.get("ratio") else "."))
            out.append({"kind": "focus", "text": text, "link": link, "title": f"{w['name']} · Endemicity",
                        "description": "Weekly US cases, states, news and reference notes.",
                        "image": _card(site, w["id"], cur)})
        else:
            for s in w.get("state_surges", []):
                text = (f"In focus: {w['name']} in {s['name']}. {s['ytd']:,} cases this year, against "
                        f"{s.get('prev_ytd', 0):,} by this week of {prev}" + (f" ({s['ratio']}×)." if s.get("ratio") else "."))
                if w.get("late_weekly"):
                    text += " Counts reach CDC weeks late, so recent weeks will fill in."
                out.append({"kind": "focus", "text": text, "link": f"{link}?area={s['id']}",
                            "title": f"{w['name']} · Endemicity", "description": f"{w['name']}: weekly US cases, states and news.",
                            "image": _card(site, w["id"], cur)})
    return out


def story_post(news: list, posted: set, now: dt.datetime) -> dict | None:
    day_ago = (now - dt.timedelta(hours=24)).isoformat()
    pool = [x for x in news if "us" in (x.get("score_reasons") or []) and (x.get("published_at") or "") >= day_ago
            and str(x.get("url", "")).startswith("https://") and x["url"] not in posted]
    if not pool:
        return None
    x = max(pool, key=lambda x: x.get("score") or 0)
    return {"kind": "story", "text": x["title"], "link": x["url"], "title": x["title"],
            "description": x.get("outlet") or x.get("domain", ""), "image": None}


def due(data_dir: Path, site: Path, posted: set, offsite_times: list, now: dt.datetime) -> list[dict]:
    cfg = load_json(CONFIG / "site.json")
    base = cfg["base_url"].rstrip("/")
    summary = load_json(data_dir / "baseline.json")
    us = load_json(data_dir / "areas" / "US.json")
    posts = []
    w = weekly_post(summary, us, base, site)
    if w["link"] not in posted:
        posts.append(w)
    posts += [p for p in focus_posts(summary, base, site) if p["link"] not in posted][:FOCUS_PER_RUN]
    recent_story = any(t >= (now - dt.timedelta(hours=STORY_GAP_HOURS)).isoformat() for t in offsite_times)
    if now.hour >= STORY_AFTER_UTC and not recent_story:
        s = story_post(load_json(data_dir / "news.json") or [], posted, now)
        if s:
            posts.append(s)
    return posts


def run(dry_run: bool = False, data_dir: Path = PROCESSED, site: Path = SITE) -> list[dict]:
    now = now_utc()
    handle = os.environ.get("BLUESKY_HANDLE", "").strip()
    password = os.environ.get("BLUESKY_APP_PASSWORD", "").strip()
    if dry_run or not (handle and password):
        if not dry_run:
            log.warning("bluesky: BLUESKY_HANDLE or BLUESKY_APP_PASSWORD not set; showing what would post")
        posts = due(data_dir, site, set(), [], now)
        for p in posts:
            print(f"--- {p['kind']} → {p['link']}  (image: {p['image'].name if p['image'] else 'none'})\n{p['text']}\n")
        return posts
    bsky = Bluesky(handle, password, os.environ.get("BLUESKY_PDS", "https://bsky.social"))
    posted, offsite = bsky.recent_links()
    posts = due(data_dir, site, posted, offsite, now)
    for p in posts:
        try:
            uri = bsky.post(p["text"], p["link"], p["title"], p["description"], p["image"])
            log.info("bluesky: posted %s %s", p["kind"], uri)
        except Exception as e:   # one bad post shouldn't stop the rest, or the deploy
            log.error("bluesky: %s post failed: %s", p["kind"], e)
    if not posts:
        log.info("bluesky: nothing due")
    return posts
