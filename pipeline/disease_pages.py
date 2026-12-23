"""One page per disease at disease/<id>/: this year against its baseline, where it's running high, recent news,
and reference notes (what it is, symptoms, spread, case definition) written by hand in content/diseases/<id>.md.
Also disease/index.html, an A–Z list."""
from __future__ import annotations

import datetime as dt
import html
import json
import math
import re
from pathlib import Path

from .common import CONTENT, load_json
from .resp import FIPS_POSTAL, STATE_NAMES

REF_DIR = CONTENT / "diseases"
esc = html.escape
STATUS = {"above": ("Above baseline", "st-above"), "below": ("Below baseline", "st-below"),
          "normal": ("At baseline", ""), "sparse": ("Too few to compare", ""),
          "untracked": ("Too few for a baseline", ""),
          "no_history": ("No baseline", ""), "incomplete": ("Data missing", "")}
MONTHS = [(0, "Jan"), (3, "Apr"), (6, "Jul"), (9, "Oct")]


# ---- reference notes ----------------------------------------------------------

def parse_reference(text: str) -> dict:
    """content/diseases/<id>.md: `key: value` lines, a blank line, then `## Heading` sections of paragraphs and
    `- ` bullets. Inline markdown is limited to *italics*."""
    meta, sections = {}, []
    lines = text.splitlines()
    i = 0
    while i < len(lines) and lines[i].strip() and not lines[i].startswith("#"):
        key, _, value = lines[i].partition(":")
        meta[key.strip().lower()] = value.strip()
        i += 1
    current = None
    for raw in lines[i:]:
        line = raw.rstrip()
        if line.startswith("## "):
            current = {"title": line[3:].strip(), "blocks": []}
            sections.append(current)
        elif line.startswith("# ") or not line.strip() or current is None:
            if current is not None and current["blocks"] and current["blocks"][-1][0] == "p":
                current["blocks"].append(("break", ""))
            continue
        elif line.lstrip().startswith("- "):
            if not current["blocks"] or current["blocks"][-1][0] != "ul":
                current["blocks"].append(("ul", []))
            current["blocks"][-1][1].append(line.lstrip()[2:].strip())
        else:
            if current["blocks"] and current["blocks"][-1][0] == "p":
                current["blocks"][-1] = ("p", current["blocks"][-1][1] + " " + line.strip())
            else:
                current["blocks"].append(("p", line.strip()))
    for s in sections:
        s["blocks"] = [b for b in s["blocks"] if b[0] != "break"]
    meta["news"] = [t.strip() for t in meta.get("news", "").split(",") if t.strip()]
    return {"meta": meta, "sections": sections}


def inline(text: str) -> str:
    return re.sub(r"\*([^*]+)\*", r"<em>\1</em>", esc(text))


def links(text: str) -> str:
    """Escaped text with [label](https://...) turned into links that open in a new tab."""
    out, last = [], 0
    for m in re.finditer(r"\[([^\]]+)\]\((https://[^\s()<>\"']+)\)", text):
        out.append(esc(text[last:m.start()]))
        out.append(f'<a href="{esc(m.group(2))}" rel="noopener noreferrer" target="_blank">{esc(m.group(1))}</a>')
        last = m.end()
    out.append(esc(text[last:]))
    return "".join(out)


def load_reference(did: str) -> dict:
    f = REF_DIR / f"{did}.md"
    return parse_reference(f.read_text(encoding="utf-8")) if f.exists() else {"meta": {"news": []}, "sections": []}


def map_url(meta: dict) -> str:
    """The `map:` setting, if it is an https link."""
    u = meta.get("map", "")
    return u if re.fullmatch(r"""https://[A-Za-z0-9.-]+(/[^\s"'<>]*)?""", u) else ""


def map_origins() -> list:
    """Origins of every `map:` link, for the pages' frame-src."""
    out = set()
    for f in sorted(REF_DIR.glob("*.md")):
        u = map_url(parse_reference(f.read_text(encoding="utf-8"))["meta"])
        if u:
            out.add("/".join(u.split("/")[:3]))
    return sorted(out)


def map_html(ref: dict, name: str) -> str:
    u = map_url(ref["meta"])
    if not u:
        return ""
    meta_hint = ref["meta"].get("map_hint", "")
    hint = f'<p class="dz-hint">{esc(meta_hint)}</p>' if meta_hint else ""
    source = ref["meta"].get("map_source", "")
    source = f'<p class="dz-sources">Data: {links(source)}</p>' if source else ""
    return (f'<section class="dz-map"><h2>Map</h2>{hint}'
            f'<iframe src="{esc(u)}" title="{esc(name)} map" loading="lazy" referrerpolicy="no-referrer" '
            f'sandbox="allow-scripts allow-same-origin allow-popups"></iframe>'
            f'{source}<p class="dz-sources"><a href="{esc(u)}" rel="noopener noreferrer" target="_blank">Open full map</a></p></section>')


def reference_html(ref: dict) -> str:
    out = []
    for s in ref["sections"]:
        body = "".join(f"<p>{inline(b[1])}</p>" if b[0] == "p" else
                       "<ul>" + "".join(f"<li>{inline(x)}</li>" for x in b[1]) + "</ul>" for b in s["blocks"])
        out.append(f'<section class="dz-ref"><h2>{esc(s["title"])}</h2>{body}</section>')
    links = []
    meta = ref["meta"]
    if meta.get("cdc", "").startswith("https://"):
        links.append(f'<a href="{esc(meta["cdc"])}" rel="noopener noreferrer" target="_blank">CDC disease page</a>')
    if meta.get("case_definition", "").startswith("https://"):
        links.append(f'<a href="{esc(meta["case_definition"])}" rel="noopener noreferrer" target="_blank">'
                     'CDC case definition</a>')
    if links:
        out.append(f'<p class="dz-sources">Sources: {" · ".join(links)}</p>')
    return "\n".join(out)


