"""Signals: pull official and news feeds, drop noise, cluster duplicates, score.

Only headline, link, source and date are published. Article text is used for
scoring and then discarded, so nothing copyrighted is republished.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import json
import logging
import re
from html.parser import HTMLParser

from .common import CONFIG, CONTENT, PROCESSED, http_get, is_safe_url, load_json, now_utc, write_if_changed

try:  # hardened XML parsing when available
    from defusedxml import ElementTree as ET  # type: ignore
except ImportError:  # pragma: no cover - stdlib expat has entity-expansion limits
    import xml.etree.ElementTree as ET  # noqa: S405

log = logging.getLogger(__name__)
ATOM = "{http://www.w3.org/2005/Atom}"
WORD = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "of", "in", "and", "to", "for", "on", "with", "at", "by", "from", "as", "is", "are",
        "new", "update", "news", "after", "over", "amid", "us"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data):
        self.parts.append(data)


def strip_html(s: str) -> str:
    p = _Text()
    p.feed(s or "")
    return " ".join(" ".join(p.parts).split())


def parse_date(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        d = None
    if d is None:
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def parse_feed(data: bytes) -> list[dict]:
    """RSS 2.0 or Atom -> [{title, link, published, text}]."""
    root = ET.fromstring(data)
    items = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link = ""
            for ln in e.findall(f"{ATOM}link"):
                if ln.get("rel", "alternate") == "alternate":
                    link = ln.get("href", "")
                    break
            items.append({
                "title": strip_html(e.findtext(f"{ATOM}title", "")),
                "link": link.strip(),
                "published": parse_date(e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")),
                "text": strip_html(e.findtext(f"{ATOM}summary", "") or e.findtext(f"{ATOM}content", "")),
            })
        return items
    for it in root.iter("item"):
        items.append({
            "title": strip_html(it.findtext("title", "")),
            "link": (it.findtext("link", "") or "").strip(),
            "published": parse_date(it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date")),
            "text": strip_html(it.findtext("description", "")),
        })
    return items


def parse_who_don(data: bytes) -> list[dict]:
    obj = json.loads(data)
    out = []
    for v in obj.get("value", []):
        url_name = v.get("UrlName") or ""
        link = f"https://www.who.int/emergencies/disease-outbreak-news/item/{url_name}" if url_name else ""
        out.append({
            "title": strip_html(v.get("Title", "")),
            "link": link,
            "published": parse_date(v.get("PublicationDateAndTime") or v.get("PublicationDate")),
            "text": strip_html(v.get("Summary", "") or v.get("Overview", "")),
        })
    return out


def tokens(s: str) -> set[str]:
    return {w for w in WORD.findall(s.lower()) if w not in STOP and len(w) > 2}


def similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def score(item: dict, feed: dict, terms: dict) -> tuple[float, str]:
    hay = f"{item['title']} {item['text']}".lower()
    total = float(feed.get("weight", 1))
    for term, w in terms["event"].items():
        if term in hay:
            total += w
    for term, w in terms["negative"].items():
        if term in item["title"].lower():
            total += w
    disease = ""
    for term, name in terms["diseases"].items():
        if re.search(rf"\b{re.escape(term)}\b", hay):
            disease = name
            total += terms.get("disease_weight", 2)
            break
    return total, disease


def cluster(items: list[dict], threshold: float) -> list[dict]:
    """Greedy clustering on title-word overlap; the best-scored item leads each cluster."""
    items = sorted(items, key=lambda x: (x["kind"] == "official", x["score"], x["published"]), reverse=True)
    clusters: list[dict] = []
    for it in items:
        toks = tokens(it["title"])
        for c in clusters:
            if similarity(toks, c["_tokens"]) >= threshold:
                c["similar"] += 1
                c["_tokens"] |= toks
                break
        else:
            clusters.append({**it, "similar": 0, "_tokens": toks})
    for c in clusters:
        c.pop("_tokens", None)
    return clusters


def run(fetch=http_get) -> dict:
    cfg = load_json(CONFIG / "signals.json")
    overrides = load_json(CONTENT / "signals_overrides.json").get("overrides", {})
    cutoff = now_utc() - dt.timedelta(days=cfg["max_age_days"])
    collected, errors = [], []
    for feed in cfg["feeds"]:
        try:
            data = fetch(feed["url"])
            items = parse_who_don(data) if feed["type"] == "who_don" else parse_feed(data)
        except Exception as exc:  # one broken feed should not stop the rest
            log.warning("feed %s failed: %s", feed["id"], exc)
            errors.append({"feed": feed["id"], "error": str(exc)[:200]})
            continue
        for it in items:
            if not it["title"] or not is_safe_url(it["link"]):
                continue
            if it["published"] is None or it["published"] < cutoff:
                continue
            ov = overrides.get(it["link"], {})
            if ov.get("hide"):
                continue
            s, disease = score(it, feed, cfg["terms"])
            if ov.get("pin"):
                s += 100
            collected.append({"title": it["title"], "link": it["link"], "published": it["published"],
                              "source": feed["name"], "kind": feed["kind"], "disease": disease,
                              "score": s, "ref": ov.get("ref", "")})
    kept = [c for c in cluster(collected, cfg["dedupe_similarity"]) if c["score"] >= cfg["min_score"]]
    kept.sort(key=lambda x: (x["score"] >= 100, x["published"]), reverse=True)
    out = {
        "generated": now_utc().isoformat(),
        "errors": errors,
        "items": [{**{k: v for k, v in c.items() if k != "published"},
                   "published": c["published"].isoformat(), "score": round(c["score"], 1)}
                  for c in kept[: cfg["max_items"]]],
    }
    write_if_changed(PROCESSED / "signals.json", out, ignore=("generated", "errors"))
    log.info("signals: %d kept from %d (%d feed errors)", len(out["items"]), len(collected), len(errors))
    return out
