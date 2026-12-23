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

from . import disease_pages, news, og_image, share_cards, stories
from .common import CONFIG, CONTENT, PROCESSED, SITE, WEB, is_safe_url, load_json, mmwr_week_of, now_utc, write_json

log = logging.getLogger(__name__)
DATA_FILES = ["baseline.json", "news.json", "note.json", "flu.json",
              "forecasts.json", "rt.json", "wastewater.json", "h5.json", "vaccines.json", "deaths.json"]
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
        *(["frame-src " + " ".join(extra["frame"])] if extra.get("frame") else []),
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


def trackers_html(cfg: dict) -> str:
    """A Trackers section for projects that live on their own sites. Not on Advanced now: its only tracker, the
    measles map, is embedded on the measles page."""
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


# shown in the write-ups' place until one is published
NOTE_BLOCK = """<aside class="note" aria-label="This week's note">
        <div class="kicker">This week's note</div>
        <div id="note-body"></div>
        <p class="note-byline">{{AUTHOR}}</p>
        <a class="note-more" href="archive.html">Past weeks</a>
      </aside>"""


def home_toc(write_ups: bool) -> str:
    """The home page's section links, under the header. app.js hides a link whose section isn't showing."""
    links = ([("normal", stories.HEADING)] if write_ups else []) + [("daily", "Daily News"), ("offchart", "In focus")]
    return ('<nav class="home-toc" id="home-toc" aria-label="On this page"><div class="wrap">'
            + "".join(f'<a href="#{i}">{label}</a>' for i, label in links) + "</div></nav>")


def footer(cfg: dict) -> str:
    """One footer for every page, built from config/site.json. Root-relative links so it works on 404.html too."""
    pub = public_config(cfg)
    links, email = pub["links"], pub["email"]
    esc = html.escape
    ext = lambda url, text: f'<a href="{esc(url)}" rel="noopener noreferrer" target="_blank">{esc(text)}</a>'
    nav = ['<a href="/about.html">About</a>', '<a href="/disease/">Index</a>', '<a href="/archive.html">Archive</a>', '<a href="/methods.html">Methods</a>', '<a href="/privacy.html">Privacy</a>']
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
            f'    <p>Written by <a href="/about.html">{esc(cfg["author"])}</a>. Data from CDC; see <a href="/methods.html">Methods</a>.</p>\n'
            f'    {contact}\n    {kofi}\n'
            f'    <p class="fine">© {now_utc().year} {esc(cfg["author"])}</p>\n  </div>\n'
            f'  <nav class="footer-links" aria-label="Elsewhere">{"".join(nav)}</nav>\n</footer>')


STATUS_LABEL = {"above": ("Above baseline", "st-above"), "below": ("Below baseline", "st-below"),
                "normal": ("At baseline", ""), "sparse": ("Too few to compare", ""),
                "untracked": ("Too few for a baseline", "")}
STATUS_ORDER = {"above": 0, "below": 1, "normal": 2, "sparse": 3, "untracked": 4}


def week_slug(cur: dict) -> str:
    return f"week-{cur['year']}-{cur['week']:02d}.html"


def fmt_day(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d:%b} {d.day}, {d.year}"


def fmt_ratio(r) -> str:
    return f"{r:.1f}×" if isinstance(r, (int, float)) else "–"


def week_news_html(stories: list[dict]) -> str:
    if not stories:
        return ""
    esc = html.escape
    lis = []
    for s in stories:
        meta = " · ".join(x for x in [", ".join(s.get("pathogens") or []), s.get("location") or "",
                                      s.get("outlet") or "", fmt_day(s["published_at"])] if x)
        lis.append(f'<li><a href="{esc(s["url"])}" rel="noopener">{esc(s["title"])}</a>'
                   f'<span class="week-news-meta">{esc(meta)}</span></li>')
    return ('    <h2>Top news</h2>\n'
            f'    <ol class="week-news">{"".join(lis)}</ol>')


