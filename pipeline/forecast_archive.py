"""Keep every forecast the site has shown, so it can be scored later against what was reported.

data/raw/forecasts/<source>/<reference_date>.json, one file per source and reference date:

  {"source": "endemicity-flu", "reference_date": "2026-12-12",
   "runs": [{"generated": "...", "data_through": "2026-12-05",
             "targets": {"hosp": {"US": [["2026-12-12", q025, q25, q50, q75, q975], ...], "AL": [...]}}}]}

A run is added only when its numbers differ from the last run saved for that reference date, so the daily
workflow doesn't pile up copies, but a refit on new or revised data is kept next to the earlier one.

Sources: endemicity-flu (our state model, flu.json) and the hub ensembles from forecasts.json and
forecasts_states.json: flusight-ensemble, covid-ensemble, rsv-ensemble.
"""
from __future__ import annotations

import logging
from pathlib import Path

from .common import PROCESSED, RAW, load_json, write_json

log = logging.getLogger(__name__)

ARCHIVE = RAW / "forecasts"
QUANTILES = ("q025", "q25", "q50", "q75", "q975")
HUB_SOURCE = {"flu": "flusight-ensemble", "covid": "covid-ensemble", "rsv": "rsv-ensemble"}


def _num(v):
    if v is None:
        return None
    v = float(v)
    return round(v, 6) if abs(v) < 1 else round(v, 1)


def _rows_from_quantile_dicts(rows) -> list:
    return [[r["date"], *(_num(r.get(q)) for q in QUANTILES)] for r in rows or [] if r.get("date")]


def own_flu(flu: dict) -> list[dict]:
    """Our model's forecast, from flu.json."""
    locs = {}
    for loc, s in (flu.get("states") or {}).items():
        if s.get("fc") and s.get("fc_dates"):
            locs[loc] = [[d, *(_num(v) for v in q)] for d, q in zip(s["fc_dates"], s["fc"])]
    if not locs or not flu.get("reference_date"):
        return []
    return [{"source": "endemicity-flu", "reference_date": flu["reference_date"],
             "model": flu.get("model"), "generated": flu.get("generated"),
             "data_through": flu.get("data_through"), "targets": {"hosp": locs}}]


def hub_ensembles(national: dict, states: dict | None) -> list[dict]:
    """Hub ensembles, national (forecasts.json) and by state (forecasts_states.json)."""
    out = []
    by_state = (states or {}).get("hubs") or {}
    state_refs = (states or {}).get("reference") or {}
    for hub in national.get("hubs") or []:
        source = HUB_SOURCE.get(hub.get("id"))
        if not source or not hub.get("reference_date"):
            continue
        targets = {}
        for tg, t in (hub.get("targets") or {}).items():
            locs = {}
            if t.get("ensemble"):
                locs["US"] = _rows_from_quantile_dicts(t["ensemble"])
            # only use state forecasts made for the same reference date
            if state_refs.get(hub["id"]) == hub["reference_date"]:
                for loc, s in ((by_state.get(hub["id"]) or {}).get(tg) or {}).items():
                    if s.get("ensemble"):
                        locs[loc] = _rows_from_quantile_dicts(s["ensemble"])
            if locs:
                targets[tg] = locs
        if targets:
            out.append({"source": source, "reference_date": hub["reference_date"],
                        "model": hub.get("ensemble"), "generated": national.get("generated"),
                        "targets": targets})
    return out


def save(entry: dict, archive: Path = ARCHIVE) -> bool:
    """Add a run to its reference date's file unless the numbers match the last run there."""
    path = archive / entry["source"] / f"{entry['reference_date']}.json"
    doc = load_json(path) if path.exists() else {"source": entry["source"],
                                                  "reference_date": entry["reference_date"], "runs": []}
    if doc["runs"] and doc["runs"][-1]["targets"] == entry["targets"]:
        return False
    run = {k: entry[k] for k in ("generated", "model", "data_through") if entry.get(k)}
    run["targets"] = entry["targets"]
    doc["runs"].append(run)
    write_json(path, doc, compact=True)
    log.info("archived %s %s (run %d)", entry["source"], entry["reference_date"], len(doc["runs"]))
    return True


def run(data_dir: Path = PROCESSED, archive: Path = ARCHIVE) -> int:
    entries = []
    if (data_dir / "flu.json").exists():
        entries += own_flu(load_json(data_dir / "flu.json"))
    if (data_dir / "forecasts.json").exists():
        st = data_dir / "forecasts_states.json"
        entries += hub_ensembles(load_json(data_dir / "forecasts.json"), load_json(st) if st.exists() else None)
    return sum(save(e, archive) for e in entries)
