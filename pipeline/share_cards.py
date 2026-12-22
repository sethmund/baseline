"""Link previews for the Advanced pages: one card per section (forecast, Rt, wastewater, H5, vaccination,
), drawn from the same data files the page uses, so a shared link shows that section's map or chart
and its headline number.

Link-preview crawlers never see a #section, and GitHub Pages serves the same file whatever the ?query, so each
section gets its own short page, /advanced/<disease>/<section>/, carrying its own preview tags. A small script
there forwards people to /advanced/<disease>/?query#section, keeping any ?state the link names.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
from pathlib import Path

from . import og_image
from .common import load_json

e = html.escape
INK, PAPER, GREY = og_image.INK, og_image.PAPER, og_image.MUTED
COUNT, SIGNAL, MUTED = og_image.COUNT, og_image.ABOVE_DK, og_image.MUTED   # yellow counts, rose for a detection
NO_DATA = "#1e2a27"
LEVELS = ["Very Low", "Low", "Moderate", "High", "Very High"]
# Maps never use the count yellow: graded levels run pale to deep rose, trends run steel to rose (as on the site).
LV_COLORS = ["#e4ebe8", "#f6dde3", "#eba9b8", "#b42a45", "#6e1428"]
TREND = {"declining": "#3a6a96", "likely declining": "#a9c2da", "not changing": "#dde6e2",
         "likely growing": "#eba9b8", "growing": "#b42a45"}
VX_COLORS = ["#6e1428", "#b42a45", "#eba9b8", "#f6dde3"]   # lower coverage, hotter
KEYS = {"covid": ("covid", "COVID-19", "SARS-CoV-2"), "flu": ("flu", "Influenza", "Influenza A virus"),
        "rsv": ("rsv", "RSV", "RSV")}
SECTION_NAMES = {"forecasts": "Forecast", "flu": "State forecast", "pediatric": "Pediatric deaths", "rt": "Rt", "wastewater": "Wastewater",
                 "h5": "A(H5) in wastewater", "wildbirds": "Wild birds", "vaccines": "Vaccination"}


def day(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d:%b} {d.day}"


def pct(v) -> str:
    return "–" if v is None else f"{round(v, 1):g}%"


def map_svg(paths: dict, fills: dict, w: int, h: int) -> str:
    shapes = "".join(f'<path d="{d}" fill="{fills.get(name, NO_DATA)}" stroke="{INK}" stroke-width="1.2"/>'
                     for name, d in paths.items())
    return f'<svg width="{w}" height="{h}" viewBox="20 0 920 520">{shapes}</svg>'


def bars_svg(vals: list, w: int, h: int, forecast: list | None = None) -> str:
    """Reported weeks as bars, and the forecast median as lighter bars after them."""
    forecast = forecast or []
    allv = [v for v in vals + forecast if v]
    top = max(allv or [1])
    n = len(vals) + len(forecast)
    bw = w / max(n, 1)
    rect = lambda i, v, c: (f'<rect x="{i * bw + 2:.1f}" y="{h - v / top * h:.1f}" width="{max(bw - 4, 1):.1f}" '
                            f'height="{v / top * h:.1f}" fill="{c}"/>')
    out = "".join(rect(i, v, COUNT) for i, v in enumerate(vals) if v)
    out += "".join(rect(len(vals) + i, v, "#7a6a2c") for i, v in enumerate(forecast) if v)
    return f'<svg width="{w}" height="{h}">{out}<line x1="0" x2="{w}" y1="{h}" y2="{h}" stroke="{og_image.RULE_DK}" stroke-width="2"/></svg>'


def card_html(title: str, url: str, kicker: str, big: str, line: str, visual: str, legend: list | None = None,
              wide: bool = False, count: bool = False) -> str:
    """1200x630, dark like the disease cards: wordmark, the disease and section, the headline number and line on
    the left, the map (or chart) on the right; wide=True puts a chart across the bottom instead."""
    host = url.split("//", 1)[-1].rstrip("/")
    keys = "".join(f'<span><i style="background:{c}"></i>{e(l)}</span>' for l, c in legend or [])
    body = (f'<div class="txt wide"><div class="kicker">{e(kicker)}</div><div class="big">{e(big)}</div>'
            f'<div class="line">{e(line)}</div></div><div class="chart">{visual}</div>' if wide else
            f'<div class="txt"><div class="kicker">{e(kicker)}</div><div class="big">{e(big)}</div>'
            f'<div class="line">{e(line)}</div><div class="keys">{keys}</div></div><div class="map">{visual}</div>')
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{og_image._fonts_css()}* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: 1200px; height: 630px; overflow: hidden; background: {INK}; color: {PAPER}; }}
body {{ padding: 44px 60px; position: relative; }}
.top {{ display: flex; justify-content: space-between; align-items: baseline; font-family: Mono, monospace; font-size: 22px; }}
.brand {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: 34px; letter-spacing: -0.02em; }}
.url {{ color: {MUTED}; }}
.txt {{ position: absolute; left: 60px; top: 130px; width: 400px; }}
.txt.wide {{ width: 1080px; }}
.kicker {{ font-family: Mono, monospace; font-size: 22px; text-transform: uppercase; color: {GREY}; }}
.big {{ font-family: Mono, monospace; font-weight: 700; font-size: 92px; color: {COUNT if count else PAPER}; line-height: 1.05; margin-top: 14px;
        white-space: nowrap; }}
.line {{ font-family: Mono, monospace; font-size: 25px; line-height: 1.35; margin-top: 14px; }}
.keys {{ display: flex; flex-wrap: wrap; gap: 8px 18px; margin-top: 22px; font-family: Mono, monospace; font-size: 18px; color: {GREY}; }}
.keys i {{ display: inline-block; width: 16px; height: 16px; margin-right: 7px; vertical-align: -2px; }}
.map {{ position: absolute; right: 40px; top: 120px; }}
.chart {{ position: absolute; left: 60px; bottom: 40px; }}
</style></head><body>
<div class="top"><span class="brand">{e(title)}</span><span class="url">{e(host)}</span></div>
{body}
</body></html>"""


