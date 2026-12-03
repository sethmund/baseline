"""State flu forecast: the joint latent-incidence model (pipeline/fluforecast) run on the latest data.

Clones the source data (FluSight hub for NHSN admissions and the ensemble, PopHIVE for NWSS wastewater and
ILINet) into .cache/flu, fits the model and writes data/processed/flu.json for the Forecasts page.
If anything fails, the previous flu.json is kept.
"""
from __future__ import annotations

import json
import logging
import subprocess
import warnings
from pathlib import Path

from .common import PROCESSED, load_json, now_utc, write_if_changed

log = logging.getLogger(__name__)

MODEL = "Endemicity-JointLatent"
HIST_WEEKS = 26
SOURCES = [
    ("https://github.com/cdcepi/FluSight-forecast-hub", "FluSight-forecast-hub",
     ["/target-data/", "/auxiliary-data/locations.csv",
      "/model-output/FluSight-ensemble/2025-1*", "/model-output/FluSight-ensemble/2026-*",
      "/model-output/FluSight-baseline/2025-1*", "/model-output/FluSight-baseline/2026-*"]),
    ("https://github.com/PopHIVE/Ingest", "PopHIVE-Ingest",
     ["/data/wastewater/standard/", "/data/delphi_ili_fluview/standard/"]),
]


def fetch(raw: Path) -> None:
    """Shallow, sparse clones of the source repos (about 10 seconds)."""
    raw.mkdir(parents=True, exist_ok=True)
    for url, name, paths in SOURCES:
        d = raw / name
        git = ["git", "-C", str(d)]
        if not (d / ".git").exists():
            subprocess.run(["git", "clone", "--depth", "1", "--filter=blob:none", "--no-checkout", url, str(d)],
                           check=True, capture_output=True)
        else:
            subprocess.run(git + ["fetch", "--depth", "1", "origin", "HEAD"], check=True, capture_output=True)
            subprocess.run(git + ["reset", "-q", "--hard", "FETCH_HEAD"], check=True, capture_output=True)
        subprocess.run(git + ["sparse-checkout", "set", "--no-cone", *paths], check=True, capture_output=True)
        subprocess.run(git + ["checkout", "-q", "HEAD"], check=True, capture_output=True)


def trend(p_grow: float) -> str:
    return ("Growing" if p_grow > 0.9 else "Likely growing" if p_grow > 0.75 else
            "Not changing" if p_grow >= 0.25 else "Likely declining" if p_grow >= 0.1 else "Declining")


ENS_QUANTILES = [0.025, 0.25, 0.5, 0.75, 0.975]
ENS_CATEGORIES = {"large_decrease": "Large decrease", "decrease": "Decrease", "stable": "Stable",
                  "increase": "Increase", "large_increase": "Large increase"}


def ensemble(hub: Path, ref: str) -> dict:
    """FluSight ensemble for one reference date: {location: {"fc": 4 horizons x 5 quantiles, "cat": label}}.

    cat is the ensemble's most likely rate-change category at horizon 1 (CDC's own trend target)."""
    import pandas as pd
    f = hub / "model-output" / "FluSight-ensemble" / f"{ref}-FluSight-ensemble.csv"
    if not f.exists():
        log.warning("no FluSight ensemble file for %s", ref)
        return {}
    d = pd.read_csv(f, dtype={"location": str, "output_type_id": str})
    out: dict[str, dict] = {}
    q = d[(d.target == "wk inc flu hosp") & (d.output_type == "quantile") & (d.horizon >= 0)].copy()
    q["qv"] = q.output_type_id.astype(float).round(3)
    for loc, g in q.groupby("location"):
        by = {(int(h), qv): float(v) for h, qv, v in zip(g.horizon, g.qv, g.value)}
        fc = [[round(by[(h, x)], 1) if (h, x) in by else None for x in ENS_QUANTILES] for h in range(4)]
        out[loc] = {"fc": fc, "cat": None}
    c = d[(d.target == "wk flu hosp rate change") & (d.output_type == "pmf") & (d.horizon == 1)]
    for loc, g in c.groupby("location"):
        best = g.loc[g.value.idxmax(), "output_type_id"]
        out.setdefault(loc, {"fc": None, "cat": None})["cat"] = ENS_CATEGORIES.get(best)
    return out


def ens_fields(e: dict | None, k: float, last) -> dict:
    """Per-state ensemble fields for flu.json, on the same footing as the model's fc/fc_rate/chg2."""
    fc = (e or {}).get("fc")
    med = [q[2] if q else None for q in fc] if fc else None
    ok = last is not None and last == last   # not NaN
    return {
        "ens_fc": fc,
        "ens_rate": [None if v is None else round(v * k, 2) for v in med] if med else None,
        "ens_chg2": (None if not med or med[1] is None or not ok
                     else round(100 * (med[1] - last) / max(last, 1), 1)),
        "ens_trend": (e or {}).get("cat"),
    }


