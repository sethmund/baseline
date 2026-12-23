"""Social card (Open Graph) image, 1200x630 PNG: the site header, this week's headline and In focus.

Bluesky and other sites copy the card image when a link is posted, so each week gets its own file name and
every new post shows that week's card. The card is an HTML page drawn with the site's own fonts and
screenshotted by headless Chrome (installed on GitHub's runners). Without Chrome it falls back to a plainer
matplotlib chart.
"""
from __future__ import annotations

import datetime as dt
import html
import math
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

# Lichen, as in site.css. INK is the dark ground of the cards and PAPER the light text on it. Each chart color has
# one job: COUNT (yellow) for counts, rose for above baseline, steel for below, the text color for within range.
INK, PAPER, BAND, GREY = "#0B1312", "#E4EEEB", "#DDE6E2", "#7E868C"
ABOVE, BELOW = "#B42A45", "#3A6A96"                      # on light paper (the matplotlib fallback)
ABOVE_DK, BELOW_DK, COUNT = "#F2788A", "#86AED6", "#F2C744"   # on the dark cards
BRAND_DK, MUTED, SOFT = "#7FD3C4", "#94A6A0", "#C3D2CD"
RULE_DK, BAND_DK, MED_DK = "#26342F", "#1C2A28", "#687B75"
FONTS = Path(__file__).resolve().parent.parent / "web" / "assets" / "fonts"
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
CHROME_PATHS = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def find_chrome() -> str | None:
    for name in CHROME_NAMES:
        if shutil.which(name):
            return shutil.which(name)
    return next((p for p in CHROME_PATHS if Path(p).exists()), None)


def off_chart_items(summary: dict) -> list[dict]:
    """The same items the homepage shows under In focus, in the same order."""
    items = []
    for w in summary.get("watchlist", []):
        if not w.get("ytd"):
            continue
        if w.get("off_chart"):
            items.append({"name": w["name"], "ytd": w["ytd"], "ratio": w.get("ratio"), "prev": w.get("prev_ytd"),
                          "weekly": [] if w.get("late_weekly") else w.get("weekly", [])})
    month = dt.date.today().month
    def in_season(w):   # as on the homepage: seasonal diseases get state cards only in their months
        a, b = w.get("focus_months") or (1, 12)
        return a <= month <= b if a <= b else (month >= a or month <= b)
    for w in summary.get("watchlist", []):
        if w.get("ytd") and not w.get("off_chart") and in_season(w):
            for s in w.get("state_surges", []):
                items.append({"name": f"{w['name']} · {s['name']}", "ytd": s["ytd"], "ratio": s.get("ratio"),
                              "prev": s.get("prev_ytd"), "weekly": []})
    return items


def bars_svg(weekly: list, width: int = 470, height: int = 70) -> str:
    vals = [v or 0 for v in weekly][-52:]
    if not vals or max(vals) <= 0:
        return ""
    top, n = max(vals), len(vals)
    step = width / n
    rects = "".join(f'<rect x="{i * step:.1f}" y="{height - v / top * height:.1f}" width="{max(step - 1.5, 1):.1f}" '
                    f'height="{v / top * height:.1f}" fill="{COUNT}"/>' for i, v in enumerate(vals) if v)
    return f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}">{rects}</svg>'


