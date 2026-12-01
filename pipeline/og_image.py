"""Social card (Open Graph) image: this week's Figure 1 as a 1200x630 PNG.

Bluesky and other sites copy the card image when a link is posted, so each
week gets its own file name and every new post shows that week's chart.
"""
from __future__ import annotations

import math
from pathlib import Path

INK, PAPER, BAND, GREY = "#0E0E0E", "#F1F0EA", "#DDDAD0", "#8C897F"
ABOVE, BELOW = "#E2551F", "#1E4FB8"


def render(summary: dict, title: str, path: Path) -> Path:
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