def week_body(snap: dict, note: dict | None, prev: str | None, nxt: str | None, author: str,
              stories: list[dict] | None = None) -> str:
    esc = html.escape
    cur, head = snap["current"], snap["headline"]
    assessable = head["normal"] + head["above"] + head["below"]
    names = {d["id"]: d["name"] for d in snap["diseases"]}
    rows = sorted(snap["results"].items(),
                  key=lambda kv: (STATUS_ORDER.get(kv[1].get("status"), 9), -(kv[1].get("ratio") or 0)))
    trs = []
    for did, r in rows:
        label, cls = STATUS_LABEL.get(r.get("status"), ("Can't compare", ""))
        cur_n = r.get("current")
        mean = r.get("mean")
        # older snapshots count children's flu deaths, which have no disease page
        href = "/advanced/flu/#pediatric" if did == "flu_peds_deaths" else f"/disease/{esc(did)}/"
        trs.append(f'<tr><td><a href="{href}">{esc(names.get(did, did))}</a></td>'
                   f'<td class="num">{"–" if cur_n is None else f"{cur_n:,}"}</td>'
                   f'<td class="num hide-phone">{"–" if mean is None else f"{mean:,.0f}"}</td>'
                   f'<td class="num">{fmt_ratio(r.get("ratio"))}</td>'
                   f'<td class="st {cls}">{esc(label)}</td></tr>')
    yrs = snap.get("baseline_years") or []
    span = f"{yrs[0]}–{yrs[-1]}" if len(yrs) > 1 else (str(yrs[0]) if yrs else "")
    parts = [f'    <h1>Week {cur["week"]}, {cur["year"]}</h1>',
             f'    <p class="week-dek">MMWR week ending {esc(fmt_day(cur["week_ending"]))} · '
             f'{head["above"]} of {assessable} above baseline · {head["below"]} below</p>']
    if note and note.get("paragraphs"):
        parts.append('    <aside class="note"><div class="kicker">This week\'s note</div>'
                     + "".join(f"<p>{esc(t)}</p>" for t in note["paragraphs"])
                     + f'<p class="note-byline">{esc(author)}</p></aside>')
    if trs:
        parts.append('    <h2>United States</h2>')
        parts.append('    <table class="week-table"><thead><tr><th>Disease</th><th class="num">Last 4 wks</th>'
                     f'<th class="num hide-phone">Baseline mean</th><th class="num">Ratio</th><th>Status</th></tr></thead>'
                     f'<tbody>{"".join(trs)}</tbody></table>')
        parts.append(f'    <p>Baseline years {esc(span)}. Counts are CDC NNDSS provisional data as published that week; '
                     'see <a href="/methods.html">Methods</a>.</p>')
    else:
        parts.append('    <p>The full disease table wasn\'t archived for this week, only the headline counts. '
                     'See <a href="/methods.html">Methods</a>.</p>')
    if stories:
        parts.append(week_news_html(stories))
    nav_prev = f'<a href="/{prev}">← Previous week</a>' if prev else "<span></span>"
    nav_next = f'<a href="/{nxt}">Next week →</a>' if nxt else '<a href="/">This week →</a>'
    parts.append(f'    <nav class="week-nav" aria-label="Weeks">{nav_prev}<a href="/archive.html">All weeks</a>{nav_next}</nav>')
    return "\n".join(parts)


def note_for(cur: dict, notes: list[dict], issues: list[dict]) -> dict | None:
    """The note written while this week's data was the newest on the site: an explicit `week:` in the note wins,
    otherwise its date falls on or after this week's publication day and before the next week's."""
    key = f"{cur['year']}-W{cur['week']:02d}"
    tagged = [n for n in notes if n.get("week") == key]
    if tagged:
        return tagged[-1]
    pubs = sorted((i["year"], i["week"], i["published"][:10]) for i in issues if i.get("published"))
    mine = [p for p in pubs if (p[0], p[1]) == (cur["year"], cur["week"])]
    if not mine:
        return None
    start = mine[0][2]
    later = [p[2] for p in pubs if (p[0], p[1]) > (cur["year"], cur["week"])]
    end = later[0] if later else "9999-12-31"
    hits = [n for n in notes if n.get("date") and not n.get("week") and start <= n["date"] < end]
    return hits[-1] if hits else None


# Advanced, one page per disease: /advanced/<id>/, with tabs across the top. advanced.html stays as a stub whose
# script sends old links (advanced.html?flu=TX#flu) to the page that now holds that view.
ADVANCED = [
    ("covid", "COVID-19", "COVID-19 forecast, Rt by state, wastewater levels and adult vaccination coverage.",
     "Sources: CDC COVID-19 Forecast Hub; CDC CFA epidemic trends; CDC NWSS wastewater viral activity levels; "
     "CDC National Immunization Survey."),
    ("flu", "Influenza", "Flu forecasts nationally and by state, Rt, wastewater levels, H5 detections and adult vaccination coverage.",
     "Sources: CDC FluSight; state flu forecast is my own model; CDC CFA epidemic trends; CDC NWSS wastewater viral "
     "activity levels and A(H5) detections; CDC FluView pediatric deaths; USDA APHIS H5N1 detections in wild birds; "
     "CDC National Immunization Survey."),
    ("rsv", "RSV", "RSV forecast, Rt by state and wastewater levels.",
     "Sources: CDC RSV Forecast Hub; CDC CFA epidemic trends; CDC NWSS wastewater viral activity levels."),
]
ADV_SECTIONS = {"covid": ["forecasts", "rt", "wastewater", "vaccines"],
                "flu": ["forecasts", "flu", "pediatric", "rt", "wastewater", "h5", "wildbirds", "vaccines"],
                "rsv": ["forecasts", "rt", "wastewater", "vaccines"]}
# the jump list under the tabs: one link per section this disease's page shows, in page order
ADV_LABELS = {"forecasts": "Forecast", "flu": "By state", "pediatric": "Pediatric deaths", "rt": "Rt", "wastewater": "Wastewater", "h5": "H5 wastewater",
              "wildbirds": "H5 wild birds", "vaccines": "Vaccination"}
# each page's wastewater section names its own virus (the virus picker is hidden there)
ADV_WW = {"covid": ("SARS-CoV-2 in wastewater", "Wastewater"), "flu": ("Influenza A in wastewater", "Flu A wastewater"),
          "rsv": ("RSV in wastewater", "Wastewater")}


