"""Comparison against each disease's own history.

Figure 1 follows MMWR's old "Figure I" method: the current 4-week total is
compared with 4-week totals from the same point in each baseline year, plus
the 4-week periods just before and after it (3 per year). The ratio is
current / mean(history). A disease is above baseline at a ratio of 1.2 or
more and below baseline at 0.8 or less; the historical limits (mean +/- 2 SD)
are reported alongside.
"""
from __future__ import annotations

import math
import statistics

from .common import mmwr_weeks_in_year

Key = tuple[int, int]  # (MMWR year, MMWR week)


def week_index(first_year: int, last_key: Key) -> tuple[list[Key], dict[Key, int]]:
    """Every MMWR week from first_year week 1 through last_key, in order."""
    keys: list[Key] = []
    year = first_year
    while year <= last_key[0]:
        n = mmwr_weeks_in_year(year)
        last = last_key[1] if year == last_key[0] else n
        keys.extend((year, w) for w in range(1, last + 1))
        year += 1
    return keys, {k: i for i, k in enumerate(keys)}


def same_week(year: int, week: int) -> Key:
    """The comparable week in another year (week 53 maps to 52 in 52-week years)."""
    return (year, min(week, mmwr_weeks_in_year(year)))


def window_sum(values: dict[Key, int | None], keys: list[Key], end: int, n: int) -> int | None:
    """Sum of the n weeks ending at position `end`; None if any week is missing or out of range."""
    start = end - n + 1
    if start < 0 or end >= len(keys):
        return None
    total = 0
    for i in range(start, end + 1):
        v = values.get(keys[i])
        if v is None:
            return None
        total += v
    return total


def figure1(values: dict[Key, int | None], keys: list[Key], pos: dict[Key, int], current: Key,
            baseline_years: list[int], n: int = 4, sd_mult: float = 2.0, min_mean: float = 5.0,
            above: float = 1.2, below: float = 0.8) -> dict:
    cur_total = window_sum(values, keys, pos[current], n)
    history: list[int] = []
    for year in baseline_years:
        k = same_week(year, current[1])
        if k not in pos:
            continue
        i = pos[k]
        for end in (i - n, i, i + n):  # preceding, comparison, following
            s = window_sum(values, keys, end, n)
            if s is not None:
                history.append(s)

    out = {"current": cur_total, "n_hist": len(history), "mean": None, "sd": None,
           "ratio": None, "lo": None, "hi": None, "beyond_limits": None, "status": None}
    if cur_total is None:
        out["status"] = "incomplete"
        return out
    if len(history) < max(3, len(baseline_years)):
        out["status"] = "no_history"
        return out

    mean = statistics.fmean(history)
    sd = statistics.stdev(history) if len(history) > 1 else 0.0
    out["mean"], out["sd"] = round(mean, 2), round(sd, 2)
    if mean < min_mean and cur_total < min_mean:
        out["status"] = "sparse"
        return out
    if mean <= 0:
        out["status"] = "above" if cur_total > 0 else "normal"
        return out

    upper, lower = mean + sd_mult * sd, mean - sd_mult * sd
    out["ratio"] = round(cur_total / mean, 3)
    out["hi"] = round(upper / mean, 3)
    out["lo"] = round(max(lower, 0.0) / mean, 3)
    ratio = cur_total / mean
    out["beyond_limits"] = cur_total > upper or cur_total < lower
    shown = round(ratio, 1)  # compare what readers see: 1.19 prints as 1.2x, so it counts as 1.2x
    if shown >= above:
        out["status"] = "above"
    elif shown <= below:
        out["status"] = "below"
    else:
        out["status"] = "normal"
    return out


def trailing_mean(values: dict[Key, int | None], keys: list[Key], end: int, n: int) -> float | None:
    s = window_sum(values, keys, end, n)
    return None if s is None else round(s / n, 2)


def season(values: dict[Key, int | None], keys: list[Key], pos: dict[Key, int], current: Key,
           baseline_years: list[int], smooth: int = 3) -> dict:
    """Weekly curves for the small-multiple panels (trailing mean over `smooth` weeks)."""
    year, cur_week = current
    n_weeks = mmwr_weeks_in_year(year)
    this_year, lo, hi, med = [], [], [], []
    for w in range(1, n_weeks + 1):
        k = (year, w)
        this_year.append(trailing_mean(values, keys, pos[k], smooth) if w <= cur_week and k in pos else None)
        hist = []
        for by in baseline_years:
            hk = same_week(by, w)
            if hk in pos:
                v = trailing_mean(values, keys, pos[hk], smooth)
                if v is not None:
                    hist.append(v)
        if hist:
            lo.append(min(hist))
            hi.append(max(hist))
            med.append(round(statistics.median(hist), 2))
        else:
            lo.append(None)
            hi.append(None)
            med.append(None)
    return {"this_year": this_year, "band_lo": lo, "band_hi": hi, "median": med}


def log2_position(ratio: float | None) -> float | None:
    """Helper for tests and the OG image: where a ratio falls on a log2 axis."""
    if ratio is None or ratio <= 0:
        return None
    return math.log2(ratio)