def forecast() -> dict:
    import numpy as np
    import pandas as pd

    from .fluforecast import backtest as bt, model as m
    from .fluforecast.data import build_panel

    warnings.filterwarnings("ignore", category=RuntimeWarning)
    ref = bt.latest_truth().date.max() + pd.Timedelta(days=7)   # FluSight reference date: horizon 0 ends here
    end = ref - pd.Timedelta(days=7)
    p = build_panel(end)
    obs = m.make_obs(p)
    theta_mle = m.fit_theta(obs, maxiter=2000)
    theta = m.tuned(theta_mle)
    fr = m.run_filter(obs, theta)
    zs, Ps = m.smooth(fr)
    sims = m.simulate(fr, p.pop, n_samp=4000)

    # current growth from the MLE filter (TUNED only governs forecast spread)
    fr_mle = m.run_filter(obs, theta_mle)
    zT, PT = fr_mle.zf[:, -1], fr_mle.Pf[:, -1]
    g_mu = zT[:, m.IX] - zT[:, m.IX1]
    g_sd = np.sqrt(PT[:, m.IX, m.IX] + PT[:, m.IX1, m.IX1] - 2 * PT[:, m.IX, m.IX1])
    rng = np.random.default_rng(7)
    rt_now = m.growth_to_rt(g_mu[:, None] + g_sd[:, None] * rng.standard_normal((len(g_mu), 4000)))

    ens = ensemble(bt.HUB, str(ref.date()))

    def num(v, d=1):
        return None if v is None or np.isnan(v) else round(float(v), d)

    states = {}
    hosp = sims["hosp"]
    for li, row in p.loc.iterrows():
        k = 1e5 / row.population
        H = p.hosp[li]
        mu = zs[li, :, m.IX1]
        sd = np.sqrt(np.clip(Ps[li, :, m.IX1, m.IX1], 0, None))
        fit = np.exp(np.stack([mu - 1.96 * sd, mu, mu + 1.96 * sd])) / k
        qs = np.quantile(hosp[li], [0.025, 0.25, 0.5, 0.75, 0.975], axis=0)   # 5 quantiles x 4 horizons
        last = H[-1]
        pg = float((rt_now[li] > 1).mean())
        states[row.location] = {
            "name": row.location_name, "abbr": row.abbreviation,
            "dates": [str(d.date()) for d in p.dates[-HIST_WEEKS:]],
            "hosp": [None if np.isnan(v) else int(v) for v in H[-HIST_WEEKS:]],
            "fit": [[num(a), num(b), num(c)] for a, b, c in zip(*fit[:, -HIST_WEEKS:])],
            "fc_dates": [str((ref + pd.Timedelta(weeks=h)).date()) for h in range(4)],
            "fc": [[num(v) for v in qs[:, h]] for h in range(4)],
            "fc_rate": [num(qs[2, h] * k, 2) for h in range(4)],
            "chg2": None if not last or np.isnan(last) else num(100 * (qs[2, 1] - last) / max(last, 1)),
            "rt": [num(x, 3) for x in np.quantile(rt_now[li], [0.05, 0.5, 0.95])],
            "p_grow": round(pg, 3), "trend": trend(pg),
            **ens_fields(ens.get(row.location), k, None if np.isnan(last) else float(last)),
            "last": None if np.isnan(last) else int(last),
            "last_rate": None if np.isnan(last) else num(last * k, 2),
        }
    backtest = load_json(Path(__file__).parent / "fluforecast" / "backtest_summary.json")
    return {"model": MODEL, "reference_date": str(ref.date()), "data_through": str(end.date()),
            "backtest": backtest, "states": states}


def validate(d: dict) -> None:
    us = d["states"]["US"]
    assert len(d["states"]) >= 50, "too few locations"
    assert us["last"] and all(q[2] and q[2] > 0 for q in us["fc"]), "empty US forecast"


def run(out_dir: Path = PROCESSED, raw: Path | None = None) -> bool:
    from .fluforecast.data import RAW
    try:
        fetch(raw or RAW)
        data = forecast()
        validate(data)
    except Exception as e:   # keep last week's forecast on the site
        log.warning("flu forecast failed, keeping the previous file: %s", e)
        return False
    path = out_dir / "flu.json"
    previous = load_json(path) if path.exists() else {}
    if previous.get("reference_date") == data["reference_date"] and previous.get("states") == data["states"]:
        log.info("flu forecast unchanged (%s)", data["reference_date"])
        return False
    data["generated"] = now_utc().isoformat()
    write_if_changed(path, data, compact=True)
    us = data["states"]["US"]
    log.info("flu forecast %s: US last %s, median h3 %s, Rt %s", data["reference_date"], us["last"],
             us["fc"][3][2], us["rt"][1])
    return True