def adv_toc(i: str) -> str:
    label = lambda s: ADV_WW[i][1] if s == "wastewater" and i in ADV_WW else ADV_LABELS[s]
    links = "".join(f'<a href="#{s}" data-sec="{s}">{label(s)}</a>' for s in ADV_SECTIONS[i])
    return f'<nav class="adv-toc" aria-label="On this page">{links}</nav>'


# Measles left Advanced: its map and MMR coverage are on the measles page. Old links go there.
ADV_RETIRED = {"measles": ("/disease/measles/", {"measles": "", "vaccines": "#mmr"})}
RELATIVE = re.compile(r'(href|src)="(?!https?:|/|#|mailto:|data:|\{)([^"]+)"')


def build_advanced(out: Path, values: dict, data_dir: Path) -> list[str]:
    template = (WEB / "advanced.html").read_text(encoding="utf-8")
    wb = load_json(data_dir / "wild_birds.json") if (data_dir / "wild_birds.json").exists() else {}
    wild_birds = disease_pages.wild_birds_html(wb)
    fp = load_json(data_dir / "flu_peds.json") if (data_dir / "flu_peds.json").exists() else {}
    flu_peds = disease_pages.flu_peds_html(fp)
    def tabs(cur):
        current = ' aria-current="page"'
        links = "".join(f'<a href="/advanced/{i}/"{current if i == cur else ""}>{html.escape(n)}</a>'
                        for i, n, _, _ in ADVANCED)
        return f'<nav class="adv-tabs" aria-label="Disease">{links}</nav>'
    # link previews: one card per section, a short share page for each, and the page's own preview
    cards = share_cards.cards(data_dir, share_cards.state_paths())
    base = values["BASE_URL"]
    page_og, shots = {}, {}
    for (did, section), card in sorted(cards.items()):
        dname = next(n for i, n, _, _ in ADVANCED if i == did)
        og = share_cards.render(card, dname, section, html.unescape(values["TITLE"]), base, out, f"adv-{did}-{section}")
        if og:
            shots[(did, section)] = og
            if section == "forecasts" or did not in page_og:
                page_og[did] = og
    # every section's share page exists, so a Share link never 404s; without a card it uses the page's preview
    default_og = html.unescape(values["OG_IMAGE"]).removeprefix(base + "/")
    for i, name, desc, _ in ADVANCED:
        for section in ADV_SECTIONS[i]:
            card = cards.get((i, section), {})
            og = shots.get((i, section)) or page_og.get(i) or default_og
            title = card.get("title") or f"{name} {share_cards.SECTION_NAMES[section].lower()}"
            rel = f"advanced/{i}/{section}/"
            (out / rel).mkdir(parents=True, exist_ok=True)
            (out / rel / "index.html").write_text(share_cards.stub_html(
                values, f"/advanced/{i}/#{section}", title, card.get("desc") or desc, og, rel), encoding="utf-8")
    urls = []
    for i, name, desc, sources in ADVANCED:
        page = dict(values, ADV_ID=i, ADV_NAME=html.escape(name), ADV_DESC=html.escape(desc), ADV_URL=f"advanced/{i}/",
                    ADV_TABS=tabs(i), ADV_TOC=adv_toc(i), ADV_SOURCES=html.escape(sources), WILD_BIRDS=wild_birds if i == "flu" else "",
                    FLU_PEDS=flu_peds if i == "flu" else "",
                    **({"OG_IMAGE": html.escape(f"{base}/{page_og[i]}")} if i in page_og else {}))
        text = RELATIVE.sub(lambda m: f'{m.group(1)}="/{m.group(2).removeprefix("./")}"', render(template, page))
        if i in ADV_WW:
            text = text.replace('href="#wastewater">Wastewater viral activity</a>', f'href="#wastewater">{ADV_WW[i][0]}</a>', 1)
        folder = out / "advanced" / i
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(text, encoding="utf-8")
        urls.append(f"advanced/{i}/")
    # the stub: same page, no disease, so its script redirects (keeping ?query#hash) to the right one
    stub = dict(values, ADV_ID="", ADV_NAME="Advanced", ADV_DESC="Forecasts, Rt, wastewater and vaccination coverage.",
                ADV_URL="advanced/covid/", ADV_TABS=tabs(""), ADV_TOC="", ADV_SOURCES="", WILD_BIRDS="", FLU_PEDS="")
    (out / "advanced.html").write_text(render(template, stub), encoding="utf-8")
    for i, (target, sections) in ADV_RETIRED.items():
        for rel, hash_ in [("", "")] + [(f"{s}/", h) for s, h in sections.items()]:
            folder = out / "advanced" / i / rel
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "index.html").write_text(
                f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="color-scheme" content="light dark">'
                f'<link rel="stylesheet" href="/assets/css/stub.css"><meta http-equiv="refresh" content="0; url={target}{hash_}">'
                f'<link rel="canonical" href="{values["BASE_URL"]}{target}"><meta name="robots" content="noindex">'
                f'<title>Moved</title></head><body><p><a href="{target}{hash_}">Moved</a></p></body></html>\n', encoding="utf-8")
    first = ADVANCED[0][0]
    (out / "advanced" / "index.html").write_text(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="color-scheme" content="light dark">'
        f'<link rel="stylesheet" href="/assets/css/stub.css"><meta http-equiv="refresh" content="0; url=/advanced/{first}/">'
        f'<link rel="canonical" href="{values["BASE_URL"]}/advanced/{first}/"><title>Advanced</title></head>'
        f'<body><p><a href="/advanced/{first}/">Advanced</a></p></body></html>\n', encoding="utf-8")
    return urls