# ---- charts -------------------------------------------------------------------

def _path(values, x, y) -> str:
    d, pen = [], False
    for i, v in enumerate(values):
        if v is None:
            pen = False
            continue
        d.append(("L" if pen else "M") + f"{x(i):.1f},{y(v):.1f}")
        pen = True
    return " ".join(d)


def _band(lo, hi, x, y) -> str:
    d, run = [], []
    def flush():
        if len(run) > 1:
            d.append("M" + " L".join(f"{x(i):.1f},{y(hi[i]):.1f}" for i in run) + " L"
                     + " L".join(f"{x(i):.1f},{y(lo[i]):.1f}" for i in reversed(run)) + " Z")
        run.clear()
    for i, v in enumerate(lo):
        if v is None or hi[i] is None:
            flush()
        else:
            run.append(i)
    flush()
    return " ".join(d)


def nice_max(v: float) -> float:
    if v <= 0:
        return 1
    mag = 10 ** math.floor(math.log10(v))
    for step in (1, 2, 2.5, 5, 10):
        if step * mag >= v:
            return step * mag
    return 10 * mag


CHART_W, CHART_H = 720, 250


def tick(t: float) -> str:
    """Axis labels kept short enough for a phone: 1500 becomes 1.5k."""
    return f"{t / 1000:g}k" if t >= 1000 else f"{t:g}"   # plot area; the SVG adds room for labels


def season_svg(season: dict, status: str) -> str:
    """This year (3-week average) against the baseline band and median, drawn like the home page panels but with
    a y-axis and months. Classes, not inline colors, so it follows dark mode."""
    vals = [v for v in season["band_hi"] + season["this_year"] if v is not None]
    top = nice_max(max(vals or [1]) * 1.05)
    n = len(season["band_hi"])
    left, w, h = 56, CHART_W, CHART_H
    x = lambda i: left + i * w / max(n - 1, 1)
    y = lambda v: 16 + h - v / top * h
    grid = "".join(f'<line class="dz-grid" x1="{left}" x2="{left + w}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text class="dz-tick" x="{left - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{tick(t)}</text>'
                   for t in (0, top / 2, top))
    months = "".join(f'<text class="dz-tick" x="{x(round(m * n / 12)):.1f}" y="{h + 40}">{lab}</text>'
                     for m, lab in MONTHS)
    line_cls = {"above": "dz-line up", "below": "dz-line down"}.get(status, "dz-line")
    return (f'<svg class="dz-chart" viewBox="0 0 {left + w + 8} {h + 50}" role="img" aria-label="Weekly cases this year '
            f'against the baseline range">{grid}'
            f'<path class="dz-band" d="{_band(season["band_lo"], season["band_hi"], x, y)}"/>'
            f'<path class="dz-med" d="{_path(season["median"], x, y)}"/>'
            f'<path class="{line_cls}" d="{_path(season["this_year"], x, y)}"/>{months}</svg>')


def bars_svg(weekly: list) -> str:
    """Weekly counts this year, for watchlist diseases (too rare for a baseline)."""
    n = len(weekly)
    top = nice_max(max([v for v in weekly if v] or [1]))
    left, w, h = 56, CHART_W, 200
    bw = w / n
    y = lambda v: 16 + h - v / top * h
    bars = "".join(f'<rect class="dz-bar" x="{left + i * bw + 1:.1f}" y="{y(v):.1f}" width="{bw - 2:.1f}" '
                   f'height="{16 + h - y(v):.1f}"/>' for i, v in enumerate(weekly) if v)
    grid = "".join(f'<line class="dz-grid" x1="{left}" x2="{left + w}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text class="dz-tick" x="{left - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{tick(t)}</text>'
                   for t in (0, top))
    months = "".join(f'<text class="dz-tick" x="{left + round(m * n / 12) * bw:.1f}" y="{h + 40}">{lab}</text>'
                     for m, lab in MONTHS)
    return (f'<svg class="dz-chart" viewBox="0 0 {left + w + 8} {h + 50}" role="img" aria-label="Weekly cases this year">'
            f'{grid}{bars}{months}</svg>')


# ---- news ---------------------------------------------------------------------

def news_for(meta: dict, name: str, news: list, n: int = 8) -> list:
    labels = set(meta.get("news") or [name])
    words = [w.strip().lower() for w in meta.get("news_words", "").split(",") if w.strip()]
    hits = []
    for item in news or []:
        title = item.get("title", "").lower()
        if labels & set(item.get("pathogens") or []) or any(re.search(rf"\b{re.escape(w)}", title) for w in words):
            hits.append(item)
    return hits[:n]


NEWS_SHOWN = 15     # stories shown on a disease page; the rest of the kept month opens under "More news"
NEWS_ALL = 200


