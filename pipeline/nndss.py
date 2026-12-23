"""Fetch CDC NNDSS weekly data and build the Baseline JSON files."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import urllib.parse
from collections import defaultdict
from pathlib import Path

from . import baseline_stats as bs
from .common import (AREA_NAMES, AREAS, CONFIG, PROCESSED, RAW, area_code, http_get, load_json,
                     mmwr_week_end, now_utc, write_if_changed, write_json, write_json_gz)

log = logging.getLogger(__name__)
PAGE = 50000
MISSING_FLAGS = {"U", "N", "NN", "NP", "NC"}


def labels_for(disease: dict, year: int) -> list[str]:
    """The NNDSS label(s) for a disease in a given year; several labels are added together."""
    labels = disease["labels"]
    value = labels.get(str(year), labels["default"])
    return [value] if isinstance(value, str) else list(value)


def norm_label(label: str) -> str:
    return " ".join(label.upper().split())


def soql_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def fetch_rows(cfg: dict, years: list[int]) -> list[dict]:
    """Pull the configured diseases for the given years from Socrata, paging as needed."""
    src = cfg["source"]
    labels = sorted({norm_label(lab) for d in cfg["diseases"] + cfg.get("watchlist", []) + cfg.get("other", [])
                     for y in years for lab in labels_for(d, y)})
    # some CDC labels hold a double space ("La Crosse  virus disease"), so collapse it before matching
    where = (f"year in({','.join(soql_quote(str(y)) for y in years)}) "
             f"AND upper(replace(label,'  ',' ')) in({','.join(soql_quote(lab) for lab in labels)})")
    headers = {"Accept": "application/json"}
    token = os.environ.get("SOCRATA_APP_TOKEN")
    if token:
        headers["X-App-Token"] = token
    rows: list[dict] = []
    offset = 0
    while True:
        params = {
            "$select": "states,year,week,label,m1,m1_flag,m3,m3_flag,m4,m4_flag",
            "$where": where,
            "$order": "year,week,label,states",
            "$limit": str(PAGE),
            "$offset": str(offset),
        }
        url = f"https://{src['domain']}/resource/{src['dataset']}.json?" + urllib.parse.urlencode(params)
        page = json.loads(http_get(url, headers=headers, timeout=120))
        if not isinstance(page, list):
            raise ValueError("unexpected Socrata response")
        rows.extend(page)
        log.info("fetched %d rows (offset %d)", len(page), offset)
        if len(page) < PAGE:
            return rows
        offset += PAGE


def parse_count(value, flag) -> int | None:
    """NNDSS cells: a number, '-' (no cases, i.e. 0), or a code meaning missing."""
    if value not in (None, ""):
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            return None
    flag = (flag or "").strip()
    if flag == "-":
        return 0
    return None


def build_series(rows: list[dict], cfg: dict):
    """series[disease_id][area_code][(year, week)] = count or None."""
    by_label: dict[tuple[str, int], str] = {}
    years = {int(r["year"]) for r in rows if r.get("year")}
    for d in cfg["diseases"]:
        for y in years:
            for lab in labels_for(d, y):
                by_label[(norm_label(lab), y)] = d["id"]
    series: dict = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        try:
            year, week = int(r["year"]), int(float(r["week"]))
        except (KeyError, TypeError, ValueError):
            continue
        did = by_label.get((norm_label(r.get("label", "")), year))
        code = area_code(r.get("states", ""))
        if did is None or code is None:
            continue
        value = parse_count(r.get("m1"), r.get("m1_flag"))
        cell = series[did][code]
        key = (year, week)
        # several labels can feed one disease (e.g. measles indigenous + imported):
        # add the reported parts, and stay missing only if every part is missing
        if key in cell and cell[key] is not None:
            cell[key] += value or 0
        else:
            cell[key] = value
    return series


def build_watchlist(rows: list[dict], cfg: dict, current: tuple[int, int], by_area: dict | None = None,
                    key: str = "watchlist") -> list[dict]:
    """Rare conditions: cases reported so far this year (CDC's cumulative count) vs the same point last year.
    When by_area is given, it is filled with each area's own numbers, {area: {disease: {ytd, prev_ytd, weekly}}},
    for the state picker on the disease pages. key picks the config list: "watchlist", or "other" for the
    notifiable conditions that only get a disease page and an index entry."""
    year, week = current
    conds = cfg.get(key, [])
    lookup = {norm_label(lab): w["id"] for w in conds for lab in labels_for(w, year)}
    n_weeks = bs.mmwr_weeks_in_year(year)
    acc: dict = {w["id"]: {"weekly": [None] * week, "ytd": {}, "prev_ytd": {}, "area_weekly": defaultdict(lambda: [None] * week)}
                 for w in conds}
    for r in rows:
        if r.get("year") != str(year):
            continue
        wid = lookup.get(norm_label(r.get("label", "")))
        code = area_code(r.get("states", ""))
        if wid is None or code is None:
            continue
        try:
            wk = int(float(r["week"]))
        except (KeyError, TypeError, ValueError):
            continue
        a = acc[wid]
        if 1 <= wk <= week:
            v = parse_count(r.get("m1"), r.get("m1_flag"))
            if v is not None:
                series = a["weekly"] if code == "US" else a["area_weekly"][code]
                series[wk - 1] = (series[wk - 1] or 0) + v
        if wk == week:
            for field, flag, dest in (("m3", "m3_flag", "ytd"), ("m4", "m4_flag", "prev_ytd")):
                v = parse_count(r.get(field), r.get(flag))
                if v is not None:
                    dest_map = a[dest]
                    dest_map[code] = dest_map.get(code, 0) + v
    rule = cfg.get("off_chart", {"min_ratio": 2.0, "min_cases": 50})
    out = []
    for w in conds:
        a = acc[w["id"]]
        ytd, prev = a["ytd"].get("US"), a["prev_ytd"].get("US")
        off = bool(ytd and ytd >= rule["min_cases"] and (not prev or ytd >= rule["min_ratio"] * prev))
        surges = []
        for c, n in a["ytd"].items():
            p_ = a["prev_ytd"].get(c, 0)
            if c != "US" and n >= rule.get("state_min_cases", 100) and n >= rule["min_ratio"] * p_:
                surges.append({"id": c, "name": AREA_NAMES[c], "ytd": n, "prev_ytd": p_,
                               "ratio": round(n / p_, 1) if p_ else None})
        weekly = a["weekly"] + [None] * (n_weeks - week)
        last4 = [v for v in a["weekly"][-4:] if v is not None]
        states = sorted(((c, n) for c, n in a["ytd"].items() if c != "US" and n > 0), key=lambda x: -x[1])
        out.append({"id": w["id"], "name": w["name"], "group": w.get("group", ""),
                    "ytd": a["ytd"].get("US"), "prev_ytd": a["prev_ytd"].get("US"),
                    "last4": sum(last4) if last4 else None, "weekly": weekly,
                    "states": [{"id": c, "name": AREA_NAMES[c], "ytd": n} for c, n in states[:8]],
                    # table_only: listed in the Watchlist table, never as an In focus card (a baseline disease
                    # with its own page, such as acute hepatitis B)
                    "n_states": len(states), "off_chart": off and not w.get("table_only"),
                    "state_surges": [] if w.get("table_only") else sorted(surges, key=lambda x: -x["ytd"]),
                    "table_only": bool(w.get("table_only")),
                    "high_consequence": bool(w.get("high_consequence")), "late_weekly": bool(w.get("late_weekly")),
                    "focus_months": w.get("focus_months"),
                    "ratio": round(ytd / prev, 1) if ytd and prev else None})
    out.sort(key=lambda x: (not x["off_chart"], -(x["ytd"] or 0)))
    if by_area is not None:
        for w in conds:
            a = acc[w["id"]]
            a["area_weekly"]["US"] = a["weekly"]
            for code in set(a["ytd"]) | set(a["prev_ytd"]) | set(a["area_weekly"]):
                weekly = a["area_weekly"].get(code) or [None] * week
                ytd, prev = a["ytd"].get(code, 0), a["prev_ytd"].get(code, 0)
                if not (ytd or prev or any(weekly)):
                    continue
                by_area.setdefault(code, {})[w["id"]] = {"ytd": ytd, "prev_ytd": prev,
                                                         "weekly": weekly + [None] * (n_weeks - week)}
    return out


def latest_week(series, cfg) -> tuple[int, int]:
    keys = [k for d in cfg["diseases"] for k in series.get(d["id"], {}).get("US", {})]
    if not keys:
        raise ValueError("no national rows found; check labels and area names")
    return max(keys)


def archive_week(rows: list[dict], current: tuple[int, int], raw_dir: Path = RAW / "nndss") -> Path | None:
    """Keep the rows for each newly published week, as first published."""
    year, week = current
    path = raw_dir / str(year) / f"week-{week:02d}.json.gz"
    if path.exists():
        return None
    subset = [r for r in rows if r.get("year") == str(year) and int(float(r.get("week", 0))) == week]
    write_json_gz(path, {"fetched": now_utc().isoformat(), "rows": subset})
    return path


def compute(series, cfg: dict, *, sample: bool = False, rows: list[dict] | None = None) -> tuple[dict, dict[str, dict]]:
    current = latest_week(series, cfg)
    keys, pos = bs.week_index(cfg["first_year"], current)
    years, n = cfg["baseline_years"], cfg["window_weeks"]
    prev_key = keys[pos[current] - 1] if pos[current] > 0 else None
    summary_results: dict[str, dict] = {}
    area_files: dict[str, dict] = {}
    for code, _, _ in AREAS:
        area_res, area_season = {}, {}
        for d in cfg["diseases"]:
            values = series.get(d["id"], {}).get(code, {})
            if not values:
                continue
            args = (years, n, cfg["sd_multiplier"], cfg["min_hist_mean"],
                    cfg.get("above_ratio", 1.2), cfg.get("below_ratio", 0.8))
            # whether this disease is common enough here for a baseline: fixed for the baseline years
            level = bs.history_level(values, keys, pos, years, n)
            tracked = level is not None and level >= cfg.get("eligible_mean", cfg["min_hist_mean"])
            res = bs.track(bs.figure1(values, keys, pos, current, *args), tracked)
            res["level"] = None if level is None else round(level, 2)
            if prev_key:   # last week's ratio from the same (revised) data, for Biggest moves
                prev = bs.track(bs.figure1(values, keys, pos, prev_key, *args), tracked)
                res["prev_ratio"], res["prev_status"] = prev["ratio"], prev["status"]
            area_res[d["id"]] = res
            area_season[d["id"]] = bs.season(values, keys, pos, current, years, cfg["smooth_weeks"])
        if area_res:
            summary_results[code] = area_res
            area_files[code] = {"area": code, "name": AREA_NAMES[code], "current": list(current),
                                "results": area_res, "season": area_season}

    us = summary_results.get("US", {})
    share = cfg.get("off_chart", {}).get("driver_share", 0.5)
    for did, r in us.items():   # name the state behind an above-baseline US count, when one state is most of it
        if r["status"] != "above" or not r.get("current"):
            continue
        best = max(((c, res[did]["current"]) for c, res in summary_results.items()
                    if c != "US" and did in res and res[did].get("current")), key=lambda x: x[1], default=None)
        if best and best[1] >= share * r["current"]:
            r["driver"] = {"id": best[0], "name": AREA_NAMES[best[0]], "current": best[1]}
    watch_areas: dict = {}
    counts = defaultdict(int)
    for r in us.values():
        counts[r["status"]] += 1
    tracked_n = len(us) - counts["untracked"]
    summary = {
        "sample": sample,
        "generated": now_utc().isoformat(),
        "source": cfg["source"],
        "current": {"year": current[0], "week": current[1],
                    "week_ending": mmwr_week_end(*current).isoformat()},
        "baseline_years": years,
        "window_weeks": n,
        "sd_multiplier": cfg["sd_multiplier"],
        "above_ratio": cfg.get("above_ratio", 1.2),
        "below_ratio": cfg.get("below_ratio", 0.8),
        "smooth_weeks": cfg["smooth_weeks"],
        "groups": cfg.get("groups", []),
        "diseases": [{"id": d["id"], "name": d["name"], "group": d.get("group", "")} for d in cfg["diseases"]],
        "areas": [{"id": c, "name": AREA_NAMES[c]} for c, _, _ in AREAS if c in summary_results],
        # total: diseases with a baseline this year (fixed until the baseline years change)
        "headline": {"total": tracked_n, "normal": counts["normal"], "above": counts["above"],
                     "below": counts["below"], "other": tracked_n - counts["normal"] - counts["above"] - counts["below"],
                     "untracked": counts["untracked"]},
        "results": summary_results,
        "watchlist": build_watchlist(rows or [], cfg, current, by_area=watch_areas),
        "other": build_watchlist(rows or [], cfg, current, by_area=watch_areas, key="other"),
    }
    for code, obj in area_files.items():
        obj["watch"] = watch_areas.get(code, {})
    return summary, area_files


SNAPSHOT_FIELDS = ("status", "ratio", "current", "mean", "prev_ratio", "prev_status")


def week_snapshot(summary: dict) -> dict:
    """The national numbers for one week, kept for the weekly archive pages."""
    us = summary["results"].get("US", {})
    return {"current": summary["current"], "generated": summary["generated"], "headline": summary["headline"],
            "baseline_years": summary["baseline_years"], "diseases": summary["diseases"],
            "results": {did: {k: r.get(k) for k in SNAPSHOT_FIELDS if k in r} for did, r in us.items()}}


def write_week_snapshot(summary: dict, out_dir: Path) -> Path:
    cur = summary["current"]
    path = out_dir / "weeks" / f"{cur['year']}-W{cur['week']:02d}.json"
    write_if_changed(path, week_snapshot(summary))
    return path


def write_outputs(summary: dict, area_files: dict[str, dict], out_dir: Path = PROCESSED) -> None:
    areas_dir = out_dir / "areas"
    for code, obj in area_files.items():
        write_if_changed(areas_dir / f"{code}.json", obj, compact=True)
    if not write_if_changed(out_dir / "baseline.json", summary, compact=True):
        log.info("no new NNDSS data; baseline unchanged")
        return
    write_week_snapshot(summary, out_dir)
    issues_path = out_dir / "issues.json"
    issues = json.loads(issues_path.read_text()) if issues_path.exists() else []
    cur = summary["current"]
    if summary["sample"]:
        return
    same = [i for i in issues if i["year"] == cur["year"] and i["week"] == cur["week"]]
    if not same:
        issues.append({"year": cur["year"], "week": cur["week"], "week_ending": cur["week_ending"],
                       "headline": summary["headline"], "published": summary["generated"]})
        write_json(issues_path, issues)
    elif same[0]["headline"] != summary["headline"]:   # config changed mid-week: keep the date, fix the numbers
        same[0]["headline"] = summary["headline"]
        write_json(issues_path, issues)


STAMP = RAW / "nndss" / "last_pull.json"
HERE = Path(__file__).parent


def dataset_updated_at(cfg: dict) -> int | None:
    """When CDC last changed the dataset's rows (Socrata metadata, a few KB). None if we can't tell."""
    src = cfg["source"]
    try:
        meta = json.loads(http_get(f"https://{src['domain']}/api/views/{src['dataset']}.json", timeout=30, attempts=2))
        return int(meta["rowsUpdatedAt"])
    except Exception as exc:  # noqa: BLE001 (any failure just means: do the full pull)
        log.warning("couldn't read dataset metadata (%s); doing a full pull", exc)
        return None


def inputs_hash() -> str:
    """The config and the code that turn rows into the baseline: if either changes, recompute."""
    h = hashlib.sha256()
    for f in (CONFIG / "baseline.json", HERE / "nndss.py", HERE / "baseline_stats.py"):
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def up_to_date(updated: int | None, stamp_path: Path = STAMP) -> bool:
    if updated is None or not stamp_path.exists() or not (PROCESSED / "baseline.json").exists():
        return False
    stamp = load_json(stamp_path)
    return stamp.get("rows_updated_at") == updated and stamp.get("inputs") == inputs_hash()


def run() -> dict | None:
    cfg = load_json(CONFIG / "baseline.json")
    updated = dataset_updated_at(cfg)
    if up_to_date(updated) and not os.environ.get("NNDSS_FORCE"):
        log.info("NNDSS unchanged since the last pull; skipping (set NNDSS_FORCE=1 to pull anyway)")
        return None
    years = list(range(cfg["first_year"], now_utc().year + 1))
    rows = fetch_rows(cfg, years)
    series = build_series(rows, cfg)
    summary, area_files = compute(series, cfg, rows=rows)
    archived = archive_week(rows, (summary["current"]["year"], summary["current"]["week"]))
    if archived:
        log.info("archived %s", archived)
    write_outputs(summary, area_files)
    log.info("baseline built for %s week %s", summary["current"]["year"], summary["current"]["week"])
    if updated is not None:
        write_json(STAMP, {"rows_updated_at": updated, "inputs": inputs_hash(), "pulled_at": now_utc().isoformat()})
    return summary