def card_html(summary: dict, title: str, tagline: str) -> str:
    cur, head = summary["current"], summary["headline"]
    total = head["total"] - head.get("other", 0)
    ending = dt.date.fromisoformat(cur["week_ending"]).strftime("%b %-d, %Y") if hasattr(dt.date, "fromisoformat") else cur["week_ending"]
    items = off_chart_items(summary)[:2]
    e = html.escape
    cards = ""
    for i, it in enumerate(items):
        big = i == 0
        ratio = f'<div class="ratio">{it["ratio"]}× last year</div>' if it.get("ratio") else ""
        prev = f'<div class="vs">{it["prev"]:,} by this week of {cur["year"] - 1}</div>' if it.get("prev") is not None else ""
        cards += (f'<div class="item{" big" if big else ""}"><div class="name">{e(it["name"])}</div>'
                  f'<div class="num">{it["ytd"]:,}</div>{ratio}{prev}'
                  f'{bars_svg(it["weekly"]) if big else ""}</div>')
    if not cards:
        cards = '<div class="vs">Nothing in focus this week.</div>'
    font = lambda f: (FONTS / f).as_uri()
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face {{ font-family: Mono; src: url("{font('FragmentMono-Regular.woff2')}"); font-weight: 400 700; }}
@font-face {{ font-family: Cond; src: url("{font('FamiljenGrotesk-Bold.woff2')}"); font-weight: 700; }}
@font-face {{ font-family: Serif; src: url("{font('LibreCaslonText-Italic.woff2')}"); font-style: italic; }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: 1200px; height: 630px; overflow: hidden; background: {PAPER}; color: {INK}; }}
body {{ display: grid; grid-template-rows: 96px 1fr; font-family: Mono, monospace; }}
header {{ background: {INK}; color: {PAPER}; display: flex; align-items: baseline; gap: 22px; padding: 22px 48px 0; }}
.mark {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: 54px; letter-spacing: -1px; }}
.tag {{ font-family: Serif, Georgia, serif; font-style: italic; font-size: 28px; color: {SOFT}; }}
main {{ display: grid; grid-template-columns: 1fr 560px; gap: 36px; padding: 30px 48px 40px; }}
.strip {{ font-size: 17px; letter-spacing: 1px; text-transform: uppercase; color: #3a4743; padding-bottom: 14px;
          border-bottom: 2px solid {INK}; }}
h1 {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: 72px; line-height: 0.98;
      letter-spacing: -1.5px; margin-top: 34px; }}
.dark {{ background: {INK}; color: {PAPER}; padding: 26px 30px; display: flex; flex-direction: column; gap: 18px; }}
.kicker {{ color: {BRAND_DK}; font-weight: 600; font-size: 18px; letter-spacing: 2px; }}
.item {{ border-top: 1px solid {RULE_DK}; padding-top: 14px; }}
.name {{ font-family: Cond, sans-serif; font-weight: 700; font-size: 30px; }}
.num {{ font-weight: 600; font-size: 46px; color: {COUNT}; line-height: 1.05; }}
.big .num {{ font-size: 72px; }}
.ratio {{ font-weight: 600; font-size: 22px; color: {ABOVE_DK}; }}
.vs {{ font-size: 17px; color: {SOFT}; margin: 4px 0 8px; }}
.item:not(.big) {{ display: grid; grid-template-columns: auto 1fr; column-gap: 18px; align-items: baseline; }}
.item:not(.big) .name {{ grid-column: 1 / -1; font-size: 26px; }}
.item:not(.big) .num {{ font-size: 44px; }}
.item:not(.big) .vs {{ grid-column: 1 / -1; margin: 0; }}
</style></head><body>
<header><span class="mark">{e(title)}</span><span class="tag">{e(tagline)}</span></header>
<main>
  <section><div class="strip">MMWR week {cur['week']} · ending {e(ending)}</div>
  <h1>{head['above']} of {total} diseases are above baseline this week.</h1></section>
  <section class="dark"><div class="kicker">IN FOCUS</div>{cards}</section>
</main></body></html>"""


def screenshot(page_html: str, path: Path, width: int, height: int) -> Path | None:
    """Draw an HTML page with headless Chrome. Returns None when there's no Chrome or the shot fails."""
    path.parent.mkdir(parents=True, exist_ok=True)
    chrome = find_chrome()
    if not chrome:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.html"
        page.write_text(page_html, encoding="utf-8")
        try:
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                            "--force-device-scale-factor=1", f"--window-size={width},{height}", "--virtual-time-budget=3000",
                            "--allow-file-access-from-files", f"--user-data-dir={tmp}/profile",
                            f"--screenshot={path.resolve()}", page.as_uri()],
                           check=True, capture_output=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            return None
    return path if path.exists() and path.stat().st_size > 300 else None


