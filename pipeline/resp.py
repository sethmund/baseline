"""Respiratory page: CDC forecast hub ensembles, CFA Rt estimates, NWSS wastewater levels.

Everything here is deterministic. Each module writes its own JSON; if a
source fails or its output doesn't pass validation, the previous file is
kept and the failure is logged, so the site always shows the last good data.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import logging
import math
import os
import statistics
import urllib.parse
from collections import defaultdict
from pathlib import Path

from .common import (AREA_BY_KEY, AREA_NAMES, AREAS, PROCESSED, http_get, mmwr_week_end, mmwr_week_of, mmwr_weeks_in_year,
                     normalize_area, now_utc, write_if_changed)

log = logging.getLogger(__name__)
# state names as the maps know them: NNDSS splits New York into NYC and the rest, but these sources report the state
STATE_NAMES = dict(AREA_NAMES, NY="New York")

HUBS = [
    {"id": "flu", "name": "Influenza", "repo": "cdcepi/FluSight-forecast-hub", "ensemble": "FluSight-ensemble",
     "targets": {"hosp": "wk inc flu hosp", "ed": "wk inc flu prop ed visits"},
     "observed": {"hosp": ("csv", "target-data/target-hospital-admissions.csv", "date", "value"),
                  "ed": ("csv", "target-data/target-ed-visits-prop.csv", "date", "value")}},
    {"id": "covid", "name": "COVID-19", "repo": "CDCgov/covid19-forecast-hub", "ensemble": "CovidHub-ensemble",
     "targets": {"hosp": "wk inc covid hosp", "ed": "wk inc covid prop ed visits"},
     "observed": {"hosp": ("csv", "target-data/covid-hospital-admissions.csv", "target_end_date", "value"),
                  "ed": ("parquet", "target-data/time-series.parquet", None, None)}},
    {"id": "rsv", "name": "RSV", "repo": "CDCgov/rsv-forecast-hub", "ensemble": "RSVHub-ensemble",
     "targets": {"hosp": "wk inc rsv hosp", "ed": "wk inc rsv prop ed visits"},
     "observed": {"hosp": ("parquet", "target-data/time-series.parquet", None, None),
                  "ed": ("parquet", "target-data/time-series.parquet", None, None)}},
]
# hub location codes (state FIPS) -> postal codes, for the state forecasts
FIPS_POSTAL = {"01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC",
               "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY",
               "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT",
               "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
               "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT",
               "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI", "56": "WY", "72": "PR"}
STATE_OBSERVED_WEEKS = 26   # the disease pages draw 26 weeks; the forecast cards the last 16
QUANTILES = {"0.025": "q025", "0.25": "q25", "0.5": "q50", "0.75": "q75", "0.975": "q975"}
OBSERVED_WEEKS = 26
SKIP_MODELS = ("baseline", "base_seasonal", "_cat", "lop_norm", "trained_", "ens_q", "HJudge", "equal_cat", "dist_cat")


def check(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


def gh_headers() -> dict:
    token = os.environ.get("GITHUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def raw_url(repo: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo}/main/{urllib.parse.quote(path)}"


def repo_tree(repo: str) -> list[str]:
    data = json.loads(http_get(f"https://api.github.com/repos/{repo}/git/trees/main?recursive=1", headers=gh_headers()))
    return [t["path"] for t in data.get("tree", []) if t.get("type") == "blob"]


def read_table(kind: str, data: bytes) -> list[dict]:
    if kind == "csv":
        return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))
    import pyarrow.parquet as pq  # optional dependency, only needed for parquet sources
    return pq.read_table(io.BytesIO(data)).to_pylist()


def as_date(v) -> str:
    return v.isoformat()[:10] if hasattr(v, "isoformat") else str(v)[:10]


def observed_series(hub: dict, key: str, cache: dict) -> list[list]:
    """National weekly observations for one target, oldest first."""
    return observed_by_location(hub, key, cache).get("US", [])


def observed_by_location(hub: dict, key: str, cache: dict) -> dict:
    """{location: weekly observations for one target, oldest first}; locations are "US" and state FIPS."""
    kind, path, date_col, value_col = hub["observed"][key]
    if path not in cache:
        cache[path] = read_table(kind, http_get(raw_url(hub["repo"], path), timeout=180))
    rows = cache[path]
    if not rows:
        return []
    cols = rows[0].keys()
    if date_col is None:  # hubverse time-series: pick columns by name
        date_col = next(c for c in ("target_end_date", "date") if c in cols)
        value_col = next(c for c in ("observation", "value") if c in cols)
    out: dict = defaultdict(dict)
    as_of_col = "as_of" if "as_of" in cols else None
    latest_as_of = max((as_date(r[as_of_col]) for r in rows), default=None) if as_of_col else None
    for r in rows:
        loc = str(r.get("location"))
        if loc != "US" and loc not in FIPS_POSTAL:
            continue
        if "target" in cols and r.get("target") != hub["targets"][key]:
            continue
        if as_of_col and as_date(r[as_of_col]) != latest_as_of:
            continue
        try:
            out[loc][as_date(r[date_col])] = float(r[value_col])
        except (TypeError, ValueError):
            continue
    return {loc: [[d, v] for d, v in sorted(vals.items())[-OBSERVED_WEEKS:]] for loc, vals in out.items()}


def quantile_rows(rows: list[dict], target: str, location: str = "US") -> dict:
    """{target_end_date: {quantile: value}} for one location."""
    return quantiles_by_location(rows, target).get(location, {})


def quantiles_by_location(rows: list[dict], target: str) -> dict:
    """{location: {target_end_date: {quantile: value}}}."""
    out: dict = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        if r.get("target") != target or r.get("output_type") != "quantile":
            continue
        try:
            h = int(float(r["horizon"]))
            if h < 0:
                continue
            q = f"{float(r['output_type_id']):g}"
            out[str(r.get("location"))][as_date(r["target_end_date"])][q] = float(r["value"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fan_of(ens: dict) -> list[dict]:
    """{date: {quantile: value}} -> [{date, q025, q25, q50, q75, q975}], oldest first."""
    return [{"date": d, **{QUANTILES[q]: qs[q] for q in QUANTILES if q in qs}} for d, qs in sorted(ens.items())]


def forecasts() -> dict:
    out = {"generated": now_utc().isoformat(), "hubs": []}
    for hub in HUBS:
        tree = repo_tree(hub["repo"])
        ens_files = sorted(p for p in tree if p.startswith(f"model-output/{hub['ensemble']}/"))
        if not ens_files:
            raise ValueError(f"no ensemble files in {hub['repo']}")
        latest = ens_files[-1]
        ref = Path(latest).name[:10]
        ens_rows = read_table("csv" if latest.endswith(".csv") else "parquet", http_get(raw_url(hub["repo"], latest)))

        # every other model that submitted for the same reference date
        model_rows = {}
        for p in tree:
            parts = p.split("/")
            if (len(parts) == 3 and parts[0] == "model-output" and parts[2].startswith(ref)
                    and parts[1] != hub["ensemble"] and not any(s in parts[1] for s in SKIP_MODELS)
                    and parts[2].endswith((".csv", ".parquet"))):
                try:
                    model_rows[parts[1]] = read_table("csv" if p.endswith(".csv") else "parquet",
                                                      http_get(raw_url(hub["repo"], p), timeout=120))
                except Exception as exc:  # a broken team file shouldn't sink the hub
                    log.warning("skipping %s: %s", p, exc)

        cache: dict = {}
        targets = {}
        for key, target in hub["targets"].items():
            by_loc = quantiles_by_location(ens_rows, target)
            ens = by_loc.get("US")
            if not ens:
                continue
            try:
                obs_by_loc = observed_by_location(hub, key, cache)
            except Exception as exc:
                log.warning("%s %s observed data failed: %s", hub["id"], key, exc)
                obs_by_loc = {}
            observed = obs_by_loc.get("US", [])
            fan = fan_of(ens)
            states = {FIPS_POSTAL[loc]: {"observed": obs_by_loc.get(loc, [])[-STATE_OBSERVED_WEEKS:], "ensemble": fan_of(e)}
                      for loc, e in sorted(by_loc.items()) if loc in FIPS_POSTAL}
            models = []
            for mid, rows in sorted(model_rows.items()):
                med = [[d, qs["0.5"]] for d, qs in sorted(quantile_rows(rows, target).items()) if "0.5" in qs]
                if med:
                    models.append({"id": mid, "median": med})
            targets[key] = {"target": target, "observed": observed, "ensemble": fan, "models": models, "states": states}
        out["hubs"].append({"id": hub["id"], "name": hub["name"], "repo": hub["repo"], "ensemble": hub["ensemble"],
                            "reference_date": ref, "targets": targets})
        log.info("%s: ensemble %s, %d other models", hub["id"], ref, len(model_rows))
    return out


def validate_forecasts(obj: dict) -> None:
    check(obj["hubs"], "no hubs")
    for hub in obj["hubs"]:
        check(hub["targets"], f"{hub['id']}: no targets")
        for key, t in hub["targets"].items():
            check(t["ensemble"], f"{hub['id']} {key}: empty ensemble")
            dates = [f["date"] for f in t["ensemble"]]
            check(dates == sorted(dates), "ensemble dates out of order")
            for f in t["ensemble"]:
                vals = [f[k] for k in ("q025", "q25", "q50", "q75", "q975") if k in f]
                check(all(math.isfinite(v) and v >= 0 for v in vals), "bad quantile value")
                check(vals == sorted(vals), f"{hub['id']} {key}: quantiles not increasing")
                if key == "ed":
                    check(all(v <= 1 for v in vals), "ED proportion above 1")


# --- Rt (CFA) -------------------------------------------------------------------

RT_DATASET = "ahfs-x44r"


def soql(dataset: str, params: dict) -> list[dict]:
    url = f"https://data.cdc.gov/resource/{dataset}.json?" + urllib.parse.urlencode(params)
    headers = {}
    if os.environ.get("SOCRATA_APP_TOKEN"):
        headers["X-App-Token"] = os.environ["SOCRATA_APP_TOKEN"]
    return json.loads(http_get(url, headers=headers, timeout=120))


def rt() -> dict:
    latest = soql(RT_DATASET, {"$select": "max(origin_date) as d"})[0]["d"]
    rows = soql(RT_DATASET, {"$where": f"origin_date = '{latest}' AND hsa_code IS NULL AND county_code IS NULL",
                             "$limit": "50000"})
    best: dict = {}
    for r in rows:
        try:
            med, lo, hi = float(r["median"]), float(r["lower_95"]), float(r["upper_95"])
        except (KeyError, TypeError, ValueError):
            continue
        level = (r.get("estimate_level") or "").lower()
        code = "US" if "nation" in level or (r.get("state_code") or "").upper() == "US" else (r.get("state_code") or "").upper()
        if code != "US" and code not in AREA_NAMES:
            code = AREA_BY_KEY.get(normalize_area(r.get("state_name", "")), "")
        if not code:
            continue
        disease = (r.get("disease") or "").strip()
        key = (disease, code)
        target = as_date(r.get("target_date", ""))
        # keep the estimate closest to the origin date (the nowcast), not later forecast horizons
        if target > as_date(latest):
            continue
        if key not in best or target > best[key]["date"]:
            best[key] = {"disease": disease, "area": code, "name": STATE_NAMES.get(code, code), "date": target,
                         "median": round(med, 3), "lower": round(lo, 3), "upper": round(hi, 3),
                         "p_growing": round(float(r.get("p_growing") or 0), 3), "category": r.get("category", "")}
    diseases = sorted({d for d, _ in best})
    return {"generated": now_utc().isoformat(), "origin_date": as_date(latest), "source": RT_DATASET,
            "diseases": diseases, "estimates": sorted(best.values(), key=lambda x: (x["disease"], -x["median"])),
            "counties": county_trends(latest)}


RT_CODES = {"growing": "G", "likely growing": "g", "not changing": "n", "likely declining": "d", "declining": "D"}


def county_trends(origin: str) -> dict:
    """CFA's HSA-level trend category, one row per county: {disease: {county FIPS: code}}. Codes as in RT_CODES;
    counties CFA didn't estimate are left out. Only categories are published at this level, not Rt values."""
    rows = soql(RT_DATASET, {"$select": "disease,county_code,category",
                             "$where": f"origin_date = '{origin}' AND target_date = '{origin}' AND county_code IS NOT NULL",
                             "$limit": "50000"})
    out: dict = defaultdict(dict)
    for r in rows:
        code = RT_CODES.get((r.get("category") or "").strip().lower())
        fips = (r.get("county_code") or "").strip()
        if code and len(fips) == 5 and fips.isdigit():
            out[(r.get("disease") or "").strip()][fips] = code
    return dict(out)


