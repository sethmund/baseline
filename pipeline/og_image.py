"""Social card (Open Graph) image, 1200x630 PNG: the site header, this week's headline and Off the chart.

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
    """The same items the homepage shows under Off the chart, in the same order."""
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
        cards = '<div class="vs">Nothing off the chart this week.</div>'
    font = lambda f: (FONTS / f).as_uri()
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face {{ font-family: Mono; src: url("{font('IBMPlexMono-Regular.woff2')}"); font-weight: 400; }}
@font-face {{ font-family: Mono; src: url("{font('IBMPlexMono-SemiBold.woff2')}"); font-weight: 600; }}
@font-face {{ font-family: Cond; src: url("{font('IBMPlexSansCondensed-Bold.woff2')}"); font-weight: 700; }}
@font-face {{ font-family: Serif; src: url("{font('SourceSerif4-Italic.woff2')}"); font-style: italic; }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ width: 1200px; height: 630px; overflow: hidden; background: {PAPER}; color: {INK}; }}
body {{ display: grid; grid-template-rows: 96px 1fr; font-family: Mono, monospace; }}
header {{ background: {INK}; color: {PAPER}; display: flex; align-items: baseline; gap: 22px; padding: 22px 48px 0; }}
.mark {{ font-family: Cond, "Arial Narrow", sans-serif; font-weight: 700; font-size: 54px; letter-spacing: -1px; }}
.mark i {{ color: {HOT}; font-style: normal; }}
.tag {{ font-family: Serif, Georgia, serif; font-style: italic; font-size: 28px; color: #d8d6ce; }}
main {{ display: grid; grid-template-columns: 1fr 560px; gap: 36px; padding: 30px 48px 40px; }}
.strip {{ font-size: 17px; letter-spacing: 1px; text-transform: uppercase; color: #3d3b36; padding-bottom: 14px;
          border-bottom: 2px solid {INK}; }}
h1 {{ font-family: Cond, "Arial Narrow", sans-serif; font-weight: 700; font-size: 84px; line-height: 0.98;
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
<header><span class="mark">{e(title)}<i>.</i></span><span class="tag">{e(tagline)}</span></header>
<main>
  <section><div class="strip">MMWR week {cur['week']} · ending {e(ending)}</div>
  <h1>{head['above']} of {total} diseases are above baseline this week.</h1></section>
  <section class="dark"><div class="kicker">OFF THE CHART</div>{cards}</section>
</main></body></html>"""


def render(summary: dict, title: str, path: Path, tagline: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    chrome = find_chrome()
    if chrome:
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "card.html"
            page.write_text(card_html(summary, title, tagline), encoding="utf-8")
            try:
                subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                                "--force-device-scale-factor=1", "--window-size=1200,630", "--virtual-time-budget=3000",
                                "--allow-file-access-from-files", f"--user-data-dir={tmp}/profile",
                                f"--screenshot={path.resolve()}", page.as_uri()],
                               check=True, capture_output=True, timeout=60)
                if path.exists() and path.stat().st_size > 10_000:
                    return path
            except (subprocess.SubprocessError, OSError):
                pass
    return render_matplotlib(summary, title, path)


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