def news_html(items: list, shown: int = NEWS_SHOWN) -> str:
    if not items:
        return ""
    rows = []
    for it in items:
        when = it.get("published_at", "")[:10]
        try:
            d = dt.date.fromisoformat(when)
            when = f"{d:%b} {d.day}" if d.year == dt.date.today().year else f"{d:%b} {d.day}, {d.year}"
        except ValueError:
            pass
        url = it.get("url", "")
        if not url.startswith("https://"):
            continue
        rows.append(f'<li><a href="{esc(url)}" rel="noopener noreferrer" target="_blank">{esc(it.get("title", ""))}</a>'
                    f'<span class="dz-src">{esc(it.get("outlet") or it.get("domain", ""))} · {esc(when)}</span></li>')
    if not rows:
        return ""
    more = ""
    if len(rows) > shown:
        more = (f'<details class="dz-more"><summary>More news ({len(rows) - shown})</summary>'
                f'<ul class="dz-news-list">{"".join(rows[shown:])}</ul></details>')
    return (f'<section class="dz-news"><h2>In the news</h2><ul class="dz-news-list">{"".join(rows[:shown])}</ul>'
            f'{more}</section>')


# ---- pages --------------------------------------------------------------------

# the picked week's numbers, filled in by disease.js under each interactive chart
TIP = '<p class="dz-tip" id="dz-tip" aria-live="polite"></p>'


def fmt(n) -> str:
    return "–" if n is None else f"{n:,.0f}"


def stat(label: str, value: str, cls: str = "", sid: str = "") -> str:
    ident = f' id="{sid}"' if sid else ""
    return (f'<div class="dz-stat"><span class="dz-stat-k">{esc(label)}</span>'
            f'<span class="dz-stat-v {cls}"{ident}>{value}</span></div>')


def share_btn(url: str = "", title: str = "") -> str:
    """A Share button. With a url it shares that chart's own short page, which carries the chart's preview; without
    one it shares the page as it stands (with the picked state)."""
    u = f' data-share-url="{esc(url)}"' if url else ""
    t = f' data-share-title="{esc(title)}"' if title else ""
    return f'<button type="button" class="linkish share"{u}{t}>Share</button>'


def where_html(did: str, areas: dict) -> str:
    """States running above or below their own baseline this week."""
    up, down = [], []
    for code, a in areas.items():
        if code == "US":
            continue
        r = a["results"].get(did) or {}
        if r.get("status") == "above":
            up.append((r.get("ratio") or 0, a["name"], code))
        elif r.get("status") == "below":
            down.append((r.get("ratio") or 0, a["name"], code))
    if not up and not down:
        return ""
    row = lambda xs, cls: " · ".join(f'<a href="?area={esc(c)}">{esc(n)}</a> <span class="{cls}">{r:.1f}×</span>' for r, n, c in xs)
    parts = []
    if up:
        parts.append(f'<p><span class="dz-where-k">Above</span> {row(sorted(up, reverse=True), "st-above")}</p>')
    if down:
        parts.append(f'<p><span class="dz-where-k">Below</span> {row(sorted(down), "st-below")}</p>')
    return f'<section class="dz-where"><h2>By state</h2>{"".join(parts)}</section>'


def baseline_body(d: dict, summary: dict, areas: dict, ref: dict, news: list, extra: str = "") -> str:
    did = d["id"]
    us = areas["US"]
    r, season = us["results"][did], us["season"][did]
    label, cls = STATUS.get(r.get("status"), ("Can't compare", ""))
    cur = summary["current"]
    yrs = summary["baseline_years"]
    ratio = f'{r["ratio"]:.1f}×' if r.get("ratio") else "–"
    options = "".join(f'<option value="{esc(a["id"])}">{esc(a["name"])}</option>' for a in summary["areas"])
    return f"""    <p class="dz-crumb"><a href="/baseline/">Baseline</a> / <a href="/disease/">Index</a></p>
    <h1>{esc(d["name"])}</h1>
    <p class="week-dek">MMWR week {cur["week"]}, {cur["year"]} · <span class="{cls}" id="dz-status">{esc(label)}</span></p>
    <div class="dz-panel" id="dz" data-disease="{esc(did)}" data-week="{cur["year"]}-{cur["week"]}" data-status="{esc(r.get("status") or "")}" data-season="{esc(json.dumps(season, separators=(",", ":")))}">
      <div class="dz-panel-head">
        <label class="dz-pick"><span class="visually-hidden">Area</span><select id="dz-area">{options}</select></label>
        <span class="dz-legend"><b><span class="lg-line"></span>{cur["year"]}, 3-week average</b> <b><span class="lg-band"></span>{yrs[0]}–{yrs[-1]} range</b> <b><span class="lg-med"></span>median</b></span>
        {share_btn()}
      </div>
      <div id="dz-chart">{season_svg(season, r.get("status"))}</div>
      {TIP}
      <div class="dz-stats">{stat("Last 4 weeks", fmt(r.get("current")), sid="dz-last4")}{stat("Usual for these weeks", fmt(r.get("mean")), sid="dz-mean")}{stat("Ratio", ratio, cls, sid="dz-ratio")}</div>
    </div>
    {where_html(did, areas)}
    {map_html(ref, d["name"])}
    {extra}
    {news_html(news_for(ref["meta"], d["name"], news, n=NEWS_ALL))}
    {reference_html(ref)}"""


