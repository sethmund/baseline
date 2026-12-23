"""Is this normal? One page per write-up at normal/<slug>/, from content/stories/<slug>.md, and normal/ listing
them newest first. The numbers in a write-up are fixed when it's written: nothing here reads live case data."""
from __future__ import annotations

import datetime as dt
import html
import logging
import re
from pathlib import Path

from .common import CONTENT
from .disease_pages import links, news_for, news_html, share_btn

STORY_DIR = CONTENT / "stories"
HEADING = "Is this normal?"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
ROW = re.compile(r"^(.+?):\s*([\d,]+)\s*(\*?)$")
UPDATE = re.compile(r"^(\d{4}-\d{2}-\d{2}):\s*(.+)$")
log = logging.getLogger(__name__)
esc = html.escape


def day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d:%b} {d.day}, {d.year}"


def parse(text: str, slug: str = "") -> dict:
    """`key: value` lines, a `---`, the write-up, then optional `## Chart` (`label: number`, a trailing * marks the
    one the page is about) and `## Updates` (`2027-01-05: what changed`). A bad file raises ValueError."""
    head, sep, rest = text.partition("\n---")
    if not sep:
        raise ValueError(f"{slug}: no --- line under the header")
    meta = {}
    for line in head.splitlines():
        key, colon, value = line.partition(":")
        if colon:
            meta[key.strip().lower()] = value.strip()
    for key in ("title", "date", "answer"):
        if not meta.get(key):
            raise ValueError(f"{slug}: {key} is missing")
    day(meta["date"])   # a bad date raises ValueError
    parts = re.split(r"(?m)^## +(.+?)\s*$", rest)
    sections = {parts[i].lower(): parts[i + 1] for i in range(1, len(parts), 2)}
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", parts[0]) if p.strip(" -\n")]
    chart = []
    for line in filter(str.strip, sections.get("chart", "").splitlines()):
        m = ROW.match(line.strip())
        if not m:
            raise ValueError(f"{slug}: can't read chart line {line.strip()!r}")
        chart.append((m.group(1).strip(), int(m.group(2).replace(",", "")), bool(m.group(3))))
    updates = []
    for line in filter(str.strip, sections.get("updates", "").splitlines()):
        m = UPDATE.match(line.strip())
        if not m:
            raise ValueError(f"{slug}: can't read update line {line.strip()!r}")
        day(m.group(1))
        updates.append((m.group(1), m.group(2)))
    return {"slug": slug, "title": meta["title"], "date": meta["date"], "answer": meta["answer"],
            "diseases": [d.strip() for d in meta.get("disease", "").split(",") if d.strip()],
            "places": [p.strip() for p in meta.get("place", "").split(",") if p.strip()],
            "order": int(meta["order"]) if meta.get("order", "").isdigit() else 99,
            "draft": meta.get("draft", "").lower() in ("yes", "true"), "source": meta.get("source", ""),
            "chart_note": meta.get("chart_note", ""),
            "average": meta.get("average", "").lower() in ("yes", "true"), "bluesky": meta.get("bluesky", ""),
            "paragraphs": paragraphs, "chart": chart, "updates": sorted(updates, reverse=True)}


def load(folder: Path = STORY_DIR, drafts: bool = False) -> list[dict]:
    """Every write-up, newest first, same-day ones by `order`. Drafts only when asked. A file that can't be read is skipped with a warning,
    so a typo never stops the site from building."""
    out = []
    for f in sorted(folder.glob("*.md")):
        if not SLUG.match(f.stem):
            log.warning("story skipped: %s (use lowercase letters, numbers and dashes in the file name)", f.name)
            continue
        try:
            s = parse(f.read_text(encoding="utf-8"), f.stem)
        except ValueError as e:
            log.warning("story skipped: %s", e)
            continue
        if drafts or not s["draft"]:
            out.append(s)
    out.sort(key=lambda s: s["order"])   # same-day write-ups go by their order line
    return sorted(out, key=lambda s: s["date"], reverse=True)