def render(summary: dict, title: str, path: Path, tagline: str = "") -> Path:
    shot = screenshot(card_html(summary, title, tagline), path, 1200, 630)
    if shot and shot.stat().st_size > 10_000:
        return shot
    return render_matplotlib(summary, title, path)


def _fonts_css() -> str:
    font = lambda f: (FONTS / f).as_uri()
    return (f'@font-face {{ font-family: Mono; src: url("{font("FragmentMono-Regular.woff2")}"); font-weight: 400 700; }}\n'
            f'@font-face {{ font-family: Cond; src: url("{font("FamiljenGrotesk-Bold.woff2")}"); font-weight: 700; }}\n'
            f'@font-face {{ font-family: Serif; src: url("{font("LibreCaslonText-Italic.woff2")}"); font-style: italic; }}\n')


def swoosh_series() -> tuple[list, list, list, list]:
    """A made-up season for the brand images, drawn like a site panel: a winter-peaking baseline band with
    week-to-week jitter, its median, and this year's line dipping under the band in summer, then climbing out
    of it in late fall. Seeded, so the images are the same every build."""
    rnd = random.Random(47)
    n, now = 52, 46
    season = [0.62 + 0.22 * math.cos((i - 4) / n * 2 * math.pi) for i in range(n)]
    noise = lambda a: [rnd.gauss(0, a) for _ in range(n)]
    smooth = lambda v: [sum(v[max(0, i - 1):i + 2]) / len(v[max(0, i - 1):i + 2]) for i in range(n)]
    med = smooth([s + e for s, e in zip(season, noise(0.025))])
    width = smooth([0.10 + abs(e) for e in noise(0.05)])
    lo = [m - w * 0.9 for m, w in zip(med, width)]
    hi = [m + w * 1.1 for m, w in zip(med, width)]
    dip = lambda i: -0.3 * math.sin(math.pi * (i - 18) / 12) if 18 <= i <= 30 else 0
    cur = [med[i] + rnd.gauss(0, 0.035) + dip(i) + (0 if i < 36 else 0.62 * ((i - 36) / (now - 36)) ** 1.7)
           for i in range(now + 1)]
    return lo, hi, med, cur


def swoosh_svg(w: int, h: int, k: float) -> str:
    lo, hi, med, cur = swoosh_series()
    n = len(lo)
    top, bot = max(max(hi), max(cur)) * 1.04, min(min(lo), min(cur)) * 0.9
    x = lambda i: i * w / (n - 1)
    y = lambda v: h * (top - v) / (top - bot)
    pts = lambda vs, i0=0: " ".join(f"{x(i0 + i):.1f},{y(v):.1f}" for i, v in enumerate(vs))
    band = pts(hi) + " " + " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in reversed(list(enumerate(lo))))
    ticks = "".join(f'<text x="{x(round(m * 52 / 12)):.0f}" y="{h + 34 * k:.0f}" fill="{MED_DK}" font-size="{20 * k:.0f}" '
                    f'font-family="Mono, monospace">{lab}</text>' for m, lab in [(0, "Jan"), (3, "Apr"), (6, "Jul"), (9, "Oct")])
    # this year's line takes its status color, a stretch at a time: steel under the band, rose over it
    state = lambda i: "above" if cur[i] > hi[i] else "below" if cur[i] < lo[i] else "within"
    color = {"above": ABOVE_DK, "below": BELOW_DK, "within": PAPER}
    runs, start = [], 0
    for i in range(1, len(cur) + 1):
        if i == len(cur) or state(i) != state(start):
            runs.append((state(start), max(start - 1, 0), i))
            start = i
    line = "".join(f'<polyline points="{pts(cur[a:b], a)}" fill="none" stroke="{color[st]}" stroke-width="{6 * k:.1f}" '
                   f'stroke-linejoin="round" stroke-linecap="round"/>' for st, a, b in runs)
    return (f'<svg width="{w}" height="{h + 44 * k:.0f}" overflow="visible">'
            f'<polygon points="{band}" fill="{BAND_DK}"/>'
            f'<polyline points="{pts(med)}" fill="none" stroke="{MED_DK}" stroke-width="{2 * k:.1f}" stroke-dasharray="{7 * k:.0f} {7 * k:.0f}"/>'
            f'<line x1="0" x2="{w}" y1="{h}" y2="{h}" stroke="{RULE_DK}" stroke-width="{2 * k:.1f}"/>{ticks}{line}'
            f'<circle cx="{x(len(cur) - 1):.1f}" cy="{y(cur[-1]):.1f}" r="{10 * k:.1f}" fill="{color[state(len(cur) - 1)]}"/></svg>')