def wild_birds_html(wb: dict, tag: str = "h3") -> str:
    """USDA APHIS H5N1 detections in wild birds (data/wild_birds.json): the last 30 days by state and a year of
    weeks. Plain counts, in the count color: sampling follows hunting season, so there's no baseline to hold
    them to."""
    if not wb or not wb.get("weekly"):
        return ""
    day = lambda iso: f"{dt.date.fromisoformat(iso):%b} {dt.date.fromisoformat(iso).day}"
    # drawn like the respiratory pages' admissions chart (respChart in disease.js), so the axis text matches
    weekly, n = wb["weekly"], len(wb["weekly"])
    top = nice_max(max([v for v in weekly if v] or [1]))
    left, w, h = 84, 636, 200
    bw = w / n
    y = lambda v: 16 + h - v / top * h
    bars = "".join(f'<rect class="dz-bar" x="{left + i * bw + 1:.1f}" y="{y(v):.1f}" width="{max(bw - 2, 1):.1f}" '
                   f'height="{16 + h - y(v):.1f}"/>' for i, v in enumerate(weekly) if v)
    grid = "".join(f'<line class="dz-grid" x1="{left}" x2="{left + w}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text class="dz-tick" x="{left - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{tick(t)}</text>'
                   for t in (0, top / 2, top))
    first = dt.date.fromisoformat(wb["weeks"][0])
    dates = (f'<text class="dz-tick" x="{left}" y="{h + 40}">{day(wb["weeks"][0])}, {first.year}</text>'
             f'<text class="dz-tick" x="{left + w}" y="{h + 40}" text-anchor="end">{day(wb["weeks"][-1])}</text>')
    chart = (f'<svg class="dz-chart" viewBox="0 0 {left + w + 8} {h + 50}" role="img" '
             f'aria-label="Wild bird detections by week, past year">{grid}{bars}{dates}</svg>')
    rows = wb.get("states", [])[:8]
    most = max([r["n"] for r in rows] or [1])
    table = "".join(
        f'<span class="wb-name">{esc(r["name"])}</span><svg class="wb-bar" viewBox="0 0 100 8" preserveAspectRatio="none" '
        f'aria-hidden="true"><rect class="dz-bar" width="{max(r["n"] / most * 100, 1):.1f}" height="8"/></svg>'
        f'<span class="wb-n">{r["n"]:,}</span>' for r in rows)
    more = wb.get("recent_states", 0) - len(rows)
    more_html = f'<p class="dz-lede">+{more} more states</p>' if more > 0 else ""
    return (f'<div class="wb" id="wildbirds"><div class="share-head"><{tag}><a class="hlink" href="#wildbirds">Wild birds</a></{tag}>'
            f'{share_btn("/advanced/flu/wildbirds/", "H5N1 in wild birds · Endemicity")}</div>'
            f'<p class="wb-lede"><b>{wb["recent"]:,}</b> detections in the {wb["recent_days"]} days to {day(wb["latest"])}, '
            f'in {wb["recent_states"]} states</p>{chart}'
            f'<div class="wb-rows">{table}</div>{more_html}'
            '<p class="dz-note">USDA APHIS, by date of lab confirmation. Hunter-harvested birds are nearly a third of '
            'detections, so counts rise with hunting season.</p></div>')


def flu_peds_html(fp: dict) -> str:
    """Pediatric flu deaths this season (data/flu_peds.json, from CDC's weekly FluView report), as the flu
    Advanced page's own section: the season total and the deaths reported each week, in the count color. By
    week reported, since that is what FluView gives each week; deaths are often reported weeks after they happen."""
    weeks = [w for w in (fp or {}).get("weeks", []) if w.get("reported") is not None]
    if not weeks:
        return ""
    last = weeks[-1]
    total = next((w["total"] for w in reversed(weeks) if w.get("total") is not None), None)
    vals, n = [w["reported"] for w in weeks], len(weeks)
    top = nice_max(max(vals + [1]))
    left, w, h = 84, 636, 200
    bw = w / n
    y = lambda v: 16 + h - v / top * h
    bars = "".join(f'<rect class="dz-bar" x="{left + i * bw + 1:.1f}" y="{y(v):.1f}" width="{max(bw - 2, 1):.1f}" '
                   f'height="{16 + h - y(v):.1f}"><title>Week {wk["week"]}: {v}</title></rect>'
                   for i, (v, wk) in enumerate(zip(vals, weeks)) if v)
    grid = "".join(f'<line class="dz-grid" x1="{left}" x2="{left + w}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text class="dz-tick" x="{left - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{tick(t)}</text>'
                   for t in ((0, top / 2, top) if (top / 2).is_integer() else (0, top)))   # whole deaths only
    labels = (f'<text class="dz-tick" x="{left}" y="{h + 40}">Week {weeks[0]["week"]}</text>'
              f'<text class="dz-tick" x="{left + w}" y="{h + 40}" text-anchor="end">Week {last["week"]}</text>')
    chart = (f'<svg class="dz-chart" viewBox="0 0 {left + w + 8} {h + 50}" role="img" '
             f'aria-label="Pediatric flu deaths reported to CDC each week this season">{grid}{bars}{labels}</svg>')
    season = esc(fp.get("season", "").replace("-", "–"))
    lede = (f"<b>{total:,}</b> deaths this season ({season}) as of week {last['week']} · " if total is not None else "") + \
           f"<b>{last['reported']}</b> reported that week"
    return (f'  <section id="pediatric" data-for="flu" aria-labelledby="peds-title">\n'
            f'    <div class="section-head share-head"><h2 id="peds-title"><a class="hlink" href="#pediatric">Pediatric deaths</a></h2>'
            f'{share_btn("/advanced/flu/pediatric/", "Pediatric flu deaths · Endemicity")}</div>\n'
            f'    <p class="wb-lede">{lede}</p>{chart}\n'
            f'    <p class="dz-note">Deaths reported to CDC each week, from the <a href="{esc(last["url"])}">FluView weekly '
            f'report</a>. Deaths are often reported weeks after they happen.</p>\n  </section>')


MMR_CUTS = [90, 92.5, 95]
MMR_COLORS = ["#6e1428", "#b42a45", "#eba9b8", "#f6dde3"]   # lower coverage, deeper rose (as on the maps)