def wild_birds_card(wb: dict) -> dict | None:
    """APHIS H5N1 detections in wild birds: the 30-day count and a year of weekly bars, in the count color."""
    if not wb or not wb.get("weekly"):
        return None
    line = (f"H5N1 detections in wild birds in the {wb['recent_days']} days to {day(wb['latest'])}, "
            f"in {wb['recent_states']} states · USDA APHIS")
    return {"title": "H5N1 in wild birds", "desc": f"{wb['recent']:,} {line}.", "big": f"{wb['recent']:,}",
            "line": line, "visual": bars_svg(wb["weekly"], 1080, 190), "wide": True, "count": True}


def mmr_card(m: dict, paths: dict) -> dict | None:
    """Kindergarten MMR coverage by state (CDC SchoolVaxView), for the measles page's coverage section."""
    if not (m or {}).get("national") or not m.get("states"):
        return None
    cuts = [90, 92.5, 95]
    fills = {x["name"]: VX_COLORS[sum(1 for c in cuts if x["mmr"] >= c)] for x in m["states"] if x.get("mmr") is not None}
    line = f"of kindergartners had both MMR doses, {m['year']} school year · {pct(m['national']['exempt'])} exempt"
    return {"title": "Kindergarten MMR coverage", "desc": f"{pct(m['national']['mmr'])} {line}.",
            "big": pct(m["national"]["mmr"]), "line": line, "visual": map_svg(paths, fills, 690, 390),
            "legend": [("under 90%", VX_COLORS[0]), ("90–92.5%", VX_COLORS[1]), ("92.5–95%", VX_COLORS[2]),
                       ("95%+", VX_COLORS[3])]}


