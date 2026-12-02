"""Backtest against NHSN as-of vintages and the FluSight ensemble/baseline."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import model as m
from .data import HUB, build_panel, load_hosp


def wis(df: pd.DataFrame) -> pd.DataFrame:
    """df: quantile rows with columns [..., output_type_id, value, truth]. Returns WIS per forecast
    (2 x mean pinball loss over quantiles, the standard quantile-based WIS approximation)."""
    q = df.output_type_id.astype(float)
    e = df.truth - df.value
    df = df.assign(pin=np.maximum(q * e, (q - 1) * e))
    keys = ["reference_date", "location", "horizon"]
    return df.groupby(keys).pin.mean().mul(2).rename("wis").reset_index()


def hub_forecasts(model: str, refs) -> pd.DataFrame:
    out = []
    for r in refs:
        f = HUB / "model-output" / model / f"{r}-{model}.csv"
        if not f.exists():
            continue
        d = pd.read_csv(f, dtype={"location": str, "output_type_id": str})
        d = d[(d.target == "wk inc flu hosp") & (d.output_type == "quantile") & (d.horizon >= 0)]
        d["output_type_id"] = d.output_type_id.astype(float)
        out.append(d)
    return pd.concat(out)


def our_forecast(ref, theta, streams=("hosp", "ww", "ili"), n_samp=2000):
    ref = pd.Timestamp(ref)
    end = ref - pd.Timedelta(days=7)
    p = build_panel(end, hosp_as_of=ref - pd.Timedelta(days=3), streams=streams)
    fr = m.run_filter(m.make_obs(p), theta)
    sims = m.simulate(fr, p.pop, n_samp=n_samp)
    return m.forecast_table(p, sims, ref)


def score(fc: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    t = truth.rename(columns={"date": "target_end_date", "hosp": "truth"})
    t["target_end_date"] = t.target_end_date.dt.strftime("%Y-%m-%d")
    fc = fc.copy()
    fc["reference_date"] = fc.reference_date.astype(str)
    fc["target_end_date"] = fc.target_end_date.astype(str)
    d = fc.merge(t, on=["location", "target_end_date"], how="inner")
    return wis(d)


def coverage(fc: pd.DataFrame, truth: pd.DataFrame, levels=(0.5, 0.95)) -> dict:
    t = truth.rename(columns={"date": "target_end_date", "hosp": "truth"})
    t["target_end_date"] = t.target_end_date.dt.strftime("%Y-%m-%d")
    d = fc.astype({"target_end_date": str}).merge(t, on=["location", "target_end_date"])
    out = {}
    for lv in levels:
        lo, hi = round((1 - lv) / 2, 3), round(1 - (1 - lv) / 2, 3)
        k = ["reference_date", "location", "horizon"]
        a = d[np.isclose(d.output_type_id, lo)].set_index(k)
        b = d[np.isclose(d.output_type_id, hi)].set_index(k)
        j = a[["value", "truth"]].join(b[["value"]], rsuffix="_hi")
        out[lv] = float(((j.truth >= j.value) & (j.truth <= j.value_hi)).mean())
    return out


def latest_truth():
    return load_hosp(None)
