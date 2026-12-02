"""Assemble the static site in site/ from web/ templates and processed data."""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import logging
import re
import shutil
import urllib.parse
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from . import og_image
from .common import CONFIG, CONTENT, PROCESSED, SITE, WEB, is_safe_url, load_json, now_utc, write_json

log = logging.getLogger(__name__)
DATA_FILES = ["baseline.json", "news.json", "papers.json", "note.json", "flu.json",
              "forecasts.json", "rt.json", "wastewater.json"]
TOKEN = re.compile(r"\{\{([A-Z_]+)\}\}")
SAFE_CODE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def origin(url: str) -> str:
    p = urllib.parse.urlparse(url)
    return f"{p.scheme}://{p.netloc}" if p.scheme == "https" and p.netloc else ""


def analytics(cfg: dict, prod: bool) -> tuple[str, dict]:
    """The analytics tag (production only) and the CSP sources it needs."""
    a = cfg.get("analytics", {})
    provider = a.get("provider", "")
    if not prod or not provider:
        return "", {}
    if provider == "goatcounter" and SAFE_CODE.match(a.get("goatcounter_code", "")):
        code = a["goatcounter_code"]
        endpoint = f"https://{code}.goatcounter.com"
        tag = (f'<script data-goatcounter="{endpoint}/count" async src="https://gc.zgo.at/count.js"></script>')
        return tag, {"script": ["https://gc.zgo.at"], "connect": [endpoint], "img": [endpoint]}
    if provider == "cloudflare" and SAFE_CODE.match(a.get("cloudflare_token", "")):
        token = json.dumps({"token": a["cloudflare_token"]})
        tag = (f"<script defer src=\"https://static.cloudflareinsights.com/beacon.min.js\" "
               f"data-cf-beacon='{html.escape(token, quote=False)}'></script>")
        return tag, {"script": ["https://static.cloudflareinsights.com"],
                     "connect": ["https://cloudflareinsights.com"]}
    log.warning("analytics provider %r is set but its code is missing or invalid; skipping", provider)
    return "", {}


def csp(cfg: dict, extra: dict, prod: bool) -> str:
    form = origin(cfg.get("subscribe", {}).get("form_action", ""))
    parts = [
        "default-src 'none'",
        "script-src " + " ".join(["'self'", *extra.get("script", [])]),
        "style-src 'self'",
        "img-src " + " ".join(["'self'", "data:", *extra.get("img", [])]),
        "font-src 'self'",
        "connect-src " + " ".join(["'self'", *extra.get("connect", [])]),
        "manifest-src 'self'",
        "base-uri 'none'",
        "form-action " + " ".join(["'self'", *([form] if form else [])]),
    ]
    if prod:
        parts.append("upgrade-insecure-requests")
    return "; ".join(parts)


def public_config(cfg: dict) -> dict:
    def link_ok(u: str) -> bool:   # an https link, or a page on this site such as advanced.html#flu
        return is_safe_url(u) or bool(re.fullmatch(r"[a-z0-9_-]+\.html(#[a-z0-9-]+)?", u))
    trackers = [{"name": t["name"], "blurb": t.get("blurb", ""), "status": t.get("status", ""),
                 "url": t["url"] if link_ok(t.get("url", "")) else ""} for t in cfg.get("trackers", [])]
    sub = cfg.get("subscribe", {})
    form = sub.get("form_action", "")
    return {
        "title": cfg["title"], "tagline": cfg["tagline"], "product": cfg["product"], "author": cfg["author"],
        "email": cfg.get("email", "") if re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", cfg.get("email", "")) else "",
        "links": {k: v for k, v in cfg.get("links", {}).items() if is_safe_url(v)},
        "trackers": trackers,
        "subscribe": {"form_action": form if form.startswith("https://") else "",
                      "field": re.sub(r"[^a-z_]", "", sub.get("email_field_name", "email")) or "email"},
    }