def validate_rt(obj: dict) -> None:
    check(obj["estimates"], "no Rt estimates")
    for e in obj["estimates"]:
        check(0 < e["lower"] <= e["median"] <= e["upper"] < 10, f"implausible Rt {e}")


# --- Wastewater (NWSS WVAL) ------------------------------------------------------

WVAL_DATASET = "atcp-73re"
# CDC's category cut points (upper bound of Very Low, Low, Moderate, High), read from the dataset itself
WVAL_CUTS = {"SARS-CoV-2": [2.6, 4.9, 7.9, 11.6], "Influenza A virus": [2.4, 5.5, 10.2, 15.6], "RSV": [1.7, 3.4, 5.4, 8.1]}
CATEGORIES = ["Very Low", "Low", "Moderate", "High", "Very High"]
WW_WEEKS = 26


def category(pathogen: str, value: float) -> str:
    for cut, name in zip(WVAL_CUTS[pathogen], CATEGORIES):
        if value <= cut:
            return name
    return CATEGORIES[-1]


def wastewater() -> dict:
    latest = soql(WVAL_DATASET, {"$select": "max(week_end) as d"})[0]["d"][:10]
    start = (dt.date.fromisoformat(latest) - dt.timedelta(weeks=WW_WEEKS - 1)).isoformat()
    rows, offset = [], 0
    while True:
        page = soql(WVAL_DATASET, {"$select": "state_territory,site,week_end,pathogen_target,site_wval",
                                   "$where": f"week_end >= '{start}'", "$limit": "50000", "$offset": str(offset),
                                   "$order": "week_end,site,pathogen_target"})
        rows.extend(page)
        if len(page) < 50000:
            break
        offset += 50000
    vals: dict = defaultdict(list)   # (pathogen, area, week) -> site values
    for r in rows:
        p = r.get("pathogen_target")
        if p not in WVAL_CUTS:
            continue
        try:
            v = float(r["site_wval"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(v) or v > 1e4:  # the dataset contains a few corrupt, astronomically large values
            continue
        wk = as_date(r["week_end"])
        vals[(p, "US", wk)].append(v)
        code = AREA_BY_KEY.get(normalize_area(r.get("state_territory", "")))
        if code:
            vals[(p, code, wk)].append(v)
    weeks = sorted({k[2] for k in vals})
    out = {"generated": now_utc().isoformat(), "source": WVAL_DATASET, "latest_week": weeks[-1] if weeks else None,
           "weeks": weeks, "cuts": WVAL_CUTS, "pathogens": []}
    for p in WVAL_CUTS:
        national = []
        for w in weeks:
            v = vals.get((p, "US", w))
            national.append(round(statistics.median(v), 2) if v else None)
        states = []
        for code, _, _ in AREAS[1:]:
            name = STATE_NAMES[code]
            series = [vals.get((p, code, w)) for w in weeks]
            last = series[-1]
            if not last:
                continue
            now = statistics.median(last)
            earlier = series[-4] if len(series) >= 4 else None
            change = None
            if earlier:
                before = statistics.median(earlier)
                change = round((now - before) / before, 3) if before > 0 else None
            states.append({"area": code, "name": name, "wval": round(now, 2), "level": category(p, now),
                           "sites": len(last), "change_3wk": change,
                           "series": [round(statistics.median(v), 2) if v else None for v in series]})
        out["pathogens"].append({"id": p, "national": national,
                                 "national_level": category(p, national[-1]) if national and national[-1] is not None else None,
                                 "states": states})
    return out


def validate_wastewater(obj: dict) -> None:
    check(obj["weeks"] and obj["weeks"] == sorted(obj["weeks"]), "bad weeks")
    for p in obj["pathogens"]:
        check(len(p["national"]) == len(obj["weeks"]), "series length mismatch")
        check(bool(p["states"]), f"{p['id']}: no states")
        for s in p["states"]:
            check(0 <= s["wval"] < 1e4, "implausible WVAL")


# --- avian influenza A(H5) in wastewater --------------------------------------------
# CDC NWSS "Wastewater Data for Avian Influenza A (H5)": one row per sample, with whether H5 was detected.
# Counted here by week (ending Saturday, from the collection date): how many sites were tested and how many had
# a detection, nationally and by state.

H5_DATASET = "mtpu-urpp"
H5_WEEKS = 26
H5_RECENT = 6   # the "past six weeks" window CDC's own H5 page uses


def week_ending(day: str) -> str:
    d = dt.date.fromisoformat(day[:10])
    return (d + dt.timedelta(days=(5 - d.weekday()) % 7)).isoformat()


def summarize_h5(rows: list[dict], weeks: list[str]) -> dict:
    """Rows of {site, state_territory, sample_collect_date, pcr_target_detect} -> tested and detected site counts
    by week, nationally and per state, plus each state's last detection."""
    idx = {w: i for i, w in enumerate(weeks)}
    tested: dict = defaultdict(lambda: [set() for _ in weeks])
    found: dict = defaultdict(lambda: [set() for _ in weeks])
    last: dict = {}
    for r in rows:
        day = r.get("sample_collect_date")
        if not day:
            continue
        i = idx.get(week_ending(day))
        code = AREA_BY_KEY.get(normalize_area(r.get("state_territory", ""))) or (r.get("state_territory") or "").upper()
        if i is None or code not in AREA_NAMES:
            continue
        site = r.get("site")
        hit = str(r.get("pcr_target_detect", "")).lower() == "yes"
        for key in ("US", code):
            tested[key][i].add(site)
            if hit:
                found[key][i].add(site)
                last[key] = max(last.get(key, ""), day[:10])
    recent = range(max(0, len(weeks) - H5_RECENT), len(weeks))

    def entry(key):
        sites_tested = set().union(*(tested[key][i] for i in recent))
        sites_found = set().union(*(found[key][i] for i in recent))
        return {"tested": [len(x) for x in tested[key]], "detected": [len(x) for x in found[key]],
                "sites_recent": len(sites_tested), "detected_recent": len(sites_found), "last_detection": last.get(key)}

    states = [dict(area=code, name=STATE_NAMES[code], **entry(code)) for code, _, _ in AREAS[1:]
              if code in tested and any(tested[code][i] for i in recent)]
    return {"weeks": weeks, "national": entry("US"), "states": states}


def detection_rows(dataset: str, start: str, targets: list[str] | None = None) -> list[dict]:
    """Site, state, collection date and detection result for samples collected on or after start; targets limits
    them to those PCR targets (the measles and mpox datasets hold several)."""
    where = f"sample_collect_date >= '{start}'"
    if targets:
        where += " AND pcr_target in (" + ", ".join(f"'{t}'" for t in targets) + ")"
    rows, offset = [], 0
    while True:
        page = soql(dataset, {"$select": "site,state_territory,sample_collect_date,pcr_target_detect",
                              "$where": where, "$limit": "50000", "$offset": str(offset),
                              "$order": "sample_collect_date,site"})
        rows.extend(page)
        if len(page) < 50000:
            break
        offset += 50000
    return rows


def detection_weeks(dataset: str, targets: list[str] | None = None) -> tuple[str, list[str], str]:
    where = {"$select": "max(sample_collect_date) as d"}
    if targets:
        where["$where"] = "pcr_target in (" + ", ".join(f"'{t}'" for t in targets) + ")"
    latest = soql(dataset, where)[0]["d"][:10]
    end = week_ending(latest)
    weeks = [(dt.date.fromisoformat(end) - dt.timedelta(weeks=k)).isoformat() for k in range(H5_WEEKS - 1, -1, -1)]
    return end, weeks, (dt.date.fromisoformat(weeks[0]) - dt.timedelta(days=6)).isoformat()


def h5() -> dict:
    end, weeks, start = detection_weeks(H5_DATASET)
    rows = detection_rows(H5_DATASET, start)
    return {"generated": now_utc().isoformat(), "source": H5_DATASET, "latest_week": end, **summarize_h5(rows, weeks)}


# --- Wastewater detections: measles and mpox ---------------------------------------------
# The same site-level detect/non-detect counts as H5, for the disease pages. Measles is the wild-type assay
# (vaccine virus isn't counted); mpox by clade. Older targets in these datasets (generic hMPXV, norovirus from
# ended contracts) are left out.

WW_DETECT = {
    "measles": {"dataset": "akvg-8vrb", "targets": ["mev_wt"], "label": "Measles"},
    "mpox_i": {"dataset": "xpxn-rzgz", "targets": ["hmpxv clade i"], "label": "Mpox clade I"},
    "mpox_ii": {"dataset": "xpxn-rzgz", "targets": ["hmpxv clade ii"], "label": "Mpox clade II"},
}


def ww_detect() -> dict:
    out = {"generated": now_utc().isoformat()}
    for key, t in WW_DETECT.items():
        end, weeks, start = detection_weeks(t["dataset"], t["targets"])
        rows = detection_rows(t["dataset"], start, t["targets"])
        out[key] = {"source": t["dataset"], "label": t["label"], "latest_week": end, **summarize_h5(rows, weeks)}
    return out


def validate_ww_detect(obj: dict) -> None:
    for key in WW_DETECT:
        check(key in obj, f"{key} missing")
        validate_h5(obj[key])


def validate_h5(obj: dict) -> None:
    check(obj["weeks"] == sorted(obj["weeks"]) and len(obj["weeks"]) == H5_WEEKS, "bad weeks")
    for e in [obj["national"], *obj["states"]]:
        check(len(e["tested"]) == len(e["detected"]) == H5_WEEKS, "series length mismatch")
        check(all(d <= t for d, t in zip(e["detected"], e["tested"])), "more detections than sites")
    check(obj["national"]["sites_recent"] > 0, "no H5 testing in the past six weeks")


# --- vaccination coverage -------------------------------------------------------------
# Adults 18+ with this season's flu or COVID-19 vaccine, from CDC's National Immunization Survey (NIS-FRVM),
# weekly by state; each row compares this season with one earlier season, and the one before this is kept.
# Kindergarten MMR coverage and exemptions by state from SchoolVaxView, by school year.

VAX_SURVEYS = {
    "flu": {"dataset": "rdng-ki53", "est": "curr_estimate", "past": "past_estimate", "level": "geographic_level",
            "week": "current_season_week_ending"},
    "covid": {"dataset": "eanj-9nie", "est": "curr_est", "past": "past_est", "level": "geography_level",
              "week": "current_season_week_ending_date"},
}
KINDERGARTEN = "ijqb-a7ye"


def num(v) -> float | None:
    try:
        return float(str(v).strip().rstrip("%").lstrip("<>≥≤ "))
    except (TypeError, ValueError):
        return None


def previous_season(season: str) -> str:
    """"2026-2027" -> "2025-2026"."""
    a, b = (int(x) for x in season.split("-"))
    return f"{a - 1}-{b - 1}"


def survey_coverage(rows: list[dict], f: dict) -> dict:
    """NIS rows -> this season's latest estimate by state and nationally, with last season at the same week."""
    rows = [r for r in rows if r.get("curr_season") and r.get("past_season") == previous_season(r["curr_season"])]
    if not rows:
        return {}
    week = max(r[f["week"]][:10] for r in rows if r.get(f["week"]))
    out = {"season": rows[0]["curr_season"], "past_season": rows[0]["past_season"], "week": week,
           "group": "Adults 18 and older", "national": None, "states": [], "series": []}
    by_week: dict = {}
    for r in rows:
        level = str(r.get(f["level"], "")).lower()
        est, past, ci = num(r.get(f["est"])), num(r.get(f["past"])), num(r.get("curr_ci_halfwidth"))
        if est is None:
            continue
        if level.startswith("national"):
            by_week[r[f["week"]][:10]] = [est, past]
        if r.get(f["week"], "")[:10] != week:
            continue
        entry = {"est": est, "ci": ci, "past": past}
        if level.startswith("national"):
            out["national"] = entry
        elif level.startswith("state"):
            code = AREA_BY_KEY.get(normalize_area(r.get("geography_name", "")))
            if code and code in STATE_NAMES and code != "US":
                out["states"].append(dict(area=code, name=STATE_NAMES[code], **entry))
    out["series"] = [[w, *v] for w, v in sorted(by_week.items())]
    out["states"].sort(key=lambda x: x["name"])
    return out


def kindergarten_coverage(rows: list[dict]) -> dict:
    """SchoolVaxView rows -> MMR coverage and any-exemption share by state for the two latest school years."""
    years = sorted({r.get("year_season") for r in rows if r.get("year_season")})[-2:]
    if not years:
        return {}
    cur = years[-1]
    vals: dict = defaultdict(dict)   # (area, year) -> {mmr, exempt}
    for r in rows:
        y, vaccine, dose = r.get("year_season"), r.get("vaccine"), (r.get("dose") or "")
        if y not in years:
            continue
        name = r.get("geography", "")
        code = "US" if name in ("United States", "U.S. Median") and r.get("geography_type") == "National" else \
            AREA_BY_KEY.get(normalize_area(name))
        if not code or (code != "US" and code not in STATE_NAMES) or name == "U.S. Median":
            continue
        v = num(r.get("coverage_estimate"))
        if vaccine == "MMR" and (not dose or dose.startswith("2 Doses")):
            vals[(code, y)]["mmr"] = v
        elif vaccine == "Exemption" and dose == "Any Exemption":
            vals[(code, y)]["exempt"] = v
    def entry(code):
        now, before = vals.get((code, cur), {}), vals.get((code, years[0]), {}) if len(years) > 1 else {}
        return {"mmr": now.get("mmr"), "exempt": now.get("exempt"), "mmr_prev": before.get("mmr"),
                "exempt_prev": before.get("exempt")}
    states = [dict(area=c, name=STATE_NAMES[c], **entry(c)) for c in sorted({c for c, y in vals if c != "US" and y == cur},
                                                                         key=lambda c: STATE_NAMES[c])]
    return {"year": cur, "prev_year": years[0] if len(years) > 1 else None, "group": "Kindergartners",
            "national": entry("US"), "states": states}


def vaccines() -> dict:
    out = {"generated": now_utc().isoformat()}
    for key, f in VAX_SURVEYS.items():
        rows = soql(f["dataset"], {"$limit": "50000"})
        out[key] = dict(survey_coverage(rows, f), source=f["dataset"])
    kg = soql(KINDERGARTEN, {"$where": "vaccine in ('MMR', 'Exemption')", "$limit": "50000"})
    out["measles"] = dict(kindergarten_coverage(kg), source=KINDERGARTEN)
    return out


def validate_vaccines(obj: dict) -> None:
    for key in ("flu", "covid"):
        v = obj.get(key) or {}
        check(v.get("national") and 0 < v["national"]["est"] < 100, f"{key}: no national estimate")
        check(len(v.get("states", [])) >= 40, f"{key}: too few states")
    m = obj.get("measles") or {}
    check(len([s for s in m.get("states", []) if s.get("mmr")]) >= 40, "kindergarten MMR: too few states")


# --- past seasons (NSSP emergency department visits) ---------------------------------
# For the COVID-19, flu and RSV disease pages: each week's share of ED visits this season against the average and
# range of the same MMWR week in past seasons. A season runs from week 40 to week 39.

ED_DATASET = "rdmq-nq56"
ED_COLUMNS = {"covid": "percent_visits_covid", "flu": "percent_visits_influenza", "rsv": "percent_visits_rsv"}
SEASON_START = 40
WINTER_WEEKS = 33   # week 40 to about week 20: what the flu and RSV charts show until the season passes it


def season_of(day: str) -> tuple[int, int]:
    """(season's first year, MMWR week) for a week-ending date."""
    year, week = mmwr_week_of(dt.date.fromisoformat(day))
    return (year if week >= SEASON_START else year - 1), week


def season_label(year: int) -> str:
    return f"{year}–{(year + 1) % 100:02d}"


def season_weeks(year: int) -> list[tuple[int, int]]:
    """Every (MMWR year, week) of the season that starts in `year`."""
    return ([(year, w) for w in range(SEASON_START, mmwr_weeks_in_year(year) + 1)]
            + [(year + 1, w) for w in range(1, SEASON_START)])


def season_read(vid: str, a: dict) -> str:
    """The chart's one-line reading. COVID-19's waves don't keep to a calendar, so it is also held to last
    winter's peak."""
    if a["latest"] is None:
        return "Not reported this week."
    if not a["ratio"]:
        return ""
    avg = "At the average for this week" if a["ratio"] == 1 else f"{a['ratio']:.1f}× the average for this week"
    if vid == "covid" and a.get("winter_peak"):
        share = round(100 * a["latest"] / a["winter_peak"])
        peak = "above last winter's peak" if share > 100 else "level with last winter's peak" if share == 100 else f"{share}% of last winter's peak"
        return f"{avg}, {peak}."
    return avg + "."


def season_area(vid: str, values: dict, current: int, past: list[int], n: int, latest: str) -> dict | None:
    """One area's season: values is {(MMWR year, week): percent}."""
    weeks = season_weeks(current)[:n]
    here = mmwr_week_of(dt.date.fromisoformat(latest))
    hist = []
    for _, w in weeks:   # the same week number in each past season (week 53 is held to week 52 where there is none)
        vals = []
        for y in past:
            wy = y if w >= SEASON_START else y + 1
            v = values.get((wy, min(w, mmwr_weeks_in_year(wy))))
            if v is not None:
                vals.append(v)
        hist.append(vals if len(vals) >= 2 else [])
    if not any(hist):
        return None
    now = [values.get(k) if k <= here else None for k in weeks]
    i = weeks.index(here)
    seen = [(v, k) for v, k in zip(now, weeks) if v is not None]
    high = max(seen, key=lambda t: t[0]) if seen else None
    peaks = [max(vals) for y in past if (vals := [values[k] for k in season_weeks(y) if k in values])]
    winter = [values[k] for k in season_weeks(current - 1)[:WINTER_WEEKS] if k in values]
    avg = statistics.fmean(hist[i]) if hist[i] else None
    out = {"now": now, "avg": [round(statistics.fmean(h), 2) if h else None for h in hist],
           "lo": [min(h) if h else None for h in hist], "hi": [max(h) if h else None for h in hist],
           "latest": now[i], "ratio": round(now[i] / avg, 1) if avg and now[i] is not None else None,
           "high": [high[0], mmwr_week_end(*high[1]).isoformat()] if high else None,
           "peaks": [min(peaks), max(peaks)] if peaks else None, "winter_peak": max(winter) if winter else None}
    out["read"] = season_read(vid, out)
    return out


def seasons_from(rows: list[dict]) -> dict:
    """rows: {week_end, geography, percent_visits_*}, one per area and week."""
    codes = {name: code for code, name in STATE_NAMES.items() if code != "NYC"}
    series: dict = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        code = codes.get(r.get("geography", ""))
        if code is None:
            continue
        key = mmwr_week_of(dt.date.fromisoformat(r["week_end"][:10]))
        for vid, col in ED_COLUMNS.items():
            try:
                v = float(r[col])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(v):
                series[vid][code][key] = round(v, 2)
    latest = max(r["week_end"][:10] for r in rows)
    current, _ = season_of(latest)
    first = min(r["week_end"][:10] for r in rows)
    past = [y for y in range(season_of(first)[0], current)
            if mmwr_week_end(y, SEASON_START).isoformat() >= first]
    weeks = season_weeks(current)
    at = weeks.index(mmwr_week_of(dt.date.fromisoformat(latest)))
    out = {"source": ED_DATASET, "latest_week": latest, "season": season_label(current),
           "past": [season_label(y) for y in past], "ends": [mmwr_week_end(*k).isoformat() for k in weeks],
           "weeks": [w for _, w in weeks], "viruses": {}}
    for vid in ED_COLUMNS:
        n = len(weeks) if vid == "covid" or at >= WINTER_WEEKS else WINTER_WEEKS
        areas = {code: season_area(vid, vals, current, past, n, latest) for code, vals in sorted(series[vid].items())}
        out["viruses"][vid] = {c: a for c, a in areas.items() if a}
    return out


def seasons() -> dict:
    cols = ",".join(ED_COLUMNS.values())
    return seasons_from(soql(ED_DATASET, {"$select": f"week_end,geography,{cols}", "$where": "county='All'",
                                          "$order": "week_end,geography", "$limit": "50000"}))


def validate_seasons(obj: dict) -> None:
    check(len(obj["past"]) >= 2, "fewer than two past seasons")
    for vid, areas in obj["viruses"].items():
        check("US" in areas and len(areas) >= 40, f"{vid}: too few areas")
        us = areas["US"]
        check(us["latest"] is not None, f"{vid}: no US value for the latest week")
        check(all(0 <= v <= 100 for v in us["now"] + us["hi"] if v is not None), f"{vid}: percent out of range")


# --- runner -------------------------------------------------------------------------

def build_one(name: str, fn, validate, out_dir: Path) -> bool:
    path = out_dir / f"{name}.json"
    try:
        obj = fn()
        validate(obj)
    except Exception as exc:
        log.warning("%s failed (%s); keeping the previous %s", name, exc, path.name if path.exists() else "file (none yet)")
        return False
    write_if_changed(path, obj, compact=True)
    log.info("%s updated", name)
    return True


def forecasts_and_states(out_dir: Path) -> dict:
    """forecasts.json keeps the national forecasts. Each state's ensemble and recent observations go to
    forecasts_states.json, which the page loads only when a state is picked:
    {"reference": {hub: date}, "hubs": {hub: {target: {state: {observed, ensemble}}}}}."""
    obj = forecasts()
    validate_forecasts(obj)
    states = {"generated": obj["generated"], "reference": {}, "hubs": {}}
    for hub in obj["hubs"]:
        states["reference"][hub["id"]] = hub["reference_date"]
        states["hubs"][hub["id"]] = {k: t.pop("states", {}) for k, t in hub["targets"].items()}
    if sum(len(t) for h in states["hubs"].values() for t in h.values()) >= 50:
        write_if_changed(out_dir / "forecasts_states.json", states, compact=True)
    else:
        log.warning("too few state forecasts; keeping the previous forecasts_states.json")
    return obj


def run(out_dir: Path = PROCESSED) -> dict:
    return {name: build_one(name, fn, val, out_dir) for name, fn, val in (
        ("forecasts", lambda: forecasts_and_states(out_dir), validate_forecasts),
        ("rt", rt, validate_rt),
        ("wastewater", wastewater, validate_wastewater),
        ("h5", h5, validate_h5),
        ("ww_detect", ww_detect, validate_ww_detect),
        ("vaccines", vaccines, validate_vaccines),
        ("resp_seasons", seasons, validate_seasons),
    )}
