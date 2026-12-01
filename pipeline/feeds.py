"""Feed parsing shared by the news pipeline: RSS 2.0, Atom, WHO Disease Outbreak News."""
from __future__ import annotations

import datetime as dt
import email.utils
import json
import logging
from html.parser import HTMLParser


try:  # hardened XML parsing when available
    from defusedxml import ElementTree as ET  # type: ignore
except ImportError:  # pragma: no cover - stdlib expat has entity-expansion limits
    import xml.etree.ElementTree as ET  # noqa: S405

log = logging.getLogger(__name__)
ATOM = "{http://www.w3.org/2005/Atom}"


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