def build_weeks(data_dir: Path, out: Path, values: dict[str, str]) -> list[str]:
    """One static page per archived week, plus archive.html listing every published week."""
    template = (WEB / "week.html").read_text(encoding="utf-8")
    notes = load_json(data_dir / "notes.json") if (data_dir / "notes.json").exists() else []
    issues = load_json(data_dir / "issues.json") if (data_dir / "issues.json").exists() else []
    by_week = {(i["year"], i["week"]): {"current": {"year": i["year"], "week": i["week"], "week_ending": i["week_ending"]},
                                        "headline": i["headline"], "results": {}, "diseases": []} for i in issues}
    for f in sorted((data_dir / "weeks").glob("*-W[0-9][0-9].json")):
        snap = load_json(f)
        by_week[(snap["current"]["year"], snap["current"]["week"])] = snap   # a full snapshot beats headline-only
    snaps = [by_week[k] for k in sorted(by_week)]
    # a headline-only week gets a page only when it has a note to show
    snaps = [s for s in snaps if s["results"] or note_for(s["current"], notes, issues)]
    slugs = [week_slug(s["current"]) for s in snaps]
    author = html.unescape(values["AUTHOR"])
    news_cfg = load_json(CONFIG / "news.json")
    for i, snap in enumerate(snaps):
        cur = snap["current"]
        wk_note = note_for(cur, notes, issues)
        wk_news = data_dir / "news_weeks" / f"{cur['year']}-W{cur['week']:02d}.json"
        stories = news.top_week_news(load_json(wk_news), news_cfg) if wk_news.exists() else []
        stories = [x for x in stories if str(x.get("url", "")).startswith("https://")]
        page = dict(values, PAGE_TITLE=f"Week {cur['week']}, {cur['year']}",
                    PAGE_DESC=html.escape(preview_text((wk_note or {}).get("paragraphs") or [])
                                          or f"US infectious disease baseline for MMWR week {cur['week']}, {cur['year']}."),
                    PAGE_URL=slugs[i],
                    PAGE_BODY=week_body(snap, note_for(cur, notes, issues), slugs[i - 1] if i else None,
                                        slugs[i + 1] if i + 1 < len(snaps) else None, author, stories))
        (out / slugs[i]).write_text(render(template, page), encoding="utf-8")

    have = set(slugs)
    items = []
    for iss in sorted(issues, key=lambda x: (x["year"], x["week"]), reverse=True):
        h = iss["headline"]
        label = f"Week {iss['week']}, {iss['year']}"
        slug = week_slug(iss)
        link = f'<a href="/{slug}">{label}</a>' if slug in have else label
        items.append(f'<li><span>{link} · ending {html.escape(fmt_day(iss["week_ending"]))}</span>'
                     f'<span class="archive-counts">{h["above"]} above · {h["below"]} below · {h["normal"]} at baseline</span></li>')
    body = ('    <h1>Archive</h1>\n    <p>Every week of the baseline as it was published.</p>\n'
            f'    <ul class="archive-list">{"".join(items) or "<li>No weeks published yet.</li>"}</ul>')
    page = dict(values, PAGE_TITLE="Archive", PAGE_DESC="Every week of the US infectious disease baseline.",
                PAGE_URL="archive.html", PAGE_BODY=body)
    (out / "archive.html").write_text(render(template, page), encoding="utf-8")
    return slugs


def mmr_share(m: dict, out: Path, values: dict, fallback_og: str) -> None:
    """disease/measles/mmr/: the short page the coverage section's Share button hands out, with its own preview."""
    card = share_cards.mmr_card(m, share_cards.state_paths())
    if not card:
        return
    og = share_cards.render(card, "Measles", "vaccines", html.unescape(values["TITLE"]), values["BASE_URL"], out,
                            "measles-mmr") or fallback_og
    rel = "disease/measles/mmr/"
    (out / rel).mkdir(parents=True, exist_ok=True)
    (out / rel / "index.html").write_text(share_cards.stub_html(values, "/disease/measles/#mmr", card["title"],
                                                                 card["desc"], og, rel), encoding="utf-8")


WW_SECTIONS = {   # disease page -> wastewater detection sections (ww_detect.json key, label, anchor)
    "measles": [("measles", "Measles", "wastewater")],
    "mpox": [("mpox_i", "Mpox clade I", "wastewater-clade-i"), ("mpox_ii", "Mpox clade II", "wastewater-clade-ii")],
}


def ww_sections(did: str, data_dir: Path) -> str:
    path = data_dir / "ww_detect.json"
    if did not in WW_SECTIONS or not path.exists():
        return ""
    ww = load_json(path)
    return "".join(disease_pages.ww_detect_html(ww.get(key), label, share_cards.state_paths(), anchor,
                                                f"/disease/{did}/{anchor}/") for key, label, anchor in WW_SECTIONS[did])


