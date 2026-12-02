"""Build a weekly state panel from NHSN admissions, NWSS influenza A WVAL and ILINet.

All series are indexed by epiweek end date (Saturday) and FluSight location code
("US", "01", ... "56", "72").
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

# Source data is cloned here by pipeline/flu.py (not committed). FLU_RAW overrides the location.
RAW = Path(os.environ.get("FLU_RAW", Path(__file__).resolve().parents[2] / ".cache" / "flu"))
HUB = RAW / "FluSight-forecast-hub"
POP = RAW / "PopHIVE-Ingest" / "data"

# NHSN reporting became mandatory again on 2024-11-01; earlier gap makes older data unusable.
DEFAULT_START = pd.Timestamp("2024-11-02")


def locations() -> pd.DataFrame:
    loc = pd.read_csv(HUB / "auxiliary-data" / "locations.csv", dtype={"location": str})
    loc = loc[["abbreviation", "location", "location_name", "population"]]
    return loc[loc.location.isin(["US"] + [f"{i:02d}" for i in range(1, 57)] + ["72"])].reset_index(drop=True)


def _to_geo(code: str) -> str:
    return "US" if code == "00" else code


@lru_cache(maxsize=1)
def _vintages() -> pd.DataFrame:
    ts = pd.read_csv(HUB / "target-data" / "time-series.csv", dtype={"location": str})
    return ts[ts.target == "wk inc flu hosp"]


def load_hosp(as_of: str | pd.Timestamp | None = None) -> pd.DataFrame:
    """NHSN weekly flu admissions. as_of=None -> latest; otherwise latest vintage on/before as_of."""
    if as_of is None:
        h = pd.read_csv(HUB / "target-data" / "target-hospital-admissions.csv", dtype={"location": str})
        h = h.rename(columns={"date": "date", "value": "hosp"})[["date", "location", "hosp"]]
    else:
        ts = _vintages()
        vint = ts.as_of[ts.as_of <= str(pd.Timestamp(as_of).date())].max()
        h = ts[ts.as_of == vint].rename(columns={"target_end_date": "date", "observation": "hosp"})
        h = h[["date", "location", "hosp"]]
    h["date"] = pd.to_datetime(h.date)
    return h


@lru_cache(maxsize=1)
def _load_ww_cached() -> pd.DataFrame:
    w = pd.read_csv(POP / "wastewater" / "standard" / "data.csv.gz", dtype={"geography": str})
    w = w.rename(columns={"geography": "location", "time": "date", "wastewater_flua": "wval"})
    w["location"] = w.location.map(_to_geo)
    w["date"] = pd.to_datetime(w.date)
    return w[["date", "location", "wval"]].dropna()


@lru_cache(maxsize=1)
def _load_ili_cached() -> pd.DataFrame:
    i = pd.read_csv(POP / "delphi_ili_fluview" / "standard" / "data.csv.gz", dtype={"geography": str})
    i = i.rename(columns={"geography": "location", "time": "date",
                          "delphi_fluview_num_ili": "num_ili", "delphi_fluview_num_patients": "num_pat"})
    i["location"] = i.location.map(_to_geo)
    i["date"] = pd.to_datetime(i.date)
    i = i[(i.num_pat > 0) & i.num_ili.notna()]
    return i[["date", "location", "num_ili", "num_pat"]]


@dataclass
class Panel:
    dates: pd.DatetimeIndex          # W
    loc: pd.DataFrame                # L rows
    hosp: np.ndarray                 # L x W counts (nan = missing)
    wval: np.ndarray                 # L x W
    ili_num: np.ndarray              # L x W
    ili_den: np.ndarray              # L x W

    @property
    def pop(self) -> np.ndarray:
        return self.loc.population.to_numpy(float)


def load_ww() -> pd.DataFrame:
    return _load_ww_cached().copy()


def load_ili() -> pd.DataFrame:
    return _load_ili_cached().copy()


def build_panel(end: str | pd.Timestamp, start=DEFAULT_START, hosp_as_of=None,
                streams=("hosp", "ww", "ili")) -> Panel:
    """Panel through epiweek ending `end`. Non-NHSN streams are truncated at `end`
    (they are latest-version data; only NHSN has true vintages)."""
    end = pd.Timestamp(end)
    dates = pd.date_range(start, end, freq="7D")
    loc = locations()
    codes = loc.location.tolist()

    def grid(df, col):
        df = df[(df.date >= dates[0]) & (df.date <= end) & df.location.isin(codes)]
        p = df.pivot_table(index="location", columns="date", values=col, aggfunc="sum")
        return p.reindex(index=codes, columns=dates).to_numpy(float)

    nanL = np.full((len(codes), len(dates)), np.nan)
    hosp = grid(load_hosp(hosp_as_of), "hosp") if "hosp" in streams else nanL.copy()
    if "ww" in streams:
        wval = grid(load_ww(), "wval")
    else:
        wval = nanL.copy()
    if "ili" in streams:
        ili = load_ili()
        num, den = grid(ili, "num_ili"), grid(ili, "num_pat")
    else:
        num, den = nanL.copy(), nanL.copy()
    return Panel(dates, loc, hosp, wval, num, den)