def mmr_html(m: dict, paths: dict) -> str:
    """Kindergarten MMR coverage and exemptions (data/vaccines.json "measles", CDC SchoolVaxView): the US figures,
    a state map, and the states furthest below 95%."""
    n = (m or {}).get("national")
    states = [x for x in (m or {}).get("states", []) if x.get("mmr") is not None]
    if not n or not states:
        return ""
    pct = lambda v: "–" if v is None else f"{round(v, 1):g}%"
    color = lambda v: MMR_COLORS[sum(1 for c in MMR_CUTS if v >= c)]
    by = {x["name"]: x for x in states}
    shapes = "".join(
        f'<path d="{d}" fill="{color(by[name]["mmr"]) if name in by else "none"}" class="st{"" if name in by else " nd"}">'
        f'<title>{esc(name)}: {pct(by[name]["mmr"]) if name in by else "no data"}</title></path>'
        for name, d in paths.items())
    legend = "".join(f'<li><svg width="14" height="14" aria-hidden="true"><rect width="14" height="14" fill="{c}"/></svg>{esc(t)}</li>'
                     for t, c in zip(["Under 90%", "90–92.5%", "92.5–95%", "95% or more"], MMR_COLORS))
    legend += '<li><svg width="14" height="14" aria-hidden="true"><rect class="nd-key" width="14" height="14"/></svg>No data</li>'
    low = sorted(states, key=lambda x: x["mmr"])[:8]
    lows = " · ".join(f'{esc(x["name"].replace(" (excluding NYC)", ""))} {pct(x["mmr"])}' for x in low)
    stats = (stat(f"MMR, {m['year']}", pct(n.get("mmr"))) + stat(f"MMR, {m.get('prev_year', 'year before')}", pct(n.get("mmr_prev")))
             + stat(f"Exempt, {m['year']}", pct(n.get("exempt"))))
    return (f'<section class="dz-vx" id="mmr"><div class="share-head"><h2>Vaccine coverage</h2>'
            f'{share_btn("/disease/measles/mmr/", "Kindergarten MMR coverage · Endemicity")}</div>'
            f'<p class="dz-lede">Kindergartners with both MMR doses, {esc(m["year"])} school year</p>'
            f'<div class="dz-stats">{stats}</div>'
            f'<div class="map-wrap"><svg class="us-map mmr-map" viewBox="20 0 920 520" role="img" '
            f'aria-label="Map of kindergarten MMR coverage by state">{shapes}</svg></div>'
            f'<ul class="legend map-legend">{legend}</ul>'
            f'<p class="dz-where-p"><span class="dz-where-k">Lowest</span> {lows}</p>'
            '<p class="dz-note">CDC SchoolVaxView, reported by states each school year.</p></section>')


WW_HOT, WW_TESTED = "#b42a45", "#c9d4d0"   # detected (the site's above-baseline rose) / tested, nothing found


def ww_detect_html(e: dict, label: str, paths: dict, anchor: str, share_url: str) -> str:
    """Measles or mpox in wastewater (data/ww_detect.json, CDC NWSS): sites with a detection over the past six
    weeks, a state map, the weekly count of sites with a detection (in the count color), and where it was found."""
    n = (e or {}).get("national")
    if not n or not n.get("sites_recent"):
        return ""
    day = lambda iso: f"{dt.date.fromisoformat(iso):%b} {dt.date.fromisoformat(iso).day}"
    by = {x["name"]: x for x in e["states"]}
    shapes = "".join(
        f'<path d="{d}" fill="{(WW_HOT if by[name]["detected_recent"] else WW_TESTED) if name in by else "none"}" '
        f'class="st{"" if name in by else " nd"}"><title>{esc(name)}: '
        + (f'found at {by[name]["detected_recent"]} of {by[name]["sites_recent"]} sites' if name in by and by[name]["detected_recent"]
           else f'{by[name]["sites_recent"]} sites tested, not found' if name in by else "no testing reported")
        + '</title></path>' for name, d in paths.items())
    legend = "".join(f'<li><svg width="14" height="14" aria-hidden="true"><rect width="14" height="14" fill="{c}"/></svg>{t}</li>'
                     for t, c in (("Detected", WW_HOT), ("Tested, not detected", WW_TESTED)))
    legend += '<li><svg width="14" height="14" aria-hidden="true"><rect class="nd-key" width="14" height="14"/></svg>No testing reported</li>'
    weekly, nw = n["detected"], len(n["detected"])
    top = nice_max(max(weekly + [1]))
    left, w, h = 84, 636, 160
    bw = w / nw
    y = lambda v: 16 + h - v / top * h
    bars = "".join(f'<rect class="dz-bar" x="{left + i * bw + 1:.1f}" y="{y(v):.1f}" width="{max(bw - 2, 1):.1f}" '
                   f'height="{16 + h - y(v):.1f}"><title>Week ending {day(e["weeks"][i])}: {v} of {n["tested"][i]} sites</title></rect>'
                   for i, v in enumerate(weekly) if v)
    grid = "".join(f'<line class="dz-grid" x1="{left}" x2="{left + w}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text class="dz-tick" x="{left - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{tick(t)}</text>'
                   for t in ((0, top / 2, top) if (top / 2).is_integer() else (0, top)))
    dates = (f'<text class="dz-tick" x="{left}" y="{h + 40}">{day(e["weeks"][0])}</text>'
             f'<text class="dz-tick" x="{left + w}" y="{h + 40}" text-anchor="end">{day(e["weeks"][-1])}</text>')
    tips = [f'Week ending {day(wk)} · {v} of {t:,} sites' for wk, v, t in zip(e["weeks"], weekly, n["tested"])]
    chart = (f'<svg class="dz-chart" viewBox="0 0 {left + w + 8} {h + 50}" role="img" data-left="{left}" data-tips="{esc(json.dumps(tips, ensure_ascii=False))}" '
             f'aria-label="{esc(label)} wastewater sites with a detection, by week">{grid}{bars}{dates}</svg>'
             '<p class="dz-tip" aria-live="polite"></p>')
    found = sorted((x for x in e["states"] if x["detected_recent"]), key=lambda x: (-x["detected_recent"], x["name"]))
    where = " · ".join(f'{esc(x["name"])} {x["detected_recent"]}' for x in found)
    states = len(found)
    lede = (f'Found at <b>{n["detected_recent"]}</b> of {n["sites_recent"]:,} sites tested in the past six weeks, '
            f'in {states} {"state" if states == 1 else "states"}' if n["detected_recent"]
            else f'Not found at any of the {n["sites_recent"]:,} sites tested in the past six weeks')
    last = (f'<p class="dz-where-p"><span class="dz-where-k">Last found</span> {day(n["last_detection"])}, '
            f'{dt.date.fromisoformat(n["last_detection"]).year}</p>' if not n["detected_recent"] and n.get("last_detection") else "")
    return (f'<section class="dz-vx" id="{anchor}"><div class="share-head"><h2><a class="hlink" href="#{anchor}">'
            f'{esc(label)} in wastewater</a></h2>{share_btn(share_url, f"{label} in wastewater · Endemicity")}</div>'
            f'<p class="wb-lede">{lede}</p>'
            f'<div class="map-wrap"><svg class="us-map" viewBox="20 0 920 520" role="img" '
            f'aria-label="Map of {esc(label)} wastewater detections by state, past six weeks">{shapes}</svg></div>'
            f'<ul class="legend map-legend">{legend}</ul>'
            + (f'<p class="dz-where-p"><span class="dz-where-k">Sites with a detection</span> {where}</p>' if where else last)
            + f'<p class="dz-lede">Sites with a detection each week</p>{chart}'
            f'<p class="dz-note">CDC NWSS, samples through the week ending {day(e["latest_week"])}. A detection means '
            f'the virus was found at a site, not how much.</p></section>')