def chart_html(rows: list, average: bool = False) -> str:
    """Columns when every label is a year, otherwise one labeled bar per row. average: a dashed line at the mean of
    the unmarked years."""
    if not rows:
        return ""
    top = max(v for _, v, _ in rows) or 1
    if len(rows) < 6 or not all(re.fullmatch(r"\d{4}", r[0]) for r in rows):
        return '<div class="st-bars">' + "".join(
            f'<div class="st-row"><span>{esc(k)}</span><span>{v:,}</span></div>'
            f'<svg class="st-bar" viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true">'
            f'<rect class="{"st-now" if now else "st-past"}" width="{max(v / top * 100, 0.4):.1f}" height="4"/></svg>'
            for k, v, now in rows) + "</div>"
    w, h, head, n = 360, 150, 20, len(rows)
    base, step = h - 18, 360 / n
    y = lambda v: base - v / top * (base - head)
    bars = "".join(f'<rect class="{"st-now" if now else "st-past"}" x="{i * step + .75:.1f}" y="{y(v):.1f}" '
                   f'width="{step - 1.5:.1f}" height="{base - y(v):.1f}"><title>{k}: {v:,}</title></rect>'
                   for i, (k, v, now) in enumerate(rows))
    # label the marked year and the highest other year, unless they'd sit on top of each other
    marked = [i for i, r in enumerate(rows) if r[2]]
    others = [i for i in range(n) if i not in marked and all(abs(i - m) * step > 60 for m in marked)]
    named = marked + ([max(others, key=lambda i: rows[i][1])] if others else [])
    text = ""
    for i in named:
        x = i * step + step / 2
        anchor, x = ("start", 0) if x < 24 else ("end", w) if x > w - 24 else ("middle", x)
        text += (f'<text class="st-tick" x="{x:.1f}" y="{y(rows[i][1]) - 5:.1f}" text-anchor="{anchor}">{rows[i][1]:,}</text>'
                 f'<text class="st-tick" x="{x:.1f}" y="{h - 4}" text-anchor="{anchor}">{rows[i][0]}</text>')
    if n <= 12 and min(v for _, v, _ in rows) / top * (base - head) > 20:   # room to put every number in its bar
        named = range(n)
        text = "".join(f'<text class="st-tick {"st-in-now" if now else "st-in"}" x="{(i + .5) * step:.1f}" y="{base - 6}" text-anchor="middle">{v:,}</text>'
                       f'<text class="st-tick" x="{(i + .5) * step:.1f}" y="{h - 4}" text-anchor="middle">{k}</text>'
                       for i, (k, v, now) in enumerate(rows))
    label = f"{rows[0][0]} to {rows[-1][0]}: " + ", ".join(f"{rows[i][1]:,} in {rows[i][0]}" for i in sorted(named))
    key = ""
    past = [r for r in rows if not r[2]]
    if average and past:
        mean = round(sum(v for _, v, _ in past) / len(past))
        text += f'<line class="st-avg" x1="0" x2="{w}" y1="{y(mean):.1f}" y2="{y(mean):.1f}"/>'
        name = f"{past[0][0]} to {past[-1][0]} average, {mean:,}"
        label += f"; {name}"
        key = f'<p class="st-key"><span class="lg-med"></span>{name}</p>'
    return (f'{key}<svg class="st-chart" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(label)}">{bars}'
            f'<line class="dz-grid" x1="0" x2="{w}" y1="{base}" y2="{base}"/>{text}</svg>')


def share_story(s: dict) -> str:
    return share_btn(f'/normal/{s["slug"]}/', f'{s["title"]}: {HEADING}')