def ww_share(did: str, data_dir: Path, out: Path, values: dict, fallback_og: str) -> None:
    """disease/<id>/<anchor>/: the short pages the wastewater sections' Share buttons hand out."""
    path = data_dir / "ww_detect.json"
    if did not in WW_SECTIONS or not path.exists():
        return
    ww = load_json(path)
    for key, label, anchor in WW_SECTIONS[did]:
        card = share_cards.ww_detect_card(ww.get(key), label, share_cards.state_paths())
        if not card:
            continue
        og = share_cards.render(card, label.split(" clade")[0], "wastewater", html.unescape(values["TITLE"]),
                                values["BASE_URL"], out, f"{did}-{anchor}") or fallback_og
        rel = f"disease/{did}/{anchor}/"
        (out / rel).mkdir(parents=True, exist_ok=True)
        (out / rel / "index.html").write_text(share_cards.stub_html(values, f"/disease/{did}/#{anchor}", card["title"],
                                                                     card["desc"], og, rel), encoding="utf-8")


def with_stories(body: str, did: str, written: list[dict]) -> str:
    """A disease page's body with its write-ups listed above the news (or the reference notes, if it has no news)."""
    block = stories.list_html([s for s in written if did in s["diseases"]])
    for mark in ('<section class="dz-news">', '<section class="dz-ref">'):
        if mark in body:
            return body.replace(mark, block + mark, 1)
    return body + block


def build_stories(written: list[dict], data_dir: Path, out: Path, values: dict[str, str], cfg: dict, base: str) -> list[str]:
    """normal/<slug>/ for each write-up and normal/ with all of them. No write-ups, no pages."""
    if not written:
        return []
    history = load_json(data_dir / "news_history.json") if (data_dir / "news_history.json").exists() else {}
    pool = {i["id"]: i for kept in history.values() for i in kept}
    items = sorted(pool.values(), key=lambda i: i.get("published_at") or "", reverse=True)
    template = (WEB / "disease.html").read_text(encoding="utf-8")
    pages = ["normal/"]
    for s in written:
        names, meta = {}, {}
        for did in s["diseases"]:
            page = out / "disease" / did / "index.html"
            if SAFE_CODE.match(did) and page.exists():
                m = re.search(r"<h1>(.*?)</h1>", page.read_text(encoding="utf-8"))
                names[did] = html.unescape(m.group(1)) if m else did
        if s["diseases"] and SAFE_CODE.match(s["diseases"][0]):
            meta = disease_pages.load_reference(s["diseases"][0])["meta"]
        rel = f"normal/{s['slug']}/"
        (out / rel).mkdir(parents=True)
        og_rel = "assets/img/og-default.png"
        card = og_image.story_card_html(cfg["title"], cfg["base_url"], stories.HEADING, s, stories.first_sentence(s))
        png = og_image.screenshot(card, out / "og" / f"normal-{s['slug']}.png", 1200, 630)
        if png:
            digest = hashlib.sha256(png.read_bytes()).hexdigest()[:8]
            og_rel = f"og/normal-{s['slug']}-{digest}.png"
            png.rename(out / og_rel)
        page = dict(values, PAGE_TITLE=html.escape(f"{s['title']}: is this normal?"), PAGE_URL=rel,
                    PAGE_DESC=html.escape(f"{s['answer']}. {stories.first_sentence(s)}"),
                    OG_IMAGE=html.escape(f"{base}/{og_rel}"), PAGE_BODY=stories.body(s, names, items, meta))
        (out / rel / "index.html").write_text(render(template, page), encoding="utf-8")
        pages.append(rel)
    page = dict(values, PAGE_TITLE=stories.HEADING, PAGE_URL="normal/",
                PAGE_DESC=html.escape(f"{written[0]['title']}: {written[0]['answer']}"), PAGE_BODY=stories.index_body(written))
    (out / "normal" / "index.html").write_text(render(template, page), encoding="utf-8")
    return pages


