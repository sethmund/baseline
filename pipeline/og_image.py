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
import shutil
import subprocess
import tempfile
from pathlib import Path

INK, PAPER, BAND, GREY = "#0E0E0E", "#F1F0EA", "#DDDAD0", "#8C897F"
ABOVE, BELOW = "#E2551F", "#1E4FB8"
HOT = "#F2804F"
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
    for w in summary.get("watchlist", []):
        if w.get("ytd") and not w.get("off_chart"):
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
                    f'height="{v / top * height:.1f}" fill="{HOT}"/>' for i, v in enumerate(vals) if v)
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
.tag {{ font-family: Serif, Georgia, serif; font-style: italic; font-size: 28px; color: #d8d6ce; }}
main {{ display: grid; grid-template-columns: 1fr 560px; gap: 36px; padding: 30px 48px 40px; }}
.strip {{ font-size: 17px; letter-spacing: 1px; text-transform: uppercase; color: #3d3b36; padding-bottom: 14px;
          border-bottom: 2px solid {INK}; }}
h1 {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: 72px; line-height: 0.98;
      letter-spacing: -1.5px; margin-top: 34px; }}
.dark {{ background: {INK}; color: {PAPER}; padding: 26px 30px; display: flex; flex-direction: column; gap: 18px; }}
.kicker {{ color: {HOT}; font-weight: 600; font-size: 18px; letter-spacing: 2px; }}
.item {{ border-top: 1px solid #3a3a38; padding-top: 14px; }}
.name {{ font-family: Cond, sans-serif; font-weight: 700; font-size: 30px; }}
.num {{ font-weight: 600; font-size: 46px; color: {HOT}; line-height: 1.05; }}
.big .num {{ font-size: 72px; }}
.ratio {{ font-weight: 600; font-size: 22px; color: {HOT}; }}
.vs {{ font-size: 17px; color: #c9c7be; margin: 4px 0 8px; }}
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


def baseline_motif(width: int, height: int) -> str:
    """The site's chart in miniature: a baseline band, its median, and this year's line climbing out of it.
    Drawn from fixed curves, not data, so the brand images don't change week to week."""
    n = 52
    xs = [i * width / (n - 1) for i in range(n)]
    mid = [0.55 + 0.18 * math.sin(i / n * 2 * math.pi + 2.2) for i in range(n)]
    lo = [m - 0.10 for m in mid]
    hi = [m + 0.12 for m in mid]
    cur = [mid[i] + (0.02 * math.sin(i * 1.7) if i < 34 else 0.03 + 0.52 * ((i - 34) / 17) ** 1.5) for i in range(n)]
    top, bottom = max(max(hi), max(cur)), min(lo)
    y = lambda v: 6 + (height - 12) * (top - v) / (top - bottom)   # fill the box, a few px of room for the line
    band = " ".join(f"{x:.1f},{y(v):.1f}" for x, v in zip(xs, hi)) + " " + \
        " ".join(f"{x:.1f},{y(v):.1f}" for x, v in zip(reversed(xs), reversed(lo)))
    line = lambda vs: " ".join(f"{x:.1f},{y(v):.1f}" for x, v in zip(xs, vs))
    return (f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">'
            f'<polygon points="{band}" fill="#2a2a28"/>'
            f'<polyline points="{line(mid)}" fill="none" stroke="#8c897f" stroke-width="2" stroke-dasharray="6 6"/>'
            f'<polyline points="{line(cur)}" fill="none" stroke="{HOT}" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/>'
            '</svg>')


def brand_html(title: str, tagline: str, url: str, width: int, height: int) -> str:
    """The plain brand card: wordmark, tagline, address, and the baseline motif. Used for the default link
    preview and the shareable image."""
    e = html.escape
    font = lambda f: (FONTS / f).as_uri()
    host = url.split("//", 1)[-1].rstrip("/")
    k = width / 1600   # sizes are set for 1600 wide and scaled
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face {{ font-family: Mono; src: url("{font('FragmentMono-Regular.woff2')}"); }}
@font-face {{ font-family: Cond; src: url("{font('FamiljenGrotesk-Bold.woff2')}"); font-weight: 700; }}
@font-face {{ font-family: Serif; src: url("{font('LibreCaslonText-Italic.woff2')}"); font-style: italic; }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: {width}px; height: {height}px; overflow: hidden; background: {INK}; color: {PAPER}; }}
body {{ position: relative; padding: {k * 64:.0f}px {k * 76:.0f}px; }}
.mark {{ font-family: Cond, Arial, sans-serif; font-weight: 700; font-size: {k * 190:.0f}px; letter-spacing: -0.02em; line-height: 0.95; }}
.tag {{ font-family: Serif, Georgia, serif; font-style: italic; font-size: {k * 58:.0f}px; color: #d8d6ce; margin-top: {k * 14:.0f}px; }}
.url {{ position: absolute; right: {k * 76:.0f}px; top: {k * 76:.0f}px; font-family: Mono, monospace; font-size: {k * 36:.0f}px; color: {HOT}; }}
.motif {{ position: absolute; left: 0; bottom: {k * 24:.0f}px; }}
</style></head><body>
<div class="motif">{baseline_motif(width, int(height * 0.66))}</div>
<div class="mark">{e(title)}</div>
<div class="tag">{e(tagline)}</div>
<div class="url">{e(host)}</div>
</body></html>"""


def render_brand(img_dir: Path, title: str, tagline: str, url: str) -> list[Path]:
    """Redraw the static brand images with the site's fonts: the default link preview (1200x630), a shareable
    image (1600x900) and the home-screen icon (from favicon.svg). Leaves the committed files alone without Chrome."""
    made = []
    for name, w, h in (("og-default.png", 1200, 630), ("share.png", 1600, 900)):
        if screenshot(brand_html(title, tagline, url, w, h), img_dir / name, w, h):
            made.append(img_dir / name)
    svg = (img_dir / "favicon.svg").read_text(encoding="utf-8")
    svg = svg.replace('rx="4"', 'rx="0"')   # iOS rounds the corners itself
    # Chrome won't open a window as small as 180px, so draw at 3x and scale down (Pillow comes with matplotlib)
    icon = ('<!doctype html><html><head><style>*{margin:0}html,body{width:540px;height:540px;overflow:hidden;background:#0e0e0e}'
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
             fontsize=13, color="#444444")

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
