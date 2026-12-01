import datetime as dt
import json
import re

import pytest

from pipeline import baseline_stats as bs
from pipeline import build_site, content, nndss, sample, signals
from pipeline.common import (CONFIG, area_code, is_safe_url, load_json, mmwr_week_end, mmwr_week_of,
                             mmwr_weeks_in_year)


# --- MMWR weeks ------------------------------------------------------------------

@pytest.mark.parametrize("year,week,end", [
    (2026, 1, "2026-01-10"),   # Jan 1 2026 is a Thursday, so week 1 starts Jan 4
    (2025, 1, "2025-01-04"),
    (2024, 52, "2024-12-28"),
    (2025, 53, "2026-01-03"),
])
def test_mmwr_week_end(year, week, end):
    assert mmwr_week_end(year, week).isoformat() == end


def test_mmwr_round_trip_and_53_week_years():
    assert mmwr_weeks_in_year(2025) == 53
    assert mmwr_weeks_in_year(2024) == 52
    for y, w in [(2026, 1), (2025, 53), (2023, 30)]:
        assert mmwr_week_of(mmwr_week_end(y, w)) == (y, w)


def test_area_names_across_years():
    assert area_code("U.S. Residents") == "US"
    assert area_code("US RESIDENTS") == "US"
    assert area_code("NEW YORK CITY") == "NYC"
    assert area_code("New York") == "NY"
    assert area_code("East North Central") is None


# --- Figure 1 --------------------------------------------------------------------

def flat_series(level, years=(2022, 2023, 2024, 2025, 2026), last=(2026, 20)):
    vals = {}
    for y in years:
        for w in range(1, mmwr_weeks_in_year(y) + 1):
            if (y, w) <= last:
                vals[(y, w)] = level
    return vals


def test_figure1_flat_history_is_normal():
    vals = flat_series(10)
    keys, pos = bs.week_index(2022, (2026, 20))
    r = bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])
    assert r["current"] == 40 and r["n_hist"] == 9 and r["ratio"] == 1.0
    assert r["status"] == "normal"


def test_figure1_spike_is_above_and_missing_is_incomplete():
    vals = flat_series(10)
    for i, y in enumerate((2023, 2024, 2025)):  # a little history noise so sd > 0
        vals[(y, 20)] = 10 + i
    for w in range(17, 21):
        vals[(2026, w)] = 30
    keys, pos = bs.week_index(2022, (2026, 20))
    r = bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])
    assert r["status"] == "above" and r["ratio"] > 2.5
    vals[(2026, 19)] = None
    assert bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])["status"] == "incomplete"


def test_figure1_ratio_thresholds():
    keys, pos = bs.week_index(2022, (2026, 20))
    for level, expected in ((1100, "normal"), (1200, "above"), (860, "normal"), (850, "below"), (800, "below")):
        vals = flat_series(1000)
        for w in range(17, 21):
            vals[(2026, w)] = level
        assert bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])["status"] == expected, level


def test_figure1_sparse():
    vals = flat_series(0)
    keys, pos = bs.week_index(2022, (2026, 20))
    assert bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])["status"] == "sparse"


def test_parse_count_flags():
    assert nndss.parse_count("12", None) == 12
    assert nndss.parse_count("3.0", None) == 3
    assert nndss.parse_count(None, "-") == 0
    assert nndss.parse_count(None, "U") is None
    assert nndss.parse_count(None, "NP") is None