def build_diseases(data_dir: Path, out: Path, values: dict[str, str], cfg: dict, base: str,
                   written: list[dict] | None = None) -> list[str]:
    """disease/<id>/ for every baseline and watchlist disease, each with its own link-preview image, plus
    disease/index.html."""
    if not (data_dir / "baseline.json").exists():
        return []
    summary = with_current_flags(load_json(data_dir / "baseline.json"))
    areas = {}
    for f in sorted((data_dir / "areas").glob("*.json")):
        if re.match(r"^[A-Z]{2,3}\.json$", f.name):
            a = load_json(f)
            areas[a["area"]] = a
    if "US" not in areas:
        return []
    news = load_json(data_dir / "news.json") if (data_dir / "news.json").exists() else []
    # today's list plus each disease's kept history, newest first, so a page keeps its news after the
    # stories leave the 60-story list
    history = load_json(data_dir / "news_history.json") if (data_dir / "news_history.json").exists() else {}
    pool = {i["id"]: i for stories in history.values() for i in stories}
    pool.update({i["id"]: i for i in news})
    news = sorted(pool.values(), key=lambda i: i.get("published_at") or "", reverse=True)
    covered: set[str] = set()   # news pathogen labels some page already shows
    template = (WEB / "disease.html").read_text(encoding="utf-8")
    cur = summary["current"]
    us = areas["US"]
    pages, entries, latest = [], [], {}
    items = [(d, None) for d in summary["diseases"] if d["id"] in us["results"] and d["id"] in us["season"]]
    baseline_ids = {d["id"] for d, _ in items}
    items += [(None, w) for w in summary.get("watchlist", []) if w["id"] not in baseline_ids]   # one page per disease
    other_ids = {w["id"] for w in summary.get("other", [])} - baseline_ids - {w["id"] for _, w in items if w}
    items += [(None, w) for w in summary.get("other", []) if w["id"] in other_ids]
    news_tags = {o["id"]: o.get("news") for o in load_json(CONFIG / "baseline.json").get("other", [])}
    for d, w in items:
        did, name = (d or w)["id"], (d or w)["name"]
        if not SAFE_CODE.match(did):
            continue
        ref = disease_pages.load_reference(did)
        name = ref["meta"].get("name") or name
        if not ref["meta"].get("news") and news_tags.get(did):   # news pathogen tags from config, for "other" pages
            ref["meta"]["news"] = news_tags[did]
        covered |= set(ref["meta"].get("news") or [name])
        r = us["results"].get(did) if d else None
        if d:
            body = disease_pages.baseline_body(dict(d, name=name), summary, areas, ref, news, ww_sections(did, data_dir))
            label, cls = disease_pages.STATUS.get(r.get("status"), ("Can't compare", ""))
            line = f"{label} · {r['ratio']:.1f}×" if r.get("ratio") else label
            card = og_image.disease_card_html(cfg["title"], cfg["base_url"], name, line, r.get("status", ""),
                                              season=us["season"][did])
        else:
            extra = ""
            if did == "measles" and (data_dir / "vaccines.json").exists():
                extra = disease_pages.mmr_html(load_json(data_dir / "vaccines.json").get("measles"), share_cards.state_paths())
            extra += ww_sections(did, data_dir)
            dz_deaths = None
            if did == "measles" and (data_dir / "measles_deaths.json").exists() and (data_dir / "deaths.json").exists():
                m = load_json(data_dir / "deaths.json").get("measles") or {}
                rec = load_json(data_dir / "measles_deaths.json").get(str(cur["year"]))
                if rec is not None and m.get("year") == cur["year"]:
                    weekly = disease_pages.deaths_weekly(rec, len(w.get("weekly") or []) or 52)
                    wy, wk = mmwr_week_of(now_utc().date())
                    now_week = wk if wy == cur["year"] else len(weekly)   # the 4 weeks up to this week, as reported
                    dz_deaths = {"weekly": weekly, "total": m["deaths"], "unplaced": int(rec.get("unplaced", 0)),
                                 "last4": sum(weekly[max(now_week - 4, 0):now_week]), "source": m.get("source", "CDC")}
            body = disease_pages.watch_body(dict(w, name=name), summary, ref, news, extra, deaths=dz_deaths)
            label, cls = f"{w.get('ytd') or 0:,} this year", ""
            line = f"{w.get('ytd') or 0:,} US cases in {cur['year']} · {w.get('prev_ytd') or 0:,} by now last year"
            card = og_image.disease_card_html(cfg["title"], cfg["base_url"], name, line, "", weekly=w.get("weekly") or [])
        folder = out / "disease" / did
        folder.mkdir(parents=True, exist_ok=True)
        og_rel = "assets/img/og-default.png"
        png = og_image.screenshot(card, out / "og" / f"{did}.png", 1200, 630)
        if png:
            digest = hashlib.sha256(png.read_bytes()).hexdigest()[:8]
            og_rel = f"og/{did}-{cur['year']}-w{cur['week']:02d}-{digest}.png"
            png.rename(out / og_rel)
        hits = [h for h in disease_pages.news_for(ref["meta"], name, news) if str(h.get("url", "")).startswith("https://")]
        if hits:
            latest[did] = [{"title": h.get("title", ""), "url": h["url"], "outlet": h.get("outlet") or h.get("domain", ""),
                            "date": (h.get("published_at") or "")[:10], "location": h.get("location") or "",
                            "us": "us" in (h.get("score_reasons") or [])} for h in hits[:6]]
        rel = f"disease/{did}/"
        page = dict(values, PAGE_TITLE=html.escape(name), PAGE_URL=rel,
                    PAGE_DESC=html.escape(disease_pages.description(name, r, w, cur)),
                    OG_IMAGE=html.escape(f"{base}/{og_rel}"), PAGE_BODY=with_stories(body, did, written or []))
        (folder / "index.html").write_text(render(template, page), encoding="utf-8")
        if did == "measles" and (data_dir / "vaccines.json").exists():
            mmr_share(load_json(data_dir / "vaccines.json").get("measles"), out, values, og_rel)
        ww_share(did, data_dir, out, values, og_rel)
        pages.append(rel)
        entries.append((name, did, label, cls, "baseline" if d else "other" if did in other_ids else "watch"))
    # COVID-19, flu and RSV, from the respiratory data
    hubs = load_json(data_dir / "forecasts.json") if (data_dir / "forecasts.json").exists() else {}
    seasons = load_json(data_dir / "resp_seasons.json") if (data_dir / "resp_seasons.json").exists() else None
    for v in disease_pages.RESP_PAGES:
        info = disease_pages.resp_summary(v, hubs)
        if not info:
            continue
        did = v["id"]
        ref = disease_pages.load_reference(did)
        covered |= set(ref["meta"].get("news") or [v["name"]])
        body = disease_pages.resp_body(v, info, ref, news,
                                       deaths=v["id"] in ("covid", "flu") and (data_dir / "resp_deaths.json").exists(),
                                       seasons=seasons)
        line = f"{round(info['last']):,} hospital admissions, week ending {disease_pages.fmt_day(info['last_date'])}"
        if info["change"] is not None:
            line += f" · {disease_pages.resp_label(info).lower()}"
        card = og_image.disease_card_html(cfg["title"], cfg["base_url"], v["name"], line, "", weekly=info["weekly"])
        folder = out / "disease" / did
        folder.mkdir(parents=True, exist_ok=True)
        og_rel = "assets/img/og-default.png"
        png = og_image.screenshot(card, out / "og" / f"{did}.png", 1200, 630)
        if png:
            digest = hashlib.sha256(png.read_bytes()).hexdigest()[:8]
            og_rel = f"og/{did}-{info['last_date']}-{digest}.png"
            png.rename(out / og_rel)
        rel = f"disease/{did}/"
        desc = f"{v['name']} in the US: {line}. Weekly hospital admissions by state, symptoms and how it spreads."
        page = dict(values, PAGE_TITLE=html.escape(v["name"]), PAGE_URL=rel, PAGE_DESC=html.escape(desc),
                    OG_IMAGE=html.escape(f"{base}/{og_rel}"), PAGE_BODY=with_stories(body, did, written or []))
        (folder / "index.html").write_text(render(template, page), encoding="utf-8")
        pages.append(rel)
        entries.append((v["name"], did, disease_pages.resp_label(info), "st-above" if (info["change"] or 0) > 10 else "", "resp"))
    # every other disease the news pipeline tracks: a news-only page (its kept news and a reference note)
    taken = {e[1] for e in entries}
    for label in sorted(set(load_json(CONFIG / "news.json")["pathogens"].values()) - covered):
        did = disease_pages.news_only_id(label)
        if not SAFE_CODE.match(did) or did in taken:
            continue
        ref = disease_pages.load_reference(did)
        ref["meta"].setdefault("news", [label])
        if not ref["meta"]["news"]:
            ref["meta"]["news"] = [label]
        name = ref["meta"].get("name") or disease_pages.NEWS_ONLY_NAMES.get(label, label)
        hits = disease_pages.news_for(ref["meta"], name, news, n=15)
        folder = out / "disease" / did
        folder.mkdir(parents=True, exist_ok=True)
        rel = f"disease/{did}/"
        desc = f"{name}: the latest news{', symptoms and how it spreads' if ref['sections'] else ''}."
        page = dict(values, PAGE_TITLE=html.escape(name), PAGE_URL=rel, PAGE_DESC=html.escape(desc),
                    OG_IMAGE=html.escape(f"{base}/assets/img/og-default.png"),
                    PAGE_BODY=with_stories(disease_pages.news_only_body(name, ref, news), did, written or []))
        (folder / "index.html").write_text(render(template, page), encoding="utf-8")
        pages.append(rel)
        newest = (hits[0].get("published_at") or "")[:10] if hits else ""
        try:
            d0 = dt.date.fromisoformat(newest)
            label_txt = f"latest {d0:%b} {d0.day}" + ("" if d0.year == cur["year"] else f", {d0.year}")
        except ValueError:
            label_txt = "no stories yet"
        entries.append((name, did, label_txt, "", "news"))
    # newest matched headlines per disease, for the In focus cards on the home page
    (out / "data" / "disease_news.json").write_text(json.dumps(latest, separators=(",", ":")), encoding="utf-8")
    page = dict(values, PAGE_TITLE="Disease index", PAGE_URL="disease/",
                PAGE_DESC=html.escape(f"Every disease {cfg['title']} tracks, with this week's US numbers, news and reference notes."),
                PAGE_BODY=disease_pages.index_body(entries))
    (out / "disease" / "index.html").write_text(render(template, page), encoding="utf-8")
    return ["disease/", *pages]