def deaths_weekly(rec: dict, n: int) -> list:
    """A year's record from measles_deaths.json ({"<week>": deaths, "unplaced": k}) as n weekly counts."""
    out = [0] * n
    for k, v in rec.items():
        if k.isdigit() and 1 <= int(k) <= n:
            out[int(k) - 1] += int(v)
    return out


def watch_body(w: dict, summary: dict, ref: dict, news: list, extra: str = "", kind: str = "Notifiable condition",
               deaths: dict | None = None) -> str:
    """deaths, where a source has them by week: {"weekly", "total", "unplaced", "source"}; adds a cases/deaths
    switch to the first chart (deaths are US only)."""
    cur = summary["current"]
    states = " · ".join(f'<a href="?area={esc(s["id"])}">{esc(s["name"])}</a> {s["ytd"]:,}' for s in w.get("states", []))
    options = "".join(f'<option value="{esc(a["id"])}">{esc(a["name"])}</option>' for a in summary["areas"])
    late = "1" if w.get("late_weekly") else ""
    more = w.get("n_states", 0) - len(w.get("states", []))
    lag = '<p class="dz-note">Counts for this disease reach CDC weeks late, so recent weeks will fill in.</p>' if w.get("late_weekly") else ""
    dattr = switch = dstats = ""
    if deaths:
        legend = f"Deaths by week reported, {cur['year']} · US · {deaths['source']}"
        dattr = f' data-deaths="{esc(json.dumps(deaths["weekly"]))}" data-deaths-legend="{esc(legend)}"'
        switch = measure_switch(("cases", "Cases"), ("deaths", "Deaths"))
        unplaced = (f'<p class="dz-note">{deaths["unplaced"]:,} of {deaths["total"]:,} not yet placed by week.</p>'
                    if deaths.get("unplaced") else "")
        so_far = f"{cur['year']} so far"
        dstats = (f'<div data-show="deaths" hidden><div class="dz-stats">{stat(so_far, fmt(deaths["total"]))}'
                  f'{stat("Last 4 weeks", fmt(deaths["last4"]))}</div>{unplaced}</div>')
    return f"""    <p class="dz-crumb"><a href="/">Home</a> / <a href="/disease/">Index</a></p>
    <h1>{esc(w["name"])}</h1>
    <p class="week-dek">MMWR week {cur["week"]}, {cur["year"]} · {esc(kind)}</p>
    <div class="dz-panel" id="dz" data-disease="{esc(w["id"])}" data-kind="watch" data-late="{late}" data-week="{cur["year"]}-{cur["week"]}" data-weekly="{esc(json.dumps(w.get("weekly") or []))}"{dattr}>
      <div class="dz-panel-head">
        <label class="dz-pick"><span class="visually-hidden">Area</span><select id="dz-area">{options}</select></label>
        {switch}
        <span class="dz-legend" id="dz-legend">Weekly cases, {cur["year"]}</span>
        {share_btn()}
      </div>
      <div id="dz-chart">{bars_svg(w.get("weekly") or [])}</div>
      {TIP}
      <div class="dz-stats" data-show="cases">{stat(f"{cur['year']} so far", fmt(w.get("ytd")), sid="dz-ytd")}{stat(f"By this week of {cur['year'] - 1}", fmt(w.get("prev_ytd")), sid="dz-prev")}{stat("Last 4 weeks", "–" if w.get("late_weekly") else fmt(w.get("last4")), sid="dz-last4")}</div>
      {dstats}
      {lag}
    </div>
    {extra}
    {f'<section class="dz-where"><h2>By state</h2><p>{states}{f" · +{more} more" if more > 0 else ""}</p></section>' if states else ""}
    {map_html(ref, w["name"])}
    {news_html(news_for(ref["meta"], w["name"], news, n=NEWS_ALL))}
    {reference_html(ref)}"""


