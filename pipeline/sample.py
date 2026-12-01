"""Synthetic data for local development. Everything here is fake and labeled SAMPLE."""
from __future__ import annotations

import datetime as dt
import math
import random

from . import content, nndss
from .common import AREAS, CONFIG, SAMPLE, load_json, mmwr_week_of, mmwr_weeks_in_year, now_utc, write_json

# (peak week, seasonal amplitude, national weekly baseline, 2026 multiplier)
SHAPES = {
    "pertussis": (36, 0.5, 90, 2.4), "salmonellosis": (31, 1.2, 420, 1.1),
    "campylobacteriosis": (28, 0.8, 700, 0.95), "stec": (31, 1.4, 110, 0.55),
    "shigellosis": (33, 0.4, 150, 1.0), "cryptosporidiosis": (33, 2.0, 80, 1.05),
    "giardiasis": (30, 0.5, 130, 0.9), "legionellosis": (32, 1.6, 50, 1.35),
    "ipd": (2, 1.0, 160, 1.05), "mumps": (14, 0.5, 2, 0.8), "measles": (12, 0.6, 4, 9.0),
}


def poisson(rng: random.Random, lam: float) -> int:
    if lam > 50:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    l, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


def synthetic_rows(cfg: dict, current: tuple[int, int], seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    shares = {code: rng.uniform(0.004, 0.06) for code, _, _ in AREAS if code != "US"}
    total = sum(shares.values())
    shares = {k: v / total for k, v in shares.items()}
    raw_names = {code: key.title() for code, key, _ in AREAS}
    raw_names["US"] = "U.S. Residents"
    rows = []
    for d in cfg["diseases"]:
        peak, amp, base, mult = SHAPES.get(d["id"], (30, 0.8, 50, 1.0))
        for year in range(cfg["first_year"], current[0] + 1):
            last = current[1] if year == current[0] else mmwr_weeks_in_year(year)
            growth = 1 + 0.06 * (year - cfg["first_year"])
            for week in range(1, last + 1):
                dist = min(abs(week - peak), 52 - abs(week - peak))
                lam = base * growth * (1 + amp * math.exp(-(dist ** 2) / (2 * 7 ** 2)))
                if year == current[0] and week > current[1] - 10:
                    lam *= mult
                state_counts = {c: poisson(rng, lam * s) for c, s in shares.items()}
                state_counts["US"] = sum(state_counts.values())
                for code, n in state_counts.items():
                    row = {"states": raw_names[code], "year": str(year), "week": str(week),
                           "label": nndss.labels_for(d, year)[0]}
                    if n == 0:
                        row["m1_flag"] = "-"
                    else:
                        row["m1"] = str(n)
                    rows.append(row)
    for i, w in enumerate(cfg.get("watchlist", [])):
        level = [3.0, 1.5, 0.4, 0.1][min(i, 3)] if i < 6 else 0.0
        ytd, prev = 0, 0
        for week in range(1, current[1] + 1):
            n = poisson(rng, level * (8 if w["id"] == "measles" and week > 20 else 1))
            ytd += n
            prev += poisson(rng, level)
            row = {"states": "U.S. Residents", "year": str(current[0]), "week": str(week),
                   "label": nndss.labels_for(w, current[0])[0], "m3": str(ytd), "m4": str(prev)}
            row.update({"m1": str(n)} if n else {"m1_flag": "-"})
            rows.append(row)
            if week == current[1] and ytd:
                rows.append({"states": "Texas", "year": str(current[0]), "week": str(week),
                             "label": row["label"], "m3": str(ytd // 2), "m1_flag": "-"})
    return rows


NOTE = """issue: 0
date: {date}
---
SAMPLE DATA. Every number on this page is synthetic and exists only to preview the layout.

Run `make data` to pull real CDC NNDSS data, then `make site` to rebuild.
"""


def sample_content(folder):
    (folder / "emerging").mkdir(parents=True, exist_ok=True)
    (folder / "note.md").write_text(NOTE.format(date=dt.date.today().isoformat()), encoding="utf-8")
    blocks = [f"https://example.org/paper-{i}\ntitle: Sample paper title {i + 1}\njournal: {j}\n"
              f"added: {(dt.date.today() - dt.timedelta(days=3 * i)).isoformat()}\nwhy: Sample: why it matters.\n"
              f"pathogen: Pathogen\nplace: Country\ntype: Study type\n"
              for i, j in enumerate(("Emerging Infectious Diseases", "Lancet Infectious Diseases",
                                     "Clinical Infectious Diseases", "Eurosurveillance",
                                     "Journal of Infectious Diseases", "MMWR", "medRxiv"))]
    (folder / "papers.md").write_text("\n".join(blocks), encoding="utf-8")
    today = dt.date.today()
    events = [("sample-growing", "Sample pathogen A", "Country A", "international", [3, 5, 9, 14, 22, 31, 45, 60]),
              ("sample-slowing", "Sample pathogen B", "Region B", "international", [20, 35, 40, 38, 30, 21, 14, 9]),
              ("sample-holding", "Sample pathogen C", "State C", "united states", [4, 5, 4, 6, 5, 5, 6, 5])]
    cfg = {"growth_threshold": 0.2, "events": []}
    for eid, pathogen, place, scope, weekly in events:
        start = today - dt.timedelta(weeks=len(weekly))
        cfg["events"].append({"id": eid, "pathogen": pathogen, "place": place, "scope": scope,
                              "declared": start.isoformat(), "active": True,
                              "what_it_means": "Sample text about what this means for the US.",
                              "source_name": "Sample source", "source_url": "https://example.org/"})
        cum, lines = 0, ["date,cum_cases,cum_deaths,source_url"]
        for i, n in enumerate(weekly):
            cum += n
            lines.append(f"{(start + dt.timedelta(weeks=i + 1)).isoformat()},{cum},{cum // 10},https://example.org/")
        (folder / "emerging" / f"{eid}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    cfg["events"].append({"id": "sample-ended", "pathogen": "Sample pathogen D", "place": "Country D",
                          "active": False, "ended": (today - dt.timedelta(days=20)).isoformat()})
    write_json(folder / "emerging" / "events.json", cfg)


def sample_news(out_dir):
    now = now_utc()
    kinds = [("official", "WHO Disease Outbreak News"), ("news", "CIDRAP"), ("official", "CDC Emergency Preparedness"),
             ("news", "CIDRAP"), ("official", "ECDC threats reports"), ("news", "CIDRAP")]
    write_json(out_dir / "news.json", [
        {"id": f"sample{i}", "title": f"Sample headline {i + 1} about an outbreak", "url": "https://example.org/",
         "domain": "example.org", "outlet": src, "tier": "agency" if kind == "official" else "national",
         "published_at": (now - dt.timedelta(days=i)).isoformat(), "pathogens": ["Sample disease"],
         "location": "Sample place", "score": 9 - i, "is_novel": i % 3 == 0, "related": i % 3,
         "score_reasons": [], "ref": "Sample reference point" if i % 2 == 0 else ""}
        for i, (kind, src) in enumerate(kinds)])


def run() -> None:
    cfg = load_json(CONFIG / "baseline.json")
    today = dt.date.today()
    current = mmwr_week_of(today - dt.timedelta(days=14))
    rows = synthetic_rows(cfg, current)
    series = nndss.build_series(rows, cfg)
    summary, area_files = nndss.compute(series, cfg, sample=True, rows=rows)
    out_dir = SAMPLE / "processed"
    nndss.write_outputs(summary, area_files, out_dir)
    content_dir = SAMPLE / "content"
    sample_content(content_dir)
    content.run(out_dir=out_dir, content_dir=content_dir)
    sample_news(out_dir)