def test_label_by_year_and_summing():
    d = {"id": "m", "labels": {"default": ["Measles, Indigenous", "Measles, Imported"], "2022": "Measles"}}
    assert nndss.labels_for(d, 2022) == ["Measles"]
    assert nndss.labels_for(d, 2025) == ["Measles, Indigenous", "Measles, Imported"]
    rows = [{"states": "U.S. Residents", "year": "2025", "week": "3", "label": "MEASLES, INDIGENOUS", "m1": "4"},
            {"states": "U.S. Residents", "year": "2025", "week": "3", "label": "Measles, Imported", "m1_flag": "-"},
            {"states": "Indiana", "year": "2025", "week": "3", "label": "Measles, Imported", "m1_flag": "U"},
            {"states": "Indiana", "year": "2025", "week": "3", "label": "Measles, Indigenous", "m1": "2"}]
    s = nndss.build_series(rows, {"diseases": [d]})
    assert s["m"]["US"][(2025, 3)] == 4 and s["m"]["IN"][(2025, 3)] == 2


def test_full_compute_on_synthetic_rows():
    cfg = load_json(CONFIG / "baseline.json")
    rows = sample.synthetic_rows(cfg, (2026, 40))
    summary, areas = nndss.compute(nndss.build_series(rows, cfg), cfg, sample=True, rows=rows)
    assert summary["current"]["week"] == 40
    assert summary["headline"]["total"] == len(cfg["diseases"])
    assert summary["results"]["US"]["pertussis"]["status"] == "above"
    assert len(areas["US"]["season"]["pertussis"]["this_year"]) == mmwr_weeks_in_year(2026)
    watch = summary["watchlist"]
    assert watch[0]["id"] == "measles" and watch[0]["ytd"] > 0
    assert "measles" not in summary["results"]["US"]
    assert {w["id"] for w in watch} >= {"ebola", "zika", "chikungunya", "dengue"}