# ---- respiratory viruses --------------------------------------------------------
# COVID-19, flu and RSV aren't weekly NNDSS conditions; their pages show NHSN weekly hospital admissions, the
# observed series kept with the forecast hub data (data/forecasts.json, and data/forecasts_states.json for
# states). Forecasts, Rt and wastewater stay on Advanced.

RESP_PAGES = [
    {"id": "covid", "name": "COVID-19", "hub": "covid"},
    {"id": "flu", "name": "Influenza", "hub": "flu"},
    {"id": "rsv", "name": "RSV", "hub": "rsv"},
]


def resp_summary(v: dict, fc: dict) -> dict | None:
    """The US admissions for one virus: weekly series, latest week and 3-week change. None without data."""
    hub = next((h for h in (fc or {}).get("hubs", []) if h["id"] == v["hub"]), None)
    t = hub and hub["targets"].get("hosp")
    obs = (t or {}).get("observed") or []
    if len(obs) < 4:
        return None
    last_date, last = obs[-1]
    before = obs[-4][1]
    return {"last": last, "last_date": last_date, "weekly": [o[1] for o in obs], "dates": [o[0] for o in obs],
            "change": round(100 * (last - before) / before) if before else None}


def fmt_day(iso: str) -> str:
    try:
        d = dt.date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{d:%b} {d.day}"


def resp_label(info: dict) -> str:
    c = info["change"]
    return "–" if c is None else ("Up " if c > 0 else "Down ") + f"{abs(c)}% in 3 weeks"


def measure_switch(*measures: tuple[str, str]) -> str:
    """The first chart's switch: (key, label) pairs, the first one showing."""
    return ('<div class="filters dz-switch" role="group" aria-label="Chart shows" id="dz-measure">'
            + "".join(f'<button type="button" data-m="{m}" aria-pressed="{"true" if i == 0 else "false"}">{esc(label)}</button>'
                      for i, (m, label) in enumerate(measures)) + '</div>')


ED_NAMES = {"covid": "COVID-19", "flu": "flu", "rsv": "RSV"}


def pct1(v) -> str:
    """A share of ED visits: one decimal, two when it is under 1%."""
    return "–" if v is None else f"{v:.2f}%" if v < 0.995 else f"{v:.1f}%"


def peaks_text(peaks) -> str:
    return "–" if not peaks else f"{pct1(peaks[0])[:-1]}–{pct1(peaks[1])}"


def at_latest(a: dict):
    """The past average for the latest reported week."""
    i = max((i for i, v in enumerate(a["now"]) if v is not None), default=None)
    return None if i is None else a["avg"][i]


def resp_body(v: dict, info: dict, ref: dict, news: list, deaths: bool = False,
              seasons: dict | None = None) -> str:
    """deaths: add a hospital admissions/deaths switch (NCHS weekly deaths, data/resp_deaths.json).
    seasons: data/resp_seasons.json; adds this season against the average of past ones, shown first."""
    states = sorted(FIPS_POSTAL.values(), key=lambda c: STATE_NAMES.get(c, c))
    options = '<option value="US">United States</option>' + "".join(
        f'<option value="{esc(c)}">{esc(STATE_NAMES.get(c, c))}</option>' for c in states)
    peak_i = max(range(len(info["weekly"])), key=lambda i: info["weekly"][i])
    peak = f"{round(info['weekly'][peak_i]):,}"
    peak_k = f"Highest week, {fmt_day(info['dates'][peak_i])}"
    dattr = dstats = shead = sstats = ""
    us = ((seasons or {}).get("viruses", {}).get(v["id"]) or {}).get("US")
    measures = [("cases", "Admissions")]
    if us:
        measures.insert(0, ("seasons", "Past seasons"))
        past = seasons["past"]
        shead = (f'<p class="dz-read" id="dz-read" data-show="seasons">{esc(us["read"])}</p>'
                 f'<span class="dz-legend" data-show="seasons"><b><span class="lg-line lg-now"></span>{esc(seasons["season"])}</b> '
                 f'<b><span class="lg-med"></span>average, {esc(past[0])} to {esc(past[-1])}</b> <b><span class="lg-band"></span>range</b></span>')
        sstats = (f'<div class="dz-stats dz-stats4" data-show="seasons">{stat("Latest week", pct1(us["latest"]), sid="dz-s-last")}'
                  f'{stat("Average for this week", pct1(at_latest(us)), sid="dz-s-avg")}'
                  f'{stat("High so far, " + fmt_day(us["high"][1]) if us["high"] else "High so far", pct1(us["high"][0] if us["high"] else None), sid="dz-s-high")}'
                  f'{stat("Past season peaks", peaks_text(us["peaks"]), sid="dz-s-peaks")}</div>'
                  f'<p class="dz-note" data-show="seasons">Share of emergency department visits with a {esc(ED_NAMES[v["id"]])} diagnosis, '
                  f'from CDC\'s NSSP, matched by MMWR week. Forecasts, Rt, wastewater and vaccination coverage are on '
                  f'<a href="/advanced/{esc(v["id"])}/">Advanced</a>.</p>')
    if deaths:
        dattr = (' data-deaths-file="resp_deaths.json" data-deaths-legend="Weekly deaths · NCHS provisional"')
        measures.append(("deaths", "Deaths"))
        dstats = ('<div data-show="deaths" hidden><div class="dz-stats">'
                  f'{stat("This season", "–", sid="dz-d-season")}{stat("Highest week", "–", sid="dz-d-peak")}</div>'
                  '<p class="dz-note">Latest weeks are incomplete (lighter bars). NCHS hides state weeks with 1–9 deaths '
                  '(marked on the axis).</p></div>')
    switch = measure_switch(*measures) if len(measures) > 1 else ""
    hide = " hidden" if us else ""
    return f"""    <p class="dz-crumb"><a href="/">Home</a> / <a href="/disease/">Index</a></p>
    <h1>{esc(v["name"])}</h1>
    <p class="week-dek">Week ending {fmt_day(info["last_date"])} · Respiratory</p>
    <div class="dz-panel" id="dz" data-disease="{esc(v["id"])}" data-kind="resp" data-hub="{esc(v["hub"])}"{dattr}>
      <div class="dz-panel-head">
        <label class="dz-pick"><span class="visually-hidden">Area</span><select id="dz-area">{options}</select></label>
        {switch}
        <span class="dz-legend" id="dz-legend"{hide}>Weekly hospital admissions, last 26 weeks</span>
        {share_btn()}
      </div>
      {shead}
      <div id="dz-chart"><noscript><p class="empty">The chart needs JavaScript.</p></noscript></div>
      {TIP}
      {sstats}
      <div class="dz-stats" data-show="cases"{hide}>{stat("Latest week", f"{round(info['last']):,}", sid="dz-last")}{stat("3-week change", resp_label(info).replace(" in 3 weeks", ""), sid="dz-chg")}{stat(peak_k, peak, sid="dz-peak")}</div>
      {dstats}
      <p class="dz-note" data-show="cases"{hide}>New admissions with lab-confirmed {esc(v["name"] if v["id"] != "flu" else "influenza")}, reported weekly by hospitals to CDC's NHSN. Forecasts, Rt, wastewater and vaccination coverage are on <a href="/advanced/{esc(v["id"])}/">Advanced</a>.</p>
    </div>
    {news_html(news_for(ref["meta"], v["name"], news, n=NEWS_ALL))}
    {reference_html(ref)}"""


