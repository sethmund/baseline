"""Joint latent-incidence model fit with a batched extended Kalman filter.

Latent state per location (weekly):
    x_t   log flu incidence (infection-timed), scaled so that NHSN admissions/100k
          one week later equal exp(x)        -> IHR is absorbed into the scale
    x1_t  x_{t-1} (carried for lagged observations)
    r_t   weekly log growth rate, AR(1):  r_{t+1} = rho * r_t + eps_r
    aW, lbW   wastewater signal offset and log background
    aI, lbI   ILINet signal offset and log background (non-flu ILI)

Dynamics:  x_{t+1} = x_t + r_t + eps_x ; static terms follow slow random walks.

Observations (all on log scale):
    NHSN   log((H+0.5)/pop*1e5) = x1_t                      + e,  var 1/(H+0.5) + tauH^2
    WVAL   log(WVAL)            = log(e^lbW + e^(xw + aW))  + e,  var tauW^2
    ILI    log(ILI%)            = log(e^lbI + e^(xi + aI))  + e,  var binom + tauI^2
where xw, xi mix x_t and x_{t-1} by stream-specific lags. Wastewater is treated as a
signal (scale + lag + floor), not a shedding model, with beta fixed at 1 so its slope
informs growth directly. Wastewater and ILI updates use a robust (Huber-type) variance
inflation for outliers. Hyperparameters are shared across locations (pooled MLE).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from .data import Panel

NS = 7
IX, IX1, IR, IAW, IBW, IAI, IBI = range(NS)

# lag of each stream behind infection timing, as fraction of a week mixing x_t and x_{t-1}
LAG_W = 0.3   # shedding starts near symptom onset
LAG_I = 0.5   # onset + care-seeking
HUBER_C = 2.5

PARAM_NAMES = ["rho", "sig_r", "sig_x", "tau_h", "tau_w", "tau_i", "sig_a", "sig_b"]
THETA0 = np.array([0.85, 0.15, 0.05, 0.15, 0.30, 0.10, 0.01, 0.05])


@dataclass
class Obs:
    y: np.ndarray      # L x W
    R0: np.ndarray     # L x W base variance (excluding tau^2)


def make_obs(p: Panel) -> dict[str, Obs]:
    pop = p.pop[:, None]
    H = p.hosp
    yH = np.log((H + 0.5) / pop * 1e5)
    RH = 1.0 / (H + 0.5)
    yW = np.log(np.clip(p.wval, 0.3, None))
    RW = np.zeros_like(yW)
    pct = 100 * p.ili_num / p.ili_den
    yI = np.log(np.clip(pct, 0.05, None))
    frac = pct / 100
    RI = (1 - frac) / (p.ili_num + 0.5)
    # Christmas/New Year: denominator collapses and ILI% spikes -> inflate variance
    md = p.dates.month * 100 + p.dates.day
    hol = ((md >= 1222) | (md <= 108))
    RI = RI + np.where(hol[None, :], 0.04, 0.0)
    return {"h": Obs(yH, RH), "w": Obs(yW, RW), "i": Obs(yI, RI)}


def _transition(rho):
    F = np.eye(NS)
    F[IX, IR] = 1.0
    F[IX1, IX1] = 0.0
    F[IX1, IX] = 1.0
    F[IR, IR] = rho
    return F


def _Q(th):
    rho, sr, sx, th_, tw, ti, sa, sb = th
    q = np.zeros(NS)
    q[IX] = sx ** 2
    q[IR] = sr ** 2
    q[[IAW, IAI]] = sa ** 2      # signal scale (ascertainment) drifts slowly
    q[[IBW, IBI]] = sb ** 2      # backgrounds (non-flu ILI, WVAL floor) drift faster
    return np.diag(q)


def _init(obs: dict[str, Obs]):
    L = obs["h"].y.shape[0]
    z = np.zeros((L, NS))
    P = np.zeros((L, NS, NS))
    yh = obs["h"].y
    first = np.nanmean(yh[:, :3], axis=1)
    z[:, IX] = np.where(np.isfinite(first), first, -1.0)
    z[:, IX1] = z[:, IX]
    z[:, IAW] = 0.0
    z[:, IBW] = 0.0
    z[:, IAI] = 0.5
    lowI = np.nanpercentile(obs["i"].y, 10, axis=1)
    z[:, IBI] = np.where(np.isfinite(lowI), lowI, 0.0)
    var = np.array([1.0, 1.0, 0.1, 4.0, 0.1, 4.0, 0.25])
    P[:] = np.diag(var)
    return z, P


def _h_signal(z, lag, ia, ib):
    xs = (1 - lag) * z[:, IX] + lag * z[:, IX1]
    s = np.exp(xs + z[:, ia])
    b = np.exp(z[:, ib])
    h = np.log(b + s)
    w = s / (b + s)
    J = np.zeros_like(z)
    J[:, IX] = w * (1 - lag)
    J[:, IX1] = w * lag
    J[:, ia] = w
    J[:, ib] = 1 - w
    return h, J


def _update(z, P, y, R, h, J, robust):
    """Scalar EKF update for every location at once; NaN y -> skipped."""
    ok = np.isfinite(y)
    if not ok.any():
        return z, P, 0.0
    v = np.where(ok, y - h, 0.0)
    PJ = np.einsum("lij,lj->li", P, J)
    S0 = np.einsum("li,li->l", J, PJ)
    S = S0 + R
    if robust:
        zsc = np.abs(v) / np.sqrt(S)
        infl = np.where(zsc > HUBER_C, (zsc / HUBER_C) ** 2, 1.0)
        S = S0 + R * infl
    S = np.where(ok, S, 1.0)
    K = PJ / S[:, None]
    K[~ok] = 0.0
    z = z + K * v[:, None]
    P = P - np.einsum("li,lj->lij", K, PJ)
    P = 0.5 * (P + np.transpose(P, (0, 2, 1)))
    ll = np.where(ok, -0.5 * (np.log(2 * np.pi * S) + v ** 2 / S), 0.0)
    return z, P, ll.sum()


@dataclass
class FilterResult:
    zf: np.ndarray   # L x W x NS filtered
    Pf: np.ndarray
    zp: np.ndarray   # predicted (prior) at each t
    Pp: np.ndarray
    loglik: float
    theta: np.ndarray = field(default=None)


def run_filter(obs: dict[str, Obs], theta, keep=True) -> FilterResult:
    rho, sr, sx, th_, tw, ti = theta[:6]
    F = _transition(rho)
    Q = _Q(theta)
    yH, RH = obs["h"].y, obs["h"].R0 + th_ ** 2
    yW, RW = obs["w"].y, obs["w"].R0 + tw ** 2
    yI, RI = obs["i"].y, obs["i"].R0 + ti ** 2
    L, W = yH.shape
    z, P = _init(obs)
    total = 0.0
    if keep:
        zf = np.zeros((L, W, NS)); Pf = np.zeros((L, W, NS, NS))
        zp = np.zeros((L, W, NS)); Pp = np.zeros((L, W, NS, NS))
    JH = np.zeros((L, NS)); JH[:, IX1] = 1.0
    for t in range(W):
        if t > 0:
            z = z @ F.T
            P = F @ P @ F.T + Q
        if keep:
            zp[:, t], Pp[:, t] = z, P
        z, P, ll = _update(z, P, yH[:, t], RH[:, t], z[:, IX1], JH, robust=False); total += ll
        h, J = _h_signal(z, LAG_W, IAW, IBW)
        z, P, ll = _update(z, P, yW[:, t], RW[:, t], h, J, robust=True); total += ll
        h, J = _h_signal(z, LAG_I, IAI, IBI)
        z, P, ll = _update(z, P, yI[:, t], RI[:, t], h, J, robust=True); total += ll
        if keep:
            zf[:, t], Pf[:, t] = z, P
    if not keep:
        return FilterResult(None, None, None, None, total)
    return FilterResult(zf, Pf, zp, Pp, total, np.asarray(theta))


def smooth(fr: FilterResult) -> tuple[np.ndarray, np.ndarray]:
    """Rauch-Tung-Striebel smoother."""
    F = _transition(fr.theta[0])
    zs = fr.zf.copy(); Ps = fr.Pf.copy()
    W = zs.shape[1]
    for t in range(W - 2, -1, -1):
        Pp1 = fr.Pp[:, t + 1]
        G = fr.Pf[:, t] @ F.T @ np.linalg.pinv(Pp1)
        zs[:, t] = fr.zf[:, t] + np.einsum("lij,lj->li", G, zs[:, t + 1] - fr.zp[:, t + 1])
        Ps[:, t] = fr.Pf[:, t] + G @ (Ps[:, t + 1] - Pp1) @ np.transpose(G, (0, 2, 1))
    return zs, Ps


# ---------- hyperparameter estimation ----------
_LO = np.array([0.0, 0.01, 0.005, 0.02, 0.05, 0.02, 0.001, 0.001])
_HI = np.array([0.99, 1.0, 0.5, 1.0, 2.0, 1.0, 0.05, 0.3])


def _to_u(th):
    f = (np.asarray(th) - _LO) / (_HI - _LO)
    return np.log(f / (1 - f))


def _from_u(u):
    return _LO + (_HI - _LO) / (1 + np.exp(-u))


def fit_theta(obs, theta0=THETA0, maxiter=400, verbose=False):
    def nll(u):
        th = _from_u(u)
        ll = run_filter(obs, th, keep=False).loglik
        # weak priors to keep the AR(1) away from a random walk and noise from collapsing
        lp = -0.5 * ((th[0] - 0.85) / 0.1) ** 2 - 0.5 * (np.log(th[6] / 0.01) / 0.7) ** 2
        return -(ll + lp)
    res = minimize(nll, _to_u(theta0), method="Nelder-Mead",
                   options={"maxiter": maxiter, "xatol": 1e-3, "fatol": 1e-2})
    th = _from_u(res.x)
    if verbose:
        print("theta:", dict(zip(PARAM_NAMES, np.round(th, 4))), "nll", round(res.fun, 1))
    return th


# ---------- forecasting ----------
GI_SHAPE, GI_SCALE = 4.0, 0.75   # gamma generation interval, mean 3.0 d, sd 1.5 d


def growth_to_rt(r_weekly):
    rd = np.asarray(r_weekly) / 7.0
    return np.clip(1 + rd * GI_SCALE, 1e-3, None) ** GI_SHAPE


QUANTILES = np.array([0.01, 0.025, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5,
                      0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 0.975, 0.99])


def simulate(fr: FilterResult, pop, n_ahead=4, n_samp=4000, seed=1):
    """Sample latent paths forward from the last filtered state.
    Returns dict with hosp samples (L x n_samp x n_ahead) for weeks T+1..T+n_ahead,
    and Rt samples for the current week and ahead."""
    rng = np.random.default_rng(seed)
    th = fr.theta
    rho, sr, sx, th_ = th[0], th[1], th[2], th[3]
    F = _transition(rho)
    zT, PT = fr.zf[:, -1], fr.Pf[:, -1]
    L = zT.shape[0]
    chol = np.linalg.cholesky(PT + 1e-9 * np.eye(NS))
    z = zT[:, None, :] + np.einsum("lij,lsj->lsi", chol, rng.standard_normal((L, n_samp, NS)))
    rt = [growth_to_rt(z[:, :, IR])]
    hosp = np.zeros((L, n_samp, n_ahead))
    for k in range(n_ahead):
        z = z @ F.T
        z[:, :, IX] += sx * rng.standard_normal((L, n_samp))
        z[:, :, IR] += sr * rng.standard_normal((L, n_samp))
        rate = np.exp(z[:, :, IX1] + th_ * rng.standard_normal((L, n_samp)))
        lam = rate * pop[:, None] / 1e5
        hosp[:, :, k] = rng.poisson(np.minimum(lam, 1e7))
        rt.append(growth_to_rt(z[:, :, IR]))
    return {"hosp": hosp, "rt": np.stack(rt, axis=2)}


def forecast_table(p: Panel, sims, reference_date) -> pd.DataFrame:
    ref = pd.Timestamp(reference_date)
    rows = []
    q = np.quantile(sims["hosp"], QUANTILES, axis=1)   # Q x L x H
    for li, code in enumerate(p.loc.location):
        for h in range(q.shape[2]):
            ted = ref + pd.Timedelta(weeks=h)
            for qi, qq in enumerate(QUANTILES):
                rows.append((str(ref.date()), code, h, "wk inc flu hosp", str(ted.date()),
                             "quantile", qq, float(q[qi, li, h])))
    return pd.DataFrame(rows, columns=["reference_date", "location", "horizon", "target",
                                       "target_end_date", "output_type", "output_type_id", "value"])


# Settings chosen by WIS on the 2025-26 FluSight season (see scripts/run_backtest.py).
# The MLE favours persistent growth (rho ~0.7) and tight growth noise, which fits the
# filter well but overshoots at 3-4 week horizons and under-covers; faster reversion of
# growth toward zero plus wider growth noise gave better-calibrated forecasts. Wastewater
# noise is floored because the MLE weight on state WVAL worsened forecasts.
TUNED = {"rho": 0.45, "sig_r": 0.35, "tau_w": 0.6, "tau_h": 0.12}


def tuned(theta):
    th = np.array(theta, float).copy()
    for k, v in TUNED.items():
        i = PARAM_NAMES.index(k)
        th[i] = max(th[i], v) if k == "tau_w" else v
    return th
