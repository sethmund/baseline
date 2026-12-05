"""The Monday email: last week in US infectious disease, saved as a draft broadcast in Kit for Seth to send.

  python -m pipeline email             build it and save the draft in Kit (needs KIT_API_KEY)
  python -m pipeline email --dry-run   write site/email-preview.html instead

Built from what the pipeline already has: this week's baseline numbers, the In focus diseases, the week's note,
and the previous Monday-to-Sunday's top stories from the news archive.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import os
import urllib.request
from pathlib import Path

from .common import CONFIG, DATA, PROCESSED, SITE, USER_AGENT, load_json, now_utc

log = logging.getLogger(__name__)
ARCHIVE = DATA / "state" / "news_archive.json"
KIT_BROADCASTS = "https://api.kit.com/v4/broadcasts"
esc = html.escape

# Kit wraps the body in the account's email template, which adds the footer and unsubscribe link. Inline styles
# only: email clients ignore stylesheets.
INK, MUTED, HOT, BLUE, RULE = "#0e0e0e", "#6e6b62", "#c2410c", "#1e4fb8", "#dddad0"
P = f"margin:0 0 14px;font-size:16px;line-height:1.55;color:{INK};"
H2 = (f"margin:28px 0 10px;padding-top:12px;border-top:2px solid {INK};font-size:13px;letter-spacing:.06em;"
      f"text-transform:uppercase;color:{INK};")
LI = f"margin:0 0 10px;font-size:15px;line-height:1.45;color:{INK};"
SMALL = f"font-size:13px;color:{MUTED};"


def last_week(today: dt.date) -> tuple[dt.date, dt.date]:
    """The Monday-to-Sunday week before `today`'s week."""
    monday = today - dt.timedelta(days=today.weekday())
    return monday - dt.timedelta(days=7), monday - dt.timedelta(days=1)


def fmt_day(d: dt.date) -> str:
    return f"{d:%b} {d.day}"


def top_stories(archive: list, start: dt.date, end: dt.date, n_us: int = 8, n_world: int = 3) -> tuple[list, list]:
    """The week's highest-scored stories, US first. One story per pathogen and place, so a running outbreak
    doesn't fill the list."""
    week = [x for x in archive if start.isoformat() <= (x.get("published_at") or "")[:10] <= end.isoformat()
            and str(x.get("url", "")).startswith("https://")]
    week.sort(key=lambda x: -(x.get("score") or 0))
    us, world, seen = [], [], set()
    for x in week:
        key = (tuple(sorted(x.get("pathogens") or [])) or (x.get("title", "")[:40],), x.get("location") or "")
        if key in seen:
            continue
        seen.add(key)
        bucket = us if "us" in (x.get("score_reasons") or []) else world
        limit = n_us if bucket is us else n_world
        if len(bucket) < limit:
            bucket.append(x)
    return us, world


def story_li(x: dict) -> str:
    when = (x.get("published_at") or "")[:10]
    try:
        d = dt.date.fromisoformat(when)
        when = fmt_day(d)
    except ValueError:
        pass
    src = " · ".join(v for v in (x.get("outlet") or x.get("domain"), when) if v)
    return (f'<li style="{LI}"><a href="{esc(x["url"])}" style="color:{INK};font-weight:700;text-decoration:underline;">'
            f'{esc(x.get("title", ""))}</a><br><span style="{SMALL}">{esc(src)}</span></li>')