# --- signals ---------------------------------------------------------------------

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Measles outbreak grows in Texas county</title><link>https://example.org/a</link>
<pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;12 new cases confirmed&lt;/p&gt;</description></item>
<item><title>Bad link</title><link>javascript:alert(1)</link><pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Texas measles outbreak grows</title><link rel="alternate" href="https://example.org/b"/>
<updated>2026-11-30T12:00:00Z</updated><summary>more cases</summary></entry></feed>"""


def test_parse_rss_and_atom():
    r = signals.parse_feed(RSS)
    assert r[0]["title"].startswith("Measles") and r[0]["text"] == "12 new cases confirmed"
    a = signals.parse_feed(ATOM)
    assert a[0]["link"] == "https://example.org/b" and a[0]["published"].year == 2026


def test_unsafe_links_rejected():
    assert not is_safe_url("javascript:alert(1)")
    assert not is_safe_url("data:text/html,hi")
    assert is_safe_url("https://example.org/x")


def test_signals_run_dedupes_and_filters(monkeypatch, tmp_path):
    monkeypatch.setattr(signals, "PROCESSED", tmp_path)
    monkeypatch.setattr(signals, "now_utc", lambda: dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc))
    feeds = {"rss": RSS, "atom": ATOM}

    def fake_fetch(url):
        return feeds["atom" if "atom" in url else "rss"]

    cfg = load_json(CONFIG / "signals.json")
    cfg["feeds"] = [{"id": "a", "name": "Official", "type": "rss", "kind": "official", "weight": 3, "url": "https://x/rss"},
                    {"id": "b", "name": "News", "type": "rss", "kind": "news", "weight": 1, "url": "https://x/atom"}]
    monkeypatch.setattr(signals, "load_json", lambda p: cfg if p.name == "signals.json" else {"overrides": {}})
    out = signals.run(fetch=fake_fetch)
    assert len(out["items"]) == 1, out
    item = out["items"][0]
    assert item["source"] == "Official" and item["similar"] == 1 and item["disease"] == "Measles"


# --- content ------------------------------------------------------------------------

def test_note_parsing():
    n = content.parse_note("issue: 4\ndate: 2026-12-01\n---\nFirst para.\n\nSecond   para.\n")
    assert n["issue"] == 4 and n["paragraphs"] == ["First para.", "Second para."]


def test_papers_require_https():
    p = content.build_papers({"papers": [{"title": "ok", "url": "https://doi.org/x"},
                                         {"title": "bad", "url": "http://x.org"},
                                         {"title": "worse", "url": "javascript:alert(1)"}]})
    assert [x["title"] for x in p["papers"]] == ["ok"]


def test_emerging_trend(tmp_path):
    (tmp_path / "ev.csv").write_text("date,cum_cases,cum_deaths,source_url\n"
                                     "2026-10-03,5,0,\n2026-10-10,10,1,\n2026-10-17,20,1,\n"
                                     "2026-10-24,40,2,\n2026-10-31,80,3,\n")
    cfg = {"events": [{"id": "ev", "pathogen": "X", "place": "Y", "declared": "2026-10-01", "active": True},
                      {"id": "../etc", "pathogen": "bad"}]}
    out = content.build_emerging(cfg, tmp_path, dt.date(2026, 11, 1))
    assert len(out["active"]) == 1
    ev = out["active"][0]
    assert ev["status"] == "growing" and ev["cases"] == 80 and ev["day"] == 31


# --- site ---------------------------------------------------------------------------

def test_sample_site_build_is_locked_down(tmp_path, monkeypatch):
    monkeypatch.setattr(sample, "SAMPLE", tmp_path / "sample")
    sample.run()
    out = build_site.build(tmp_path / "sample" / "processed", out=tmp_path / "site")
    index = (out / "index.html").read_text()
    assert "{{" not in index
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', index).group(1)
    assert "default-src &#x27;none&#x27;" in csp and "unsafe-inline" not in csp
    # no inline scripts or inline styles anywhere in the templates
    for page in ("index.html", "respiratory.html", "methods.html", "404.html"):
        html = (out / page).read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), page
        assert "style=" not in html, page
    assert json.loads((out / "data" / "baseline.json").read_text())["sample"] is True
    assert list((out / "og").glob("*.png"))
    assert not (out / "CNAME").exists()


# --- respiratory -------------------------------------------------------------------

from pipeline import resp  # noqa: E402


def test_wval_categories_match_cdc_cut_points():
    assert resp.category("SARS-CoV-2", 2.6) == "Very Low"
    assert resp.category("SARS-CoV-2", 2.61) == "Low"
    assert resp.category("Influenza A virus", 15.7) == "Very High"
    assert resp.category("RSV", 5.0) == "Moderate"


def test_quantile_rows_keep_us_forecast_horizons_only():
    rows = [
        {"location": "US", "target": "t", "output_type": "quantile", "horizon": "-1", "output_type_id": "0.5",
         "target_end_date": "2026-11-21", "value": "9"},
        {"location": "US", "target": "t", "output_type": "quantile", "horizon": "0", "output_type_id": "0.50",
         "target_end_date": "2026-11-28", "value": "10"},
        {"location": "01", "target": "t", "output_type": "quantile", "horizon": "0", "output_type_id": "0.5",
         "target_end_date": "2026-11-28", "value": "99"},
        {"location": "US", "target": "t", "output_type": "pmf", "horizon": "0", "output_type_id": "increase",
         "target_end_date": "2026-11-28", "value": "0.3"},
    ]
    assert resp.quantile_rows(rows, "t") == {"2026-11-28": {"0.5": 10.0}}


def test_validators_reject_bad_output():
    bad = {"hubs": [{"id": "flu", "targets": {"ed": {"ensemble": [{"date": "2026-12-05", "q025": 0.1, "q50": 0.05, "q975": 0.2}]}}}]}
    with pytest.raises(ValueError):
        resp.validate_forecasts(bad)
    with pytest.raises(ValueError):
        resp.validate_rt({"estimates": [{"lower": 1.2, "median": 1.0, "upper": 1.3}]})


def test_failed_source_keeps_previous_file(tmp_path):
    (tmp_path / "rt.json").write_text('{"keep": true}')

    def boom():
        raise OSError("network down")
    assert resp.build_one("rt", boom, resp.validate_rt, tmp_path) is False
    assert json.loads((tmp_path / "rt.json").read_text()) == {"keep": True}