KOFI_ICON = ('<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">'
             '<path d="M3 8h14v6a5 5 0 0 1-5 5H8a5 5 0 0 1-5-5V8zm14 1h1.5a2.5 2.5 0 0 1 0 5H17" fill="none" '
             'stroke="currentColor" stroke-width="2"/><path d="M10 11.2c-1-1.1-2.6-.4-2.6.9 0 1.2 1.5 2.2 2.6 3 '
             '1.1-.8 2.6-1.8 2.6-3 0-1.3-1.6-2-2.6-.9z" fill="currentColor"/></svg>')


def parse_books(text: str) -> list[tuple[str, str]]:
    """content/books.md: 'Title — Author' per line; # lines ignored. Sorted by title, ignoring a leading article."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or " — " not in line:
            continue
        title, author = (s.strip() for s in line.split(" — ", 1))
        out.append((title, author))
    return sorted(out, key=lambda ta: re.sub(r"^(?:the|a|an)\s+", "", ta[0].lower()))


def books_html(path: Path | None = None) -> str:
    path = path or CONTENT / "books.md"
    books = parse_books(path.read_text(encoding="utf-8")) if path.exists() else []
    if not books:
        return ""
    esc = html.escape
    items = "".join(f'<li title="{esc(t)}"><span class="book-title">{esc(t.split(":", 1)[0])}</span>'
                    f'<span class="book-author">{esc(a)}</span></li>' for t, a in books)
    return f'<ul class="books scroll-list" tabindex="0" aria-label="Recommended books, scrollable">{items}</ul>'


def trackers_html(cfg: dict) -> str:
    """The Trackers section on the Advanced page: projects that live on their own sites."""
    items = [t for t in public_config(cfg)["trackers"] if t["url"]]
    if not items:
        return ""
    esc = html.escape
    cards = "".join(
        f'<a class="tracker" href="{esc(t["url"])}" rel="noopener noreferrer" target="_blank">'
        f'<span class="tracker-name">{esc(t["name"])} →</span><span>{esc(t["blurb"])}</span>'
        f'<span class="tracker-status">{esc(t["status"])}</span></a>' for t in items)
    return ('<section id="trackers" aria-labelledby="trackers-title">\n'
            '    <div class="kicker" id="trackers-title">Trackers</div>\n'
            f'    <div class="grid3">{cards}</div>\n  </section>')


def footer(cfg: dict) -> str:
    """One footer for every page, built from config/site.json. Root-relative links so it works on 404.html too."""
    pub = public_config(cfg)
    links, email = pub["links"], pub["email"]
    esc = html.escape
    ext = lambda url, text: f'<a href="{esc(url)}" rel="noopener noreferrer" target="_blank">{esc(text)}</a>'
    nav = ['<a href="/methods.html">Methods</a>']
    if email:
        nav.append(f'<a href="mailto:{esc(email)}">Email</a>')
    names = {"bluesky": "Bluesky", "github": "GitHub"}
    nav += [ext(links[k], v) for k, v in names.items() if k in links]
    contact = (f'<p>Contact: <a href="mailto:{esc(email)}">{esc(email)}</a></p>' if email else "")
    kofi = (f'<div class="support"><p>{esc(cfg["title"])} is free and has no ads. If it\'s useful to you, '
            f'you can chip in.</p><a class="kofi" href="{esc(links["kofi"])}" rel="noopener noreferrer" '
            f'target="_blank">{KOFI_ICON} Support on Ko-fi</a></div>' if "kofi" in links else "")
    return ('<footer class="wrap footer" id="contact">\n  <div class="footer-about">\n'
            '    <div class="kicker">About &amp; contact</div>\n'
            f'    <p>Written by {esc(cfg["author"])}. Data from CDC; see <a href="/methods.html">Methods</a>.</p>\n'
            f'    {contact}\n    {kofi}\n'
            f'    <p class="fine">© {now_utc().year} {esc(cfg["author"])}</p>\n  </div>\n'
            f'  <nav class="footer-links" aria-label="Elsewhere">{"".join(nav)}</nav>\n</footer>')


def asset_version() -> str:
    """Short hash of the CSS and JS, added to their URLs so browsers never mix old and new files."""
    h = hashlib.sha256()
    for f in ("assets/css/site.css", "assets/js/app.js", "assets/js/forecasts.js", "assets/js/papers.js"):
        h.update((WEB / f).read_bytes())
    return h.hexdigest()[:10]


def render(template: str, values: dict[str, str]) -> str:
    def sub(m):
        key = m.group(1)
        if key not in values:
            raise KeyError(f"template token {key} has no value")
        return values[key]
    return TOKEN.sub(sub, template)


def build(data_dir: Path = PROCESSED, out: Path = SITE, prod: bool = False) -> Path:
    cfg = load_json(CONFIG / "site.json")
    base = (cfg["base_url"] if prod else cfg["local_url"]).rstrip("/")
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(WEB / "assets", out / "assets")

    (out / "data" / "areas").mkdir(parents=True)
    missing = []
    for name in DATA_FILES:
        src = data_dir / name
        if src.exists():
            shutil.copy2(src, out / "data" / name)
        else:
            missing.append(name)
    for f in sorted((data_dir / "areas").glob("*.json")):
        if re.match(r"^[A-Z]{2,3}\.json$", f.name):
            shutil.copy2(f, out / "data" / "areas" / f.name)
    if missing:
        log.warning("missing data files (site will show empty states): %s", ", ".join(missing))
    write_json(out / "data" / "site.json", public_config(cfg))

    og_rel = "assets/img/og-default.png"
    summary = None
    if (data_dir / "baseline.json").exists():
        summary = load_json(data_dir / "baseline.json")
        cur = summary["current"]
        try:
            png = og_image.render(summary, cfg["title"], out / "og" / "card.png", cfg["tagline"])
            # a content hash in the name, so Bluesky never reuses an older card it has cached
            digest = hashlib.sha256(png.read_bytes()).hexdigest()[:8]
            og_rel = f"og/baseline-{cur['year']}-w{cur['week']:02d}-{digest}.png"
            png.rename(out / og_rel)
        except ImportError:
            log.warning("no Chrome and no matplotlib; using the default social card image")

    tag, extra = analytics(cfg, prod)
    values = {
        "TITLE": html.escape(cfg["title"]), "TAGLINE": html.escape(cfg["tagline"]),
        "PRODUCT": html.escape(cfg["product"]), "DESCRIPTION": html.escape(cfg["description"]),
        "AUTHOR": html.escape(cfg["author"]), "BASE_URL": html.escape(base),
        "OG_IMAGE": html.escape(f"{base}/{og_rel}"), "CSP": html.escape(csp(cfg, extra, prod)),
        "ANALYTICS": tag, "YEAR": str(now_utc().year), "ASSET_V": asset_version(),
        "FOOTER": footer(cfg), "TRACKERS": trackers_html(cfg), "BOOKS": books_html(),
    }
    for page in ("index.html", "advanced.html", "forecasts.html", "respiratory.html", "reading.html", "papers.html", "methods.html", "404.html"):
        text = (WEB / page).read_text(encoding="utf-8")
        (out / page).write_text(render(text, values), encoding="utf-8")

    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n", encoding="utf-8")
    today = dt.date.today().isoformat()
    urls = "".join(f"<url><loc>{xml_escape(base)}/{p}</loc><lastmod>{today}</lastmod></url>" for p in ("", "advanced.html", "reading.html", "methods.html"))
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                     f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n',
                                     encoding="utf-8")
    contact = cfg.get("security_contact", "")
    if contact.startswith(("mailto:", "https://")):
        expires = (now_utc() + dt.timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
        (out / ".well-known").mkdir()
        (out / ".well-known" / "security.txt").write_text(
            f"Contact: {contact}\nExpires: {expires}\nPreferred-Languages: en\nCanonical: {base}/.well-known/security.txt\n",
            encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    if prod and cfg.get("custom_domain"):
        (out / "CNAME").write_text(cfg["custom_domain"].strip() + "\n", encoding="utf-8")
    log.info("site built in %s (%s)", out, "production" if prod else "local")
    return out