def write_up(s: dict, tag: str = "h1", link: bool = False) -> str:
    title = f'<a href="/normal/{s["slug"]}/">{esc(s["title"])}</a>' if link else esc(s["title"])
    draft = '<p class="st-draft">Draft, not on the live site</p>' if s["draft"] else ""
    ups = "".join(f'<p class="st-update"><strong>Update, {day(d)}:</strong> {links(t)}</p>' for d, t in s["updates"])
    note = " ".join(x for x in (s["chart_note"], f'Source: {s["source"]}' if s["source"] else "") if x)
    chart = chart_html(s["chart"], s["average"])
    return (f'{draft}<{tag}>{title}</{tag}><p class="week-dek">{day(s["date"])}</p>'
            f'<p class="st-answer">{esc(s["answer"])}</p>{ups}'
            + "".join(f"<p>{links(p)}</p>" for p in s["paragraphs"])
            + (f'<figure class="st-fig">{chart}<p class="st-share">{share_story(s)}</p><figcaption>{links(note)}</figcaption></figure>' if chart else
               f'<p class="dz-sources">{links(note)}</p>' if note else ""))


def body(s: dict, names: dict, news: list, meta: dict) -> str:
    """names: disease id -> page name, for the diseases that have a page. meta: the disease's reference header."""
    more = [f'<a href="/disease/{esc(d)}/">{esc(names[d])} page</a>' for d in s["diseases"] if d in names]
    if re.fullmatch(r"https://bsky\.app/[^\s\"'<>]+", s["bluesky"]):
        more.append(f'<a href="{esc(s["bluesky"])}" rel="noopener noreferrer" target="_blank">Discuss on Bluesky</a>')
    if not s["chart"]:   # with a chart, Share sits under it: the chart is what the link preview shows
        more.append(share_story(s))
    items = [i for i in news if i.get("location") in s["places"]]
    first = s["diseases"][0] if s["diseases"] else ""
    coverage = news_html(news_for(meta, names.get(first, first), items, n=8)) if items and first else ""
    row = f'<p class="st-more">{" · ".join(more)}</p>' if more else ""
    return f'<p class="dz-crumb"><a href="/normal/">{HEADING}</a></p>{write_up(s)}{row}{coverage}'


def index_body(stories: list) -> str:
    return f"<h1>{HEADING}</h1>" + "".join(f'<section class="st-item">{write_up(s, "h2", True)}</section>' for s in stories)


def list_html(stories: list, heading: str = HEADING) -> str:
    """The short list on disease pages."""
    if not stories:
        return ""
    rows = "".join(f'<li><a href="/normal/{s["slug"]}/">{esc(s["title"])}</a> <span class="st-short">{esc(s["answer"])}</span>'
                   f'<span class="dz-src">{day(s["date"])}</span></li>' for s in stories)
    return f'<section class="st-list"><h2><a class="hlink" href="/normal/">{heading}</a></h2><ul class="dz-news-list">{rows}</ul></section>'


def first_sentence(s: dict, limit: int = 160) -> str:
    first = re.split(r"(?<=[.!?])\s+", " ".join(s["paragraphs"][:1]), maxsplit=1)[0]
    return first if len(first) <= limit else first[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def home_html(stories: list, author: str, shown: int = 3) -> str:
    """The write-ups under In the news on the home page. Empty when none are published, and the weekly note shows."""
    if not stories:
        return ""
    rows = "".join(f'<li><a href="/normal/{s["slug"]}/">{esc(s["title"])}</a><span class="st-short">{esc(s["answer"])}</span>'
                   f'<p>{esc(first_sentence(s))}</p></li>' for s in stories[:shown])
    more = f'<a class="note-more" href="/normal/">All write-ups ({len(stories)}) →</a>' if len(stories) > shown else ""
    return ('<div class="st-home" id="normal">'
            f'<h3><a class="hlink" href="/normal/">{HEADING}</a></h3>'
            f'<ul>{rows}</ul><p class="note-byline">{esc(author)}</p>{more}</div>')