def ww_detect_card(e: dict, label: str, paths: dict) -> dict | None:
    """Measles or mpox in wastewater (CDC NWSS): sites with a detection in the past six weeks, mapped by state."""
    if not (e or {}).get("national", {}).get("sites_recent"):
        return None
    n = e["national"]
    found = [x for x in e["states"] if x["detected_recent"]]
    fills = {x["name"]: (SIGNAL if x["detected_recent"] else "#3a4744") for x in e["states"]}
    line = (f"wastewater sites with {label.lower().replace('mpox', 'mpox')} in the past six weeks, in {len(found)} "
            f"{'state' if len(found) == 1 else 'states'} · week ending {day(e['latest_week'])}")
    return {"title": f"{label} in wastewater", "desc": f"{n['detected_recent']} of {n['sites_recent']} {line}.",
            "big": f"{n['detected_recent']} of {n['sites_recent']}", "line": line,
            "visual": map_svg(paths, fills, 690, 390), "legend": [("detected", SIGNAL), ("tested, not detected", "#3a4744")]}


def quartiles(vals: list) -> list:
    v = sorted(x for x in vals if x is not None)
    if not v:
        return [0, 0, 0]
    return [round(v[int(f * (len(v) - 1))]) for f in (0.25, 0.5, 0.75)]


def cards(data_dir: Path, paths: dict) -> dict:
    """{(disease, section): {"title", "desc", "html"}} for every section whose data is on hand."""
    def read(name):
        p = data_dir / name
        return load_json(p) if p.exists() else {}
    fc, rt, ww, h5, vx = (read(f) for f in ("forecasts.json", "rt.json", "wastewater.json", "h5.json", "vaccines.json"))
    out: dict = {}
    W, H = 690, 390

    for did, (hub_id, name, ww_id) in KEYS.items():
        hub = next((h for h in fc.get("hubs", []) if h["id"] == hub_id), None)
        t = hub and hub["targets"].get("hosp")
        if t and t.get("observed"):
            obs = [o[1] for o in t["observed"]][-20:]
            ens = [f.get("q50") for f in t.get("ensemble", [])]
            end = next((f for f in reversed(t.get("ensemble", [])) if f.get("q50") is not None), None)
            last_d, last = t["observed"][-1]
            big = f"{round(end['q50']):,}" if end else f"{round(last):,}"
            line = (f"hospital admissions forecast for the week ending {day(end['date'])} · {round(last):,} reported "
                    f"the week ending {day(last_d)}") if end else f"hospital admissions, week ending {day(last_d)}"
            out[(did, "forecasts")] = {"title": f"{name} forecast", "desc": f"{name}: {big} {line}.",
                                       "big": big, "line": line, "visual": bars_svg(obs, 1080, 190, ens), "wide": True,
                                       "count": True}

        est = [x for x in rt.get("estimates", []) if x["disease"] == name]
        us = next((x for x in est if x["area"] == "US"), None)
        states = [x for x in est if x["area"] != "US"]
        if us and states:
            growing = sum(1 for x in states if "growing" in x["category"].lower())
            fills = {x["name"]: TREND.get(x["category"].lower(), NO_DATA) for x in states}
            line = f"US estimate, {day(rt['origin_date'])} · growing in {growing} of {len(states)} states"
            out[(did, "rt")] = {"title": f"{name} Rt by state", "desc": f"{name} Rt {us['median']:.2f}: {line}.",
                                "big": f"Rt {us['median']:.2f}", "line": line, "visual": map_svg(paths, fills, W, H),
                                "legend": [(k.capitalize(), c) for k, c in TREND.items()]}

        p = next((x for x in ww.get("pathogens", []) if x["id"] == ww_id), None)
        if p and p.get("national_level"):
            fills = {x["name"]: LV_COLORS[max(0, LEVELS.index(x["level"]))] for x in p["states"] if x.get("level") in LEVELS}
            high = sum(1 for x in p["states"] if x.get("level") in ("High", "Very High"))
            line = f"US level, week ending {day(ww['latest_week'])} · high or very high in {high} states"
            out[(did, "wastewater")] = {"title": f"{name} in wastewater", "desc": f"{name} wastewater: {p['national_level']} nationally; {line}.",
                                        "big": p["national_level"], "line": line, "visual": map_svg(paths, fills, W, H),
                                        "legend": list(zip(LEVELS, LV_COLORS))}

        v = vx.get(did) or {}
        if v.get("national") and v.get("states"):
            cuts = quartiles([x["est"] for x in v["states"]])
            color = lambda x: VX_COLORS[sum(1 for c in cuts if x >= c)]
            fills = {x["name"]: color(x["est"]) for x in v["states"] if x.get("est") is not None}
            line = (f"of adults had this season's {name if did != 'flu' else 'flu'} vaccine by {day(v['week'])} · "
                    f"{pct(v['national']['past'])} at this point last season")
            out[(did, "vaccines")] = {"title": f"{name} vaccination coverage", "desc": f"{pct(v['national']['est'])} {line}.",
                                      "big": pct(v["national"]["est"]), "line": line, "visual": map_svg(paths, fills, W, H),
                                      "legend": [(f"under {cuts[0]}%", VX_COLORS[0]), (f"{cuts[0]}–{cuts[1]}%", VX_COLORS[1]),
                                                 (f"{cuts[1]}–{cuts[2]}%", VX_COLORS[2]), (f"{cuts[2]}%+", VX_COLORS[3])]}

    if h5.get("national", {}).get("sites_recent"):
        n = h5["national"]
        found = [x for x in h5["states"] if x["detected_recent"]]
        fills = {x["name"]: (SIGNAL if x["detected_recent"] else "#3a4744") for x in h5["states"]}
        line = f"sites with H5 in the past six weeks, in {len(found)} states · week ending {day(h5['latest_week'])}"
        out[("flu", "h5")] = {"title": "A(H5) in wastewater", "desc": f"H5 at {n['detected_recent']} of {n['sites_recent']} {line}.",
                              "big": f"{n['detected_recent']} of {n['sites_recent']}", "line": line,
                              "visual": map_svg(paths, fills, W, H), "legend": [("H5 detected", SIGNAL), ("tested, not detected", "#3a4744")]}
    card = wild_birds_card(read("wild_birds.json"))
    if card:
        out[("flu", "wildbirds")] = card
    if ("flu", "forecasts") in out:
        out[("flu", "flu")] = dict(out[("flu", "forecasts")], title="Flu forecast by state")

    return out