def brand_html(title: str, tagline: str, url: str, width: int, height: int) -> str:
    """The brand card used for the shareable image and the default link preview: wordmark, tagline, address and
    the swoosh panel. Sizes are set for 1600x900 and scaled."""
    e = html.escape
    host = url.split("//", 1)[-1].rstrip("/")
    k = width / 1600
    chart_h = int(height - k * (60 + 184 * 0.9 + 14 + 52 * 1.3 + 40 + 46 + 44))
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_fonts_css()}* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: {width}px; height: {height}px; overflow: hidden; background: {INK}; color: {PAPER}; }}
body {{ padding: {60 * k:.0f}px {72 * k:.0f}px; position: relative; }}
.mark {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: {184 * k:.0f}px; letter-spacing: -0.025em; line-height: 0.9; }}
.tag {{ font-family: Serif, Georgia, serif; font-style: italic; font-size: {52 * k:.0f}px; color: {SOFT}; margin-top: {14 * k:.0f}px; }}
.url {{ position: absolute; right: {72 * k:.0f}px; top: {78 * k:.0f}px; font-family: Mono, monospace; font-size: {30 * k:.0f}px; color: {MUTED}; }}
.chart {{ position: absolute; left: {72 * k:.0f}px; right: {72 * k:.0f}px; bottom: {46 * k:.0f}px; }}
</style></head><body>
<div class="mark">{e(title)}</div><div class="tag">{e(tagline)}</div>
<div class="url">{e(host)}</div>
<div class="chart">{swoosh_svg(int(width - 144 * k), chart_h, k)}</div>
</body></html>"""


def render_brand(img_dir: Path, title: str, tagline: str, url: str) -> list[Path]:
    """Redraw the brand images with the site's fonts: the default link preview (1200x630), the shareable image
    (1600x900) and the home-screen icon (from icon.svg, the larger dip-and-spike mark; favicon.svg is the
    simpler one for browser tabs). Leaves the committed files alone without Chrome."""
    made = []
    for name, w, h in (("og-default.png", 1200, 630), ("share.png", 1600, 900)):
        if screenshot(brand_html(title, tagline, url, w, h), img_dir / name, w, h):
            made.append(img_dir / name)
    svg = (img_dir / "icon.svg").read_text(encoding="utf-8")
    svg = svg.replace('rx="7"', 'rx="0"', 1)   # iOS rounds the corners itself
    # Chrome won't open a window as small as 180px, so draw at 3x and scale down (Pillow comes with matplotlib)
    icon = ('<!doctype html><html><head><style>*{margin:0}html,body{width:540px;height:540px;overflow:hidden;background:#f2c744}'
            'svg{width:540px;height:540px;display:block}</style></head><body>' + svg + '</body></html>')
    big = img_dir / "apple-touch-icon@3x.png"
    if screenshot(icon, big, 540, 540):
        from PIL import Image
        Image.open(big).convert("RGB").resize((180, 180), Image.LANCZOS).save(img_dir / "apple-touch-icon.png")
        big.unlink()
        made.append(img_dir / "apple-touch-icon.png")
    return made


def render_matplotlib(summary: dict, title: str, path: Path) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path.parent.mkdir(parents=True, exist_ok=True)
    cur, head = summary["current"], summary["headline"]
    names = {d["id"]: d["name"] for d in summary["diseases"]}
    us = summary["results"].get("US", {})
    rows = [(names[k], v) for k, v in us.items() if v.get("ratio")]
    rows.sort(key=lambda r: abs(math.log2(r[1]["ratio"])), reverse=True)
    rows = rows[:8]

    fig = plt.figure(figsize=(12, 6.3), dpi=100, facecolor=PAPER)
    fig.text(0.05, 0.9, f"{title.upper()}  ·  BASELINE  ·  MMWR WEEK {cur['week']}, {cur['year']}",
             fontsize=13, family="monospace", color=INK, weight="bold")
    label = "SAMPLE DATA" if summary.get("sample") else f"week ending {cur['week_ending']}"
    fig.text(0.05, 0.75, f"{head['above']} of {head['total'] - head.get('other', 0)} diseases above baseline",
             fontsize=30, color=INK, weight="bold")
    fig.text(0.05, 0.69, f"Last 4 weeks vs. the same weeks in {', '.join(map(str, summary['baseline_years']))} · {label}",
             fontsize=13, color="#566661")

    ax = fig.add_axes([0.32, 0.08, 0.6, 0.55], facecolor=PAPER)
    for i, (name, r) in enumerate(rows):
        y = len(rows) - 1 - i
        lo, hi = math.log2(max(r["lo"] or 0.25, 0.25)), math.log2(min(r["hi"] or 4, 4))
        ax.add_patch(plt.Rectangle((lo, y - 0.38), hi - lo, 0.76, color=BAND, lw=0))
        x = max(min(math.log2(r["ratio"]), 2), -2)
        color = ABOVE if r["status"] == "above" else BELOW if r["status"] == "below" else GREY
        ax.add_patch(plt.Rectangle((min(0, x), y - 0.2), abs(x) or 0.02, 0.4, color=color, lw=0))
        fig.text(0.05, 0.08 + 0.55 * (y + 0.5) / max(len(rows), 1) - 0.012, name[:28], fontsize=14, color=INK)
        ax.text(2.05, y, f"{r['ratio']:.1f}×", va="center", fontsize=13, family="monospace",
                color=color if color != GREY else INK, weight="bold")
    ax.axvline(0, color=INK, lw=2)
    ax.set_xlim(-2, 2.5)
    ax.set_ylim(-0.6, max(len(rows), 1) - 0.4)
    ax.set_xticks([-2, -1, 0, 1, 2], ["0.25×", "0.5×", "1×", "2×", "4×"], family="monospace", fontsize=11)
    ax.set_yticks([])
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(INK)
    fig.savefig(path, facecolor=PAPER)
    plt.close(fig)
    return path


PAST_DK = "#59645f"   # past years on a write-up's card


def _story_chart(rows: list, average: bool) -> str:
    """The write-up's chart for its card: past years gray, the one in question in color. rows: (label, value, marked)."""
    w, h = 1056, 270
    top = max(v for _, v, _ in rows) or 1
    text = lambda x, y, s, fill=PAPER, anchor="middle", size=26: (
        f'<text x="{x:.1f}" y="{y:.1f}" fill="{fill}" font-family="Mono, monospace" font-size="{size}" text-anchor="{anchor}">{html.escape(s)}</text>')
    if len(rows) < 6 or not all(r[0].isdigit() and len(r[0]) == 4 for r in rows):   # one labeled bar per row
        step, out = h / len(rows), ""
        for i, (k, v, marked) in enumerate(rows):
            y = i * step
            out += (text(0, y + 24, k, PAPER if marked else MUTED, "start", 24) + text(w, y + 24, f"{v:,}", PAPER if marked else MUTED, "end", 24)
                    + f'<rect x="0" y="{y + 34:.1f}" width="{max(v / top * w, 3):.1f}" height="{min(step - 46, 26):.1f}" fill="{COUNT if marked else PAST_DK}"/>')
        return f'<svg width="{w}" height="{h}">{out}</svg>'
    n, base, head = len(rows), h - 34, 30
    bw = w / n
    y = lambda v: base - v / top * (base - head)
    out = "".join(f'<rect x="{i * bw + 2:.1f}" y="{y(v):.1f}" width="{bw - 4:.1f}" height="{base - y(v):.1f}" fill="{COUNT if m else PAST_DK}"/>'
                  for i, (_, v, m) in enumerate(rows))
    out += f'<line x1="0" x2="{w}" y1="{base}" y2="{base}" stroke="{RULE_DK}" stroke-width="2"/>'
    marked = [i for i, r in enumerate(rows) if r[2]]
    past = [(i, r[1]) for i, r in enumerate(rows) if not r[2]]
    mean = round(sum(v for _, v in past) / len(past)) if average and past else 0
    named = set(marked) | ({max(past, key=lambda t: t[1])[0]} if past else set())
    # the first year too, and every value and year when there is room
    years = set(range(n)) if n <= 12 else named | {0}
    for i in sorted(years):
        if i not in named and any(abs(i - j) * bw < 90 for j in named) and n > 12:
            continue
        x, a = (0, "start") if i * bw + bw / 2 < 40 else (w, "end") if i * bw + bw / 2 > w - 40 else (i * bw + bw / 2, "middle")
        if n <= 12:
            x, a = i * bw + bw / 2, "middle"
        out += text(x, h - 6, rows[i][0], PAPER if i in marked else MUTED, a, 24)
        if i in named:
            ty = y(rows[i][1]) - 9
            if mean and ty - 26 < y(mean) < ty + 8:   # the average line would run through it, so it goes in the bar
                out += text(x, ty + 40, f"{rows[i][1]:,}", INK if i in marked else PAPER, a)
            else:
                out += text(x, ty, f"{rows[i][1]:,}", PAPER if i in marked else MUTED, a)
    if mean:
        # its label goes over the run of bars that stay under the line, where there is empty space
        low = [i for i, v in past if y(v) > y(mean) + 34]
        x = (sum(low) / len(low) + .5) * bw if low else w / 2
        out += (f'<line x1="0" x2="{w}" y1="{y(mean):.1f}" y2="{y(mean):.1f}" stroke="{PAPER}" stroke-width="3" stroke-dasharray="11 8"/>'
                + text(x, y(mean) - 13, f"average {mean:,}"))
    return f'<svg width="{w}" height="{h}">{out}</svg>'