def build_csv(data_dir: Path, out: Path) -> None:
    """data/csv/<area>.csv: each disease's weekly series (3-week averages) and this week's status, long format."""
    import csv
    folder = out / "data" / "csv"
    folder.mkdir(parents=True, exist_ok=True)
    for f in sorted((data_dir / "areas").glob("*.json")):
        if not re.match(r"^[A-Z]{2,3}\.json$", f.name):
            continue
        area = load_json(f)
        with open(folder / f"{area['area']}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["area", "disease", "mmwr_week", "this_year_3wk_avg", "baseline_low", "baseline_median",
                        "baseline_high", "status_this_week", "ratio_this_week"])
            for did, season in area["season"].items():
                r = area["results"].get(did, {})
                for i, v in enumerate(season.get("this_year", [])):
                    pick = lambda k: season.get(k, [None] * (i + 1))[i] if i < len(season.get(k, [])) else None  # noqa: E731
                    w.writerow([area["area"], did, i + 1, v, pick("band_lo"), pick("median"), pick("band_hi"),
                                r.get("status", ""), r.get("ratio", "")])


def asset_version() -> str:
    """Short hash of the CSS and JS, added to their URLs so browsers never mix old and new files."""
    h = hashlib.sha256()
    for f in ("assets/css/site.css", "assets/js/app.js", "assets/js/forecasts.js", "assets/js/disease.js"):
        h.update((WEB / f).read_bytes())
    return h.hexdigest()[:10]