def description(name: str, r: dict | None, w: dict | None, cur: dict) -> str:
    if r and r.get("ratio") and r.get("status") in ("above", "below", "normal"):
        word = {"above": "above", "below": "below", "normal": "at"}[r["status"]]
        lead = f"{name} is {word} baseline in the US ({r['ratio']:.1f}×), MMWR week {cur['week']}."
    elif w:
        lead = f"{name}: {w.get('ytd') or 0:,} US cases in {cur['year']} so far, {w.get('prev_ytd') or 0:,} by this week last year."
    else:
        lead = f"{name} in the US, MMWR week {cur['week']}."
    return lead + " Weekly CDC counts, news, symptoms and case definition."


# Display names for news pathogen labels that get a news-only page (a reference note's name: wins)
NEWS_ONLY_NAMES = {
    "Spotted fever": "Spotted fever rickettsiosis", "Naegleria": "Naegleria fowleri", "Mycoplasma": "Mycoplasma pneumoniae",
    "Parvovirus": "Parvovirus B19", "Screwworm": "New World screwworm", "Unknown illness": "Unexplained illness clusters",
    "Chandipura": "Chandipura virus", "MERS": "MERS", "HIV": "HIV", "HPV": "HPV", "Chagas": "Chagas disease",
}


def news_only_id(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def news_only_body(name: str, ref: dict, news: list) -> str:
    """A disease CDC doesn't count weekly: the news the pipeline has kept for it, and the reference note."""
    items = news_for(ref["meta"], name, news, n=NEWS_ALL)
    return f"""    <p class="dz-crumb"><a href="/">Home</a> / <a href="/disease/">Index</a></p>
    <h1>{esc(name)}</h1>
    <p class="week-dek">Tracked in the news · no weekly US counts</p>
    {map_html(ref, name)}
    {news_html(items) or '<section class="dz-news"><h2>In the news</h2><p class="dz-note">No stories yet.</p></section>'}
    {reference_html(ref)}"""


def index_body(entries: list) -> str:
    """Every disease with a page, in five groups: weekly baseline diseases with this week's status, rare and
    seasonal diseases with this year's count, the respiratory viruses with their 3-week change, every other
    weekly notifiable condition with this year's count, and diseases tracked only in the news with their
    latest story's date."""
    def rows(kind):
        return "".join(f'<li><a href="/disease/{esc(i)}/">{esc(n)}</a><span class="{c}">{esc(s)}</span></li>'
                       for n, i, s, c, k in sorted(entries, key=lambda e: e[0].lower()) if k == kind)
    n = len(entries)
    return (f'    <h1>Disease index</h1>\n    <p class="dz-lede">{n} diseases.</p>\n'
            f'    <h2 class="dz-group">Weekly baseline</h2>\n    <ul class="dz-index">{rows("baseline")}</ul>\n'
            f'    <h2 class="dz-group">Rare and seasonal</h2>\n    <ul class="dz-index">{rows("watch")}</ul>\n'
            f'    <h2 class="dz-group">Respiratory</h2>\n    <ul class="dz-index">{rows("resp")}</ul>\n'
            f'    <h2 class="dz-group">Other notifiable conditions</h2>\n    <ul class="dz-index">{rows("other")}</ul>\n'
            f'    <h2 class="dz-group">In the news</h2>\n    <ul class="dz-index">{rows("news")}</ul>')
