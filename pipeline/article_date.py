"""The date an article's own page gives, checked before the story is posted to Bluesky.

Google News sometimes lists an old article under today's date (a 2021 Johnson & Johnson vaccine pause, listed on
Dec 24, 2026), and its links hide the article's address behind a redirect only a browser follows. So this opens the
link in Chrome, as pipeline/aphis.py does, and reads the date from the page's metadata.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re

log = logging.getLogger(__name__)
META = ("article:published_time", "og:article:published_time", "townnews.content.published_time", "datepublished",
        "parsely-pub-date", "sailthru.date", "pubdate", "publishdate", "publish-date", "publish_date", "dc.date.issued",
        "dc.date", "date")
ARTICLE = re.compile(r"article|report|posting", re.I)
PAGE_JS = """() => ({
  url: location.href,
  ld: [...document.querySelectorAll('script[type="application/ld+json"]')].map(e => e.textContent),
  meta: [...document.querySelectorAll('meta')].map(e => [
    (e.getAttribute('property') || e.getAttribute('name') || e.getAttribute('itemprop') || '').toLowerCase(),
    e.getAttribute('content') || ''])
})"""


def to_date(text) -> dt.date | None:
    m = re.match(r"\s*(\d{4})-?(\d{2})-?(\d{2})", str(text or ""))
    if m:
        y, mo, d = map(int, m.groups())
    else:
        from email.utils import parsedate_to_datetime
        try:
            return parsedate_to_datetime(str(text)).date()
        except (TypeError, ValueError):
            pass
        for fmt in ("%B %d, %Y", "%b %d, %Y", "%m/%d/%Y"):
            try:
                return dt.datetime.strptime(str(text).strip(), fmt).date()
            except ValueError:
                continue
        return None
    try:
        return dt.date(y, mo, d) if 1995 <= y <= 2100 else None
    except ValueError:
        return None


def _ld_dates(node) -> list[dt.date]:
    """datePublished of every article in a page's structured data, in order."""
    if isinstance(node, list):
        return [d for n in node for d in _ld_dates(n)]
    if not isinstance(node, dict):
        return []
    out = []
    if ARTICLE.search(json.dumps(node.get("@type", ""))) and (d := to_date(node.get("datePublished"))):
        out.append(d)
    for key in ("@graph", "mainEntity", "mainEntityOfPage"):
        out += _ld_dates(node.get(key))
    return out


def date_in(page: dict) -> dt.date | None:
    """The publication date in {url, ld, meta}: structured data first, then meta tags, then the address."""
    for text in page.get("ld", []):
        try:
            found = _ld_dates(json.loads(text, strict=False))
        except ValueError:
            continue
        if found:
            return found[0]
    meta: dict[str, str] = {}
    for name, value in page.get("meta", []):
        meta.setdefault(name, value)
    for name in META:
        if d := to_date(meta.get(name)):
            return d
    m = re.search(r"/(20\d{2})[/-](\d{1,2})[/-](\d{1,2})(?:[/-]|$)", page.get("url", ""))
    return to_date(f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}") if m else None


class Reader:
    """Opens links in one Chrome, started on the first link and closed at the end."""

    def __init__(self, timeout_ms: int = 15_000):
        self.timeout = timeout_ms
        self.pw = self.browser = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.browser:
            self.browser.close()
        if self.pw:
            self.pw.stop()

    def _start(self) -> None:
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.launch(channel="chrome", headless=True)   # GitHub's runners come with Chrome
        except Exception:
            self.browser = self.pw.chromium.launch(headless=True)

    def __call__(self, url: str) -> dt.date | None:
        """The article's date, or None when the page won't open or gives none."""
        page = None
        try:
            if not self.browser:
                self._start()
            page = self.browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
            page.wait_for_url(lambda u: "news.google.com" not in u, wait_until="domcontentloaded", timeout=self.timeout)
            found = date_in(page.evaluate(PAGE_JS))
            log.info("article date: %s at %s", found or "none", page.url[:150])
            return found
        except Exception as exc:
            log.warning("article date: couldn't read %s: %s", url[:80], str(exc).splitlines()[0][:160] if str(exc) else exc)
            return None
        finally:
            if page:
                page.close()