def story_card_html(title: str, url: str, heading: str, s: dict, first: str) -> str:
    """Link preview for an Is this normal? write-up: the question, the place, the answer, then its chart, or its
    first sentence when it has none."""
    e = html.escape
    host = url.split("//", 1)[-1].rstrip("/")
    low = _story_chart(s["chart"], s["average"]) if s["chart"] else f'<p class="first">{e(first)}</p>'
    size = 58 if len(s["answer"]) <= 24 else 46
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_fonts_css()}* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: 1200px; height: 630px; overflow: hidden; background: {INK}; color: {PAPER}; }}
body {{ padding: 40px 72px; position: relative; }}
.top {{ display: flex; justify-content: space-between; align-items: baseline; font-family: Mono, monospace; font-size: 22px; }}
.brand, .name, .answer, .first {{ font-family: Cond, Arial, sans-serif; font-weight: 700; letter-spacing: -0.02em; }}
.brand {{ font-size: 34px; }}
.url {{ color: {MUTED}; }}
.name {{ font-size: 60px; line-height: 1.15; margin-top: 20px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.q {{ font-family: Mono, monospace; font-size: 28px; color: {MUTED}; margin-top: 4px; }}
.answer {{ font-size: {size}px; line-height: 1.15; color: {COUNT}; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.low {{ position: absolute; left: 72px; right: 72px; bottom: 34px; }}
.first {{ font-size: {64 if len(first) <= 90 else 50}px; line-height: 1.15; border-top: 2px solid {RULE_DK}; padding-top: 34px; height: 288px; }}
</style></head><body>
<div class="top"><span class="brand">{e(title)}</span><span class="url">{e(host)}</span></div>
<div class="name">{e(s["title"])}</div><div class="q">{e(heading)}</div><div class="answer">{e(s["answer"])}</div>
<div class="low">{low}</div>
</body></html>"""


def disease_card_html(title: str, url: str, name: str, line: str, status: str, season: dict | None = None,
                      weekly: list | None = None) -> str:
    """Link preview for a disease page, in the same dark style as the brand card: wordmark, the disease, where it
    stands, and its real chart (baseline band and this year's line, or weekly bars for watchlist diseases)."""
    e = html.escape
    host = url.split("//", 1)[-1].rstrip("/")
    color = {"above": ABOVE_DK, "below": BELOW_DK}.get(status, PAPER)
    w, h = 1056, 300
    if season:
        vals = [v for v in season["band_hi"] + season["this_year"] if v is not None]
        top = max(vals or [1]) * 1.06 or 1
        n = len(season["band_hi"])
        x = lambda i: i * w / max(n - 1, 1)
        y = lambda v: h - v / top * h
        def path(vs):
            out, pen = [], False
            for i, v in enumerate(vs):
                if v is None:
                    pen = False
                    continue
                out.append(("L" if pen else "M") + f"{x(i):.1f},{y(v):.1f}")
                pen = True
            return " ".join(out)
        idx = [i for i in range(n) if season["band_lo"][i] is not None and season["band_hi"][i] is not None]
        band = ("M" + " L".join(f"{x(i):.1f},{y(season['band_hi'][i]):.1f}" for i in idx) + " L"
                + " L".join(f"{x(i):.1f},{y(season['band_lo'][i]):.1f}" for i in reversed(idx)) + " Z") if idx else ""
        chart = (f'<svg width="{w}" height="{h}"><path d="{band}" fill="{BAND_DK}"/>'
                 f'<path d="{path(season["median"])}" fill="none" stroke="{MED_DK}" stroke-width="2" stroke-dasharray="7 7"/>'
                 f'<path d="{path(season["this_year"])}" fill="none" stroke="{color}" stroke-width="5" stroke-linejoin="round" '
                 f'stroke-linecap="round"/></svg>')
    else:
        vals = weekly or []
        top = max([v for v in vals if v] or [1])
        bw = w / max(len(vals), 1)
        chart = (f'<svg width="{w}" height="{h}">' + "".join(
            f'<rect x="{i * bw + 2:.1f}" y="{h - v / top * h:.1f}" width="{bw - 4:.1f}" height="{v / top * h:.1f}" fill="{COUNT}"/>'
            for i, v in enumerate(vals) if v) + f'<line x1="0" x2="{w}" y1="{h}" y2="{h}" stroke="{RULE_DK}" stroke-width="2"/></svg>')
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_fonts_css()}* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: 1200px; height: 630px; overflow: hidden; background: {INK}; color: {PAPER}; }}
body {{ padding: 44px 72px; position: relative; }}
.top {{ display: flex; justify-content: space-between; align-items: baseline; font-family: Mono, monospace; font-size: 22px; }}
.brand {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: 34px; letter-spacing: -0.02em; }}
.url {{ color: {MUTED}; }}
.name {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: 84px; letter-spacing: -0.025em; line-height: 1; margin-top: 30px;
         white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.line {{ font-family: Mono, monospace; font-size: 28px; color: {color}; margin-top: 12px; }}
.chart {{ position: absolute; left: 72px; bottom: 40px; }}
</style></head><body>
<div class="top"><span class="brand">{e(title)}</span><span class="url">{e(host)}</span></div>
<div class="name">{e(name)}</div><div class="line">{e(line)}</div>
<div class="chart">{chart}</div>
</body></html>"""