def render(template: str, values: dict[str, str]) -> str:
    def sub(m):
        key = m.group(1)
        if key not in values:
            raise KeyError(f"template token {key} has no value")
        return values[key]
    return TOKEN.sub(sub, template)


def preview_text(paragraphs: list[str], limit: int = 200) -> str:
    """The note's first sentence for a link preview. Bluesky and most apps show about two lines of the
    description, so one sentence reads complete where two would be cut off. A first sentence too long to
    fit is cut at a word, with an ellipsis."""
    text = " ".join(" ".join(p.split()) for p in paragraphs).strip()
    if not text:
        return ""
    first = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
    if len(first) <= limit:
        return first
    return first[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def with_current_flags(summary: dict) -> dict:
    """Watchlist flags (high_consequence, late_weekly) come from config/baseline.json at build time, so a config
    change shows on the next deploy instead of waiting for CDC's next data release."""
    flags = {w["id"]: w for w in load_json(CONFIG / "baseline.json").get("watchlist", [])}
    for w in summary.get("watchlist", []):
        c = flags.get(w["id"])
        if c:
            w["high_consequence"] = bool(c.get("high_consequence"))
            w["late_weekly"] = bool(c.get("late_weekly"))
    return summary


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
        if src.exists() and name == "baseline.json":
            write_json(out / "data" / name, with_current_flags(load_json(src)))
        elif src.exists():
            shutil.copy2(src, out / "data" / name)
        else:
            missing.append(name)
    for name in ("forecasts_states.json", "resp_deaths.json", "resp_seasons.json"):   # loaded only on demand; fine if absent
        if (data_dir / name).exists():
            shutil.copy2(data_dir / name, out / "data" / name)
    for f in sorted((data_dir / "areas").glob("*.json")):
        if re.match(r"^[A-Z]{2,3}\.json$", f.name):
            shutil.copy2(f, out / "data" / "areas" / f.name)
    if missing:
        log.warning("missing data files (site will show empty states): %s", ", ".join(missing))
    write_json(out / "data" / "site.json", public_config(cfg))

    # brand images with the real fonts; the committed copies are only a fallback for builds without Chrome
    made = og_image.render_brand(out / "assets" / "img", cfg["title"], cfg["tagline"], cfg["base_url"])
    if not made:
        log.warning("no Chrome; keeping the committed brand images")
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
    extra = dict(extra, frame=disease_pages.map_origins())
    note = load_json(data_dir / "note.json") if (data_dir / "note.json").exists() else {}
    values = {
        "NOTE_PREVIEW": html.escape(preview_text(note.get("paragraphs") or []) or cfg["tagline"]),
        "TITLE": html.escape(cfg["title"]), "TAGLINE": html.escape(cfg["tagline"]),
        "PRODUCT": html.escape(cfg["product"]), "DESCRIPTION": html.escape(cfg["description"]),
        "AUTHOR": html.escape(cfg["author"]), "BASE_URL": html.escape(base),
        "OG_IMAGE": html.escape(f"{base}/{og_rel}"), "CSP": html.escape(csp(cfg, extra, prod)),
        "ANALYTICS": tag, "YEAR": str(now_utc().year), "ASSET_V": asset_version(),
        "FOOTER": footer(cfg), "TRACKERS": trackers_html(cfg),
    }
    written = stories.load(drafts=not prod)   # drafts show in local builds only
    values["TOP_BLOCK"] = stories.home_html(written, cfg["author"]) or render(NOTE_BLOCK, values)
    values["HOME_TOC"] = home_toc(bool(written))
    if written:
        values["NOTE_PREVIEW"] = html.escape(f"{written[0]['title']}. {stories.HEADING} {written[0]['answer']}")
    adv = build_advanced(out, values, data_dir)
    for page in ("index.html", "forecasts.html", "respiratory.html", "reading.html", "papers.html", "methods.html", "about.html", "privacy.html", "404.html"):
        text = (WEB / page).read_text(encoding="utf-8")
        (out / page).write_text(render(text, values), encoding="utf-8")

    (out / "news").mkdir()
    (out / "news" / "index.html").write_text(render((WEB / "news.html").read_text(encoding="utf-8"), values), encoding="utf-8")
    (out / "baseline").mkdir()
    (out / "baseline" / "index.html").write_text(render((WEB / "baseline.html").read_text(encoding="utf-8"), values), encoding="utf-8")

    week_pages = build_weeks(data_dir, out, values)
    disease_urls = build_diseases(data_dir, out, values, cfg, base, written)
    story_urls = build_stories(written, data_dir, out, values, cfg, base)
    build_csv(data_dir, out)

    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n", encoding="utf-8")
    today = dt.date.today().isoformat()
    urls = "".join(f"<url><loc>{xml_escape(base)}/{p}</loc><lastmod>{today}</lastmod></url>" for p in ("", "news/", "baseline/", *adv, "methods.html", "about.html", "archive.html", *story_urls, *disease_urls, *week_pages))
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