def render(card: dict, disease: str, section: str, title: str, url: str, out: Path, stem: str) -> str | None:
    """Screenshot one card; returns its path under the site, named by content so previews refresh."""
    kicker = f"{disease} · {SECTION_NAMES.get(section, '')}"
    page = card_html(title, url, kicker, card["big"], card["line"], card["visual"], card.get("legend"), card.get("wide", False),
                     card.get("count", False))
    png = og_image.screenshot(page, out / "og" / f"{stem}.png", 1200, 630)
    if not png:
        return None
    digest = hashlib.sha256(png.read_bytes()).hexdigest()[:10]
    rel = f"og/{stem}-{digest}.png"
    png.rename(out / rel)
    return rel


def stub_html(values: dict, target: str, title: str, desc: str, og: str, page_url: str) -> str:
    """The short page a section's Share link points to: its own preview tags, then straight on to the section."""
    base = values["BASE_URL"]
    return f"""<!doctype html>
<html lang="en" data-to="{e(target)}">
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="light dark">
<link rel="stylesheet" href="/assets/css/stub.css">
<meta http-equiv="Content-Security-Policy" content="{values['CSP']}">
<title>{e(title)} · {values['TITLE']}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{base}{e(target.split('#')[0])}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{values['TITLE']}">
<meta property="og:title" content="{e(title)} · {values['TITLE']}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{base}/{e(page_url)}">
<meta property="og:image" content="{base}/{e(og)}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{base}/{e(og)}">
<meta name="robots" content="noindex">
<script src="/assets/js/go.js"></script>
<meta http-equiv="refresh" content="1; url={e(target)}">
</head>
<body><p><a href="{e(target)}">{e(title)}</a></p></body>
</html>
"""


def state_paths() -> dict:
    return json.loads((Path(__file__).resolve().parent.parent / "web" / "assets" / "geo" / "states.json").read_text())