def build(data_dir: Path = PROCESSED, today: dt.date | None = None) -> dict:
    cfg = load_json(CONFIG / "site.json")
    base = cfg["base_url"].rstrip("/")
    today = today or now_utc().date()
    start, end = last_week(today)
    summary = load_json(data_dir / "baseline.json")
    us = load_json(data_dir / "areas" / "US.json")
    names = {d["id"]: d["name"] for d in summary["diseases"]}
    cur, head = summary["current"], summary["headline"]
    note = load_json(data_dir / "note.json") if (data_dir / "note.json").exists() else {}
    archive = load_json(ARCHIVE) if ARCHIVE.exists() else (load_json(data_dir / "news.json") or [])

    total = head["total"] - head.get("other", 0)
    lead = f'{head["above"]} of {total} tracked diseases are above baseline'
    week_url = f"{base}/week-{cur['year']}-{cur['week']:02d}.html"
    parts = [f'<p style="{SMALL}margin:0 0 18px;">{esc(fmt_day(start))} – {esc(fmt_day(end))} · '
             f'CDC data through MMWR week {cur["week"]}, ending {esc(fmt_day(dt.date.fromisoformat(cur["week_ending"])))}</p>']

    paras = note.get("paragraphs") or []
    if paras:
        parts += [f'<p style="{P}">{esc(p)}</p>' for p in paras]
        parts.append(f'<p style="{SMALL}margin:-4px 0 0;">— {esc(cfg.get("author", ""))}</p>')

    # baseline: what's above and below, by ratio
    res = us["results"]
    rows = [(k, r) for k, r in res.items() if r.get("ratio") and r.get("status") in ("above", "below")]
    above = sorted((x for x in rows if x[1]["status"] == "above"), key=lambda x: -x[1]["ratio"])
    below = sorted((x for x in rows if x[1]["status"] == "below"), key=lambda x: x[1]["ratio"])
    def line(k, r, color):
        return (f'<li style="{LI}"><a href="{base}/disease/{esc(k)}/" style="color:{INK};text-decoration:underline;">'
                f'{esc(names.get(k, k))}</a> <span style="color:{color};font-weight:700;">{r["ratio"]:.1f}×</span> '
                f'<span style="{SMALL}">{r.get("current", 0):,} in the last 4 weeks, {round(r.get("mean") or 0):,} usual</span></li>')
    parts.append(f'<h2 style="{H2}">Baseline</h2>')
    parts.append(f'<p style="{P}"><a href="{week_url}" style="color:{INK};font-weight:700;">{esc(lead)}</a> this week.</p>')
    if above:
        parts.append(f'<p style="{SMALL}margin:0 0 6px;">Above baseline</p><ul style="padding-left:18px;margin:0 0 12px;">'
                     + "".join(line(k, r, HOT) for k, r in above) + "</ul>")
    if below:
        parts.append(f'<p style="{SMALL}margin:0 0 6px;">Below baseline</p><ul style="padding-left:18px;margin:0 0 12px;">'
                     + "".join(line(k, r, BLUE) for k, r in below[:5]) + "</ul>")

    # In focus: the watchlist diseases far above last year, nationally or in a state
    focus = []
    prev = cur["year"] - 1
    for w in summary.get("watchlist", []):
        if not w.get("ytd"):
            continue
        if w.get("off_chart"):
            focus.append(f'<li style="{LI}"><a href="{base}/disease/{esc(w["id"])}/" style="color:{INK};font-weight:700;">'
                         f'{esc(w["name"])}</a>: {w["ytd"]:,} cases this year, {w.get("prev_ytd", 0):,} by this week of {prev}'
                         + (f' ({w["ratio"]}× last year)' if w.get("ratio") else "") + ".</li>")
        elif w.get("state_surges"):
            for s in w["state_surges"]:
                focus.append(f'<li style="{LI}"><a href="{base}/disease/{esc(w["id"])}/" style="color:{INK};font-weight:700;">'
                             f'{esc(w["name"])} in {esc(s["name"])}</a>: {s["ytd"]:,} cases this year, '
                             f'{s.get("prev_ytd", 0):,} by this week of {prev}.</li>')
    hc = [w for w in summary.get("watchlist", []) if w.get("high_consequence") and w.get("ytd") and not w.get("off_chart")]
    if focus or hc:
        parts.append(f'<h2 style="{H2}">In focus</h2>')
        if focus:
            parts.append('<ul style="padding-left:18px;margin:0 0 12px;">' + "".join(focus) + "</ul>")
        if hc:
            parts.append(f'<p style="{SMALL}">High priority, cases this year: '
                         + esc(" · ".join(f'{w["name"]} {w["ytd"]:,}' for w in hc)) + "</p>")

    us_news, world_news = top_stories(archive, start, end)
    if us_news:
        parts.append(f'<h2 style="{H2}">The week in the US</h2><ul style="padding-left:18px;margin:0;">'
                     + "".join(story_li(x) for x in us_news) + "</ul>")
    if world_news:
        parts.append(f'<h2 style="{H2}">Elsewhere</h2><ul style="padding-left:18px;margin:0;">'
                     + "".join(story_li(x) for x in world_news) + "</ul>")

    parts.append(f'<p style="{SMALL}margin-top:28px;"><a href="{base}/" style="color:{INK};">{esc(base.split("//")[-1])}</a>'
                 + (f' · <a href="{esc(cfg["links"]["bluesky"])}" style="color:{INK};">Bluesky</a>'
                    if cfg.get("links", {}).get("bluesky") else "") + "</p>")

    subject = f"The week in US infectious disease, {fmt_day(start)}–{fmt_day(end)}"
    preview = f"{lead}. " + (us_news[0]["title"] if us_news else "")
    return {"subject": subject, "preview_text": preview[:140], "content": "\n".join(parts),
            "description": f"Weekly recap, {start.isoformat()} to {end.isoformat()}"}


def save_draft(email: dict, api_key: str, opener=urllib.request.urlopen) -> dict:
    """Create the broadcast in Kit as a draft (send_at null): it isn't sent until Seth sends it."""
    body = {"subject": email["subject"], "preview_text": email["preview_text"], "content": email["content"],
            "description": email["description"], "public": False, "send_at": None}
    req = urllib.request.Request(KIT_BROADCASTS, data=json.dumps(body).encode(), method="POST",
                                 headers={"X-Kit-Api-Key": api_key, "Content-Type": "application/json",
                                          "Accept": "application/json", "User-Agent": USER_AGENT})
    with opener(req, timeout=60) as r:
        out = json.loads(r.read().decode())
    b = out.get("broadcast", out)
    log.info("email: Kit draft %s saved (%s)", b.get("id"), b.get("status", "?"))
    return b


def run(dry_run: bool = False, data_dir: Path = PROCESSED) -> dict:
    email = build(data_dir)
    if dry_run:
        SITE.mkdir(exist_ok=True)
        page = (f'<!doctype html><meta charset="utf-8"><title>{esc(email["subject"])}</title>'
                f'<body style="max-width:640px;margin:32px auto;padding:0 16px;font-family:Georgia,serif;">'
                f'<p style="{SMALL}">Subject: {esc(email["subject"])}<br>Preview: {esc(email["preview_text"])}</p>'
                f'{email["content"]}</body>')
        (SITE / "email-preview.html").write_text(page, encoding="utf-8")
        log.info("email: preview written to site/email-preview.html")
        return email
    key = os.environ.get("KIT_API_KEY", "").strip()
    if not key:
        log.warning("email: KIT_API_KEY not set; nothing saved")
        return email
    save_draft(email, key)
    return email
