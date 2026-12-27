import datetime as dt
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from pipeline import baseline_stats as bs
from pipeline import build_site, feeds, news, nndss, sample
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


# --- NNDSS labels ----------------------------------------------------------------

@pytest.mark.parametrize("did,old,new", [
    ("varicella", "Varicella morbidity", "Varicella disease"),
    ("hepatitis_a", "Hepatitis, A, acute", "Hepatitis A, Confirmed"),
    ("hepatitis_b_acute", "Hepatitis, B, acute", "Hepatitis B, acute"),
])
def test_2023_relabeled_conditions_are_counted_once(did, old, new):
    # CDC published weeks 45-49 of 2023 under both labels, with the same counts
    cfg = load_json(CONFIG / "baseline.json")
    rows = [{"states": "US RESIDENTS", "year": "2023", "week": "46", "label": lab, "m1": "30"} for lab in (old, new)]
    assert nndss.build_series(rows, cfg)[did]["US"][(2023, 46)] == 30


def test_fetch_matches_labels_with_double_spaces(monkeypatch):
    urls = []
    monkeypatch.setattr(nndss, "http_get", lambda url, **kw: urls.append(url) or "[]")
    nndss.fetch_rows(load_json(CONFIG / "baseline.json"), [2026])
    where = parse_qs(urlsplit(urls[0]).query)["$where"][0]
    assert "upper(replace(label,'  ',' ')) in(" in where
    assert "'ARBOVIRAL DISEASES, LA CROSSE VIRUS DISEASE'" in where
    assert nndss.norm_label("Arboviral diseases, La Crosse  virus disease") == "ARBOVIRAL DISEASES, LA CROSSE VIRUS DISEASE"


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


def test_figure1_reporting_gap_zeros_leave_the_history():
    # Nebraska chlamydia: weekly counts in one baseline year, "-" (read as 0) in the others
    vals = flat_series(140)
    for y in (2023, 2024):
        for w in range(1, mmwr_weeks_in_year(y) + 1):
            vals[(y, w)] = 0
    keys, pos = bs.week_index(2022, (2026, 20))
    r = bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])
    assert r["gap_windows"] == 6
    assert r["status"] == "no_history"   # one reporting year is not a baseline
    vals.update({(2024, w): 140 for w in range(1, 53)})
    r = bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])
    assert r["status"] == "normal" and r["ratio"] == 1.0 and r["lo"] == 1.0 and r["n_hist"] == 6


def test_figure1_zero_current_window_with_busy_history_is_incomplete():
    vals = flat_series(140)
    for w in range(17, 21):
        vals[(2026, w)] = 0
    keys, pos = bs.week_index(2022, (2026, 20))
    assert bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])["status"] == "incomplete"


def test_figure1_quiet_zeros_stay_in_the_history():
    # a seasonal disease that is truly near zero at this time of year keeps its zeros
    vals = flat_series(1)
    for y in (2023, 2024, 2025):
        for w in range(13, 28):
            vals[(y, w)] = 0 if y == 2024 else 2
    for w in range(17, 21):
        vals[(2026, w)] = 3
    keys, pos = bs.week_index(2022, (2026, 20))
    r = bs.figure1(vals, keys, pos, (2026, 20), [2023, 2024, 2025])
    assert "gap_windows" not in r and r["n_hist"] == 9


def test_season_band_skips_reporting_gaps():
    vals = flat_series(140)
    for w in range(1, mmwr_weeks_in_year(2023) + 1):
        vals[(2023, w)] = 0
    keys, pos = bs.week_index(2022, (2026, 20))
    s = bs.season(vals, keys, pos, (2026, 20), [2023, 2024, 2025])
    assert min(v for v in s["band_lo"] if v is not None) == 140
    quiet = bs.season(flat_series(0), keys, pos, (2026, 20), [2023, 2024, 2025])
    assert set(quiet["band_lo"]) == {0}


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
    # the sample makes Q fever and tularemia too rare for a baseline: they're kept but don't count
    assert summary["headline"]["total"] == len(cfg["diseases"]) - 2 and summary["headline"]["untracked"] == 2
    assert summary["results"]["US"]["q_fever"]["status"] == "untracked"
    assert summary["results"]["US"]["pertussis"]["status"] == "above"
    other = {w["id"]: w for w in summary["other"]}
    assert "leprosy" in other and other["leprosy"]["ytd"] > 0
    assert len(areas["US"]["season"]["pertussis"]["this_year"]) == mmwr_weeks_in_year(2026)
    watch = summary["watchlist"]
    assert all("off_chart" in w for w in watch)
    assert watch[0]["id"] == "measles" and watch[0]["ytd"] > 0
    assert "measles" not in summary["results"]["US"]
    assert {w["id"] for w in watch} >= {"ebola", "zika", "chikungunya", "dengue"}
    # each area file carries its own watchlist numbers, for the state picker on watchlist disease pages
    us_m = areas["US"]["watch"]["measles"]
    assert us_m["ytd"] == watch[0]["ytd"] and us_m["weekly"] == watch[0]["weekly"]
    states = [c for c in areas if c != "US" and "measles" in areas[c]["watch"]]
    assert states and all(len(areas[c]["watch"]["measles"]["weekly"]) == mmwr_weeks_in_year(2026) for c in states)


# --- feeds and news --------------------------------------------------------------

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Measles outbreak grows in Texas county</title><link>https://example.org/a</link>
<pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;12 new cases confirmed&lt;/p&gt;</description></item>
<item><title>Bad link</title><link>javascript:alert(1)</link><pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Texas measles outbreak grows</title><link rel="alternate" href="https://example.org/b"/>
<updated>2026-11-30T12:00:00Z</updated><summary>more cases</summary></entry></feed>"""

GNEWS = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Texas measles cases climb to 120 - Reuters</title><link>https://news.google.com/rss/articles/A1</link>
<pubDate>Mon, 30 Nov 2026 14:00:00 GMT</pubDate><source url="https://www.reuters.com">Reuters</source></item>
<item><title>Texas measles outbreak: 95 cases - KXAN</title><link>https://news.google.com/rss/articles/A2</link>
<pubDate>Mon, 30 Nov 2026 12:00:00 GMT</pubDate><source url="https://www.kxan.com">KXAN</source></item>
<item><title>Texas measles outbreak reaches 90 cases - KVUE</title><link>https://news.google.com/rss/articles/A3</link>
<pubDate>Mon, 30 Nov 2026 13:00:00 GMT</pubDate><source url="https://www.kvue.com">KVUE</source></item>
<item><title>Opinion: what you need to know about measles - CNN</title><link>https://news.google.com/rss/articles/A4</link>
<pubDate>Mon, 30 Nov 2026 13:30:00 GMT</pubDate><source url="https://www.cnn.com">CNN</source></item>
<item><title>Stock market rallies - AP News</title><link>https://news.google.com/rss/articles/A5</link>
<pubDate>Mon, 30 Nov 2026 13:30:00 GMT</pubDate><source url="https://apnews.com">AP News</source></item>
</channel></rss>"""

NOW = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)


def test_parse_rss_and_atom():
    r = feeds.parse_feed(RSS)
    assert r[0]["title"].startswith("Measles") and r[0]["text"] == "12 new cases confirmed"
    a = feeds.parse_feed(ATOM)
    assert a[0]["link"] == "https://example.org/b" and a[0]["published"].year == 2026


def test_google_news_outlet_and_title():
    items = news.google_news_items(GNEWS)
    assert items[0]["title"] == "Texas measles cases climb to 120"
    assert items[0]["domain"] == "reuters.com" and items[1]["domain"] == "kxan.com"


def test_longest_pathogen_term_wins():
    pats = news.compile_terms(load_json(CONFIG / "news.json")["pathogens"])
    assert news.find_pathogens("Rift Valley fever in Kenya", pats) == ["Rift Valley fever"]
    assert news.find_pathogens("Valley fever cases rise in Arizona", pats) == ["Coccidioidomycosis"]


def test_unsafe_links_rejected():
    assert not is_safe_url("javascript:alert(1)")
    assert not is_safe_url("data:text/html,hi")
    assert is_safe_url("https://example.org/x")


def test_canonical_url_strips_tracking():
    a = news.canonical_url("https://www.Example.org/story/?utm_source=x&id=5&fbclid=abc#top")
    assert a == "https://example.org/story?id=5"
    assert news.canonical_url("http://m.example.org/story/") == "https://example.org/story"


def test_headline_numbers_and_locations():
    assert news.headline_number("Measles cases hit 1,204 in 2026") == 1204
    assert news.headline_number("H5N1 in 2026") == 0
    countries = news.compile_terms(load_json(CONFIG / "news.json")["locations"])
    assert news.find_location("Ebola spreads in DRC", countries) == "Congo"
    assert news.find_location("West Nile in Maricopa County", countries) == "Maricopa County"
    assert news.find_location("New cases in Indiana", countries) == "Indiana"


def run_news(tmp_path, monkeypatch, payloads, state=None):
    cfg = load_json(CONFIG / "news.json")
    cfg["gdelt"]["enabled"] = False

    def fake_fetch(url):
        if "diseaseoutbreaknews" in url:
            return b'{"value": []}'
        return payloads.get("gnews", b"<rss><channel></channel></rss>") if "news.google.com" in url else b"<rss><channel></channel></rss>"
    raw, errors = news.fetch_all(cfg, fake_fetch, pause=0)
    st = state if state is not None else news.load_state(tmp_path / "state.json")
    return news.process(raw, cfg, st, NOW), st


def test_news_clusters_by_pathogen_and_place(tmp_path, monkeypatch):
    items, st = run_news(tmp_path, monkeypatch, {"gnews": GNEWS})
    titles = [i["title"] for i in items]
    # Reuters (wire, higher number) beats the local stories about the same Texas measles outbreak
    assert "Texas measles cases climb to 120" in titles
    assert not any("KXAN" in i["outlet"] or "KVUE" in i["outlet"] for i in items)
    reuters = next(i for i in items if i["domain"] == "reuters.com")
    assert reuters["related"] == 2 and reuters["is_novel"] and reuters["pathogens"] == ["Measles"]
    assert "Stock market rallies" not in titles                   # no pathogen, dropped
    opinion = next((i for i in items if i["title"].startswith("Opinion")), None)
    assert opinion is None or opinion["score"] < reuters["score"]
    for key in ("id", "title", "url", "domain", "tier", "published_at", "pathogens", "score", "is_novel"):
        assert key in reuters


def test_clustering_uses_item_time_not_run_time(tmp_path, monkeypatch):
    U = dt.timezone.utc
    raw = [{"title": "Wisconsin reports 3rd measles outbreak death", "link": "https://www.cbsnews.com/a", "domain": "cbsnews.com",
            "outlet": "CBS News", "published": dt.datetime(2026, 11, 24, 21, 39, tzinfo=U), "text": "", "feed": "t2_0_0", "tier_hint": 2},
           {"title": "Wisconsin confirms 3rd measles-related death as case count reaches 920", "link": "https://www.cidrap.umn.edu/b",
            "domain": "cidrap.umn.edu", "outlet": "", "published": dt.datetime(2026, 11, 24, 22, 32, tzinfo=U), "text": "",
            "feed": "cidrap", "tier_hint": 1}]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)  # run is 6 days later
    assert len(out) == 1 and out[0]["domain"] == "cidrap.umn.edu" and out[0]["related"] == 1


def test_news_second_run_skips_seen_urls(tmp_path, monkeypatch):
    items, st = run_news(tmp_path, monkeypatch, {"gnews": GNEWS})
    again, _ = run_news(tmp_path, monkeypatch, {"gnews": GNEWS}, state=st)
    assert [i["id"] for i in again] == [i["id"] for i in items]   # nothing duplicated
    assert not any(i["is_novel"] and i["id"] not in {x["id"] for x in items} for i in again)


def test_dead_feed_does_not_stop_run():
    cfg = load_json(CONFIG / "news.json")
    cfg["gdelt"]["enabled"] = False

    def flaky(url):
        if "cidrap" in url:
            raise OSError("down")
        return b'{"value": []}' if "diseaseoutbreaknews" in url else b"<rss><channel></channel></rss>"
    raw, errors = news.fetch_all(cfg, flaky, pause=0)
    assert [e["feed"] for e in errors] == ["cidrap"]


def test_rank_spreads_outlets():
    items = [{"domain": d, "score": sc, "published_at": "2026-11-30"} for d, sc in
             [("cidrap.umn.edu", 8), ("cidrap.umn.edu", 7.9), ("cidrap.umn.edu", 7.8), ("wlky.com", 7.5)]]
    assert [i["domain"] for i in news.rank(items, 0.75)][:2] == ["cidrap.umn.edu", "wlky.com"]


def test_same_headline_two_domains_kept_once(tmp_path):
    U = dt.timezone.utc
    raw = [{"title": "Teesside man's meningitis death: inquest", "link": f"https://www.{d}/news/{n}", "domain": d,
            "outlet": "BBC", "published": dt.datetime(2026, 11, 30, 12, n, tzinfo=U), "text": "", "feed": "t2_0_0",
            "tier_hint": 2} for n, d in enumerate(["bbc.com", "bbc.co.uk"])]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert len(out) == 1


def test_agency_search_hits_dropped_but_feeds_kept(tmp_path):
    U = dt.timezone.utc
    base = {"domain": "cdc.gov", "outlet": "CDC", "published": dt.datetime(2026, 11, 28, tzinfo=U), "text": "", "tier_hint": 1}
    raw = [dict(base, title="New World Screwworm Outbreak", link="https://www.cdc.gov/a", feed="t1_sites_0"),
           dict(base, title="HAN: Measles outbreak deaths reported in Wisconsin", link="https://www.cdc.gov/han/b", feed="cdc_emergency")]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert [i["title"][:3] for i in out] == ["HAN"]


@pytest.mark.parametrize("title,n,national", [
    ("Wisconsin confirms its 3rd measles-related death as its 2026 case count reaches 920", 3, False),
    ("Infant dies from measles in Grant County, marking state's fourth death", 4, False),
    ("Ebola deaths top 6,000 in DR Congo", 6000, False),
    ("Dengue: Death toll reaches 535 as 2 more die", 535, False),
    ("Wisconsin baby dies from congenital measles as CDC now tallies 12 US deaths", 12, True),
    ("2 more deaths reported", 0, False),
    ("In-hospital flu shots linked to lower 1-year death rate", 0, False),
    ("Dengue Deaths Top 2025 Toll", 0, False),
    ("Wisconsin reports fourth measles-related death as outbreak surpasses 1,100 cases", 4, False),
    ("Ebola deaths in Congo exceed 6,000, government data show", 6000, False),
    ("Measles deaths top 300 cases", 0, False),
])
def test_death_count(title, n, national):
    assert news.death_count(title) == (n, national)


def test_higher_death_count_replaces_older_report(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, day: {"title": t, "link": f"https://www.{d}/{day}", "domain": d, "outlet": d,
                            "published": dt.datetime(2026, 11, day, tzinfo=U), "text": "", "feed": "t2_0_0", "tier_hint": 2}
    raw = [mk("Wisconsin reports 3rd measles death", "nbcnews.com", 24),
           mk("Wisconsin measles outbreak: 4th death reported", "wsaw.com", 29)]   # 5 days later, lower tier
    st = news.load_state(tmp_path / "s.json")
    out = news.process(raw, load_json(CONFIG / "news.json"), st, NOW)
    assert [i["domain"] for i in out] == ["wsaw.com"] and out[0]["related"] == 1
    assert "death_update" in out[0]["score_reasons"]
    assert st["pairs"]["Measles|Wisconsin"]["max_deaths"] == 4


def test_same_death_county_and_state_and_us_total_fold_together(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, h: {"title": t, "link": f"https://example.org/{h}", "domain": f"site{h}.com", "outlet": "x",
                       "published": dt.datetime(2026, 11, 30, h, tzinfo=U), "text": "", "feed": "t2_0_0", "tier_hint": 2}
    st = news.load_state(tmp_path / "s.json")
    cfg = load_json(CONFIG / "news.json")
    out = news.process([mk("Grant Co. infant becomes Wisconsin's 4th measles death", 1),
                  mk("Infant dies from measles in Grant County, marking state's fourth death", 2),
                  mk("Wisconsin baby dies from congenital measles as CDC now tallies 12 US deaths", 3)], cfg, st, NOW)
    assert len(out) == 1
    assert st["pairs"]["Measles|Wisconsin"]["max_deaths"] == 4
    assert st["pairs"]["Measles|United States"]["max_deaths"] == 12


def test_county_then_state_same_death_is_one_news_item(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, h, d: {"title": t, "link": f"https://www.{d}/{h}", "domain": d, "outlet": d,
                          "published": dt.datetime(2026, 11, 30, h, tzinfo=U), "text": "", "feed": "t2_0_0", "tier_hint": 2}
    for order in (0, 1):
        raw = [mk("Infant dies from measles in Grant County, marking state's fourth death", 1 + order * 2, "fox47.com"),
               mk("Wisconsin confirms fourth measles death", 2, "nbcnews.com")]   # order 1: state reports first
        out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / f"s{order}.json"), NOW)
        assert len(out) == 1, order


def test_clickbait_headline_scores_low():
    cfg = load_json(CONFIG / "news.json")
    compiled = {k: [{**s, "rx": re.compile(s["pattern"], re.I)} for s in cfg[k]] for k in ("boosts", "penalties")}
    item = {"title": "Were you in these six places? Maryland health officials worry about measles spread",
            "tier": "national", "domain": "washingtonpost.com"}
    score, hits = news.score_item(item, cfg, compiled)
    assert "clickbait" in hits and score < cfg["min_score"] + 2


def test_news_drops_journal_articles(tmp_path):
    U = dt.timezone.utc
    raw = [{"title": "Measles outbreak seroprevalence study", "link": "https://www.medrxiv.org/content/10.1101/x",
            "domain": "medrxiv.org", "outlet": "medRxiv", "published": dt.datetime(2026, 11, 28, tzinfo=U),
            "text": "", "feed": "t1_sites_0", "tier_hint": 1}]
    assert news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW) == []


def test_sample_site_build_is_locked_down(tmp_path, monkeypatch):
    monkeypatch.setattr(sample, "SAMPLE", tmp_path / "sample")
    sample.run()
    out = build_site.build(tmp_path / "sample" / "processed", out=tmp_path / "site")
    index = (out / "index.html").read_text()
    assert "{{" not in index
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', index).group(1)
    assert "default-src &#x27;none&#x27;" in csp and "unsafe-inline" not in csp
    # no inline scripts or inline styles anywhere in the templates
    for page in ("index.html", "advanced.html", "methods.html", "404.html"):
        html = (out / page).read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), page
        assert "style=" not in html, page
    assert json.loads((out / "data" / "baseline.json").read_text())["sample"] is True
    assert isinstance(json.loads((out / "data" / "news.json").read_text()), list)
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
    assert resp.quantile_rows(rows, "t", "01") == {"2026-11-28": {"0.5": 99.0}}
    assert resp.fan_of(resp.quantile_rows(rows, "t", "01")) == [{"date": "2026-11-28", "q50": 99.0}]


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


def test_flu_trend_labels():
    from pipeline import flu
    assert [flu.trend(p) for p in (0.95, 0.8, 0.5, 0.2, 0.05)] == \
        ["Growing", "Likely growing", "Not changing", "Likely declining", "Declining"]


def test_policy_stories_get_their_own_topic(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, h: {"title": t, "link": f"https://www.{d}/{h}", "domain": d, "outlet": d, "text": "",
                          "published": dt.datetime(2026, 11, 28, h, tzinfo=U), "feed": "t3_policy_0", "tier_hint": 3}
    raw = [mk("UT Launches New Flu Forecasting Center With Support From CDC", "cns.utexas.edu", 1),
           mk("Nonmedical measles vaccine exemptions for kindergarteners tied to 16% higher risk of outbreaks", "cidrap.umn.edu", 2),
           mk("Gavi set to restore malaria vaccine funding for countries", "reuters.com", 3),
           mk("South Carolina senator proposes mandatory measles vaccines for students", "live5news.com", 4),
           mk("Measles encephalitis case in South Carolina as anti-vaccine sentiment grows", "the-independent.com", 5),
           mk("Elon Musk, State Department workers to be deposed over DOGE dismantling USAID", "axios.com", 6),
           mk("South Carolina measles outbreak grows to 950 cases", "wyff4.com", 7),          # outbreak news, not policy
           mk("Measles outbreak spreads among unvaccinated children in Utah", "ksl.com", 8),  # 'unvaccinated' isn't policy
           mk("Senate passes farm bill after long debate", "nbcnews.com", 9)]               # policy word, no ID anchor
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    topic = {i["title"]: i["topic"] for i in out}
    assert sum(1 for v in topic.values() if v == "policy") == 6
    assert topic["South Carolina measles outbreak grows to 950 cases"] == ""
    assert topic["Measles outbreak spreads among unvaccinated children in Utah"] == ""
    assert "Senate passes farm bill after long debate" not in topic
    ex = next(i for i in out if i["domain"] == "cidrap.umn.edu")
    assert "research_coverage" not in ex["score_reasons"]


def test_reserve_keeps_policy_slots():
    items = [{"id": str(k), "topic": "policy" if k >= 8 else ""} for k in range(12)]
    top = news.reserve(items, 6, 3)
    assert len(top) == 6 and [i["id"] for i in top if i["topic"] == "policy"] == ["8", "9", "10"]


def test_same_policy_story_from_two_outlets_kept_once(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, h: {"title": t, "link": f"https://www.{d}/{h}", "domain": d, "outlet": d, "text": "",
                          "published": dt.datetime(2026, 11, 28, h, tzinfo=U), "feed": "t3_policy_0", "tier_hint": 3}
    raw = [mk("Gavi set to restore malaria vaccine funding for countries", "wral.com", 1),
           mk("Gavi to restore malaria vaccine funding for African countries", "reuters.com", 2)]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert [i["domain"] for i in out] == ["reuters.com"] and out[0]["related"] == 1


def test_usaid_politics_needs_an_established_outlet(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, h: {"title": t, "link": f"https://www.{d}/{h}", "domain": d, "outlet": d, "text": "",
                          "published": dt.datetime(2026, 11, 28, h, tzinfo=U), "feed": "t3_policy_2", "tier_hint": 3}
    raw = [mk("New USAID Documents Spark Debate Over U.S. Funding for Hungarian Media", "hungarytoday.hu", 1),
           mk("Elon Musk Accuses USAID of Funding COVID-19 Research In Wuhan", "yahoo.com", 2),
           mk("Elon Musk, State Department workers to be deposed over DOGE dismantling USAID", "axios.com", 3)]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert [i["domain"] for i in out] == ["axios.com"]


@pytest.mark.parametrize("a,b,same", [
    ("Elon Musk Accuses USAID of Funding COVID-19 Research In Wuhan, Says It 'Killed Millions of People' and Shut Down the World",
     "Musk Accuses USAID of Funding COVID-19 Research Linked to Millions of Deaths", True),
    ("Mpox cases double in San Diego County, officials urge two-dose vaccine",
     "County Urges Two-Dose Vaccination After Spike in Mpox Cases", True),
    ("RFK Jr. says NIH cuts are 'painful,' won't commit to backing CDC director's vaccine guidance",
     "NIH cuts hit vaccine research labs across the country", False),
    ("Gavi set to restore malaria vaccine funding for countries", "Uganda launches trial of mRNA Ebola vaccine", False),
])
def test_same_story(a, b, same):
    assert news.same_story(a, b) is same


def test_county_from_foreign_outlet_dropped(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, o, h: {"title": t, "link": f"https://www.{d}/{h}", "domain": d, "outlet": o, "text": "",
                             "published": dt.datetime(2026, 11, 28, h, tzinfo=U), "feed": "t3_policy_0", "tier_hint": 3}
    raw = [mk('Jindo County Shingles Vaccinations Suspended... "Health Funding Must Not Be Cut"', "asiae.co.kr", "아시아경제", 1),
           mk("First measles case confirmed in Langlade County", "wsaw.com", "WSAW", 2)]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert [i["domain"] for i in out] == ["wsaw.com"]


def test_fresh_story_outranks_old_bigger_one():
    U = dt.timezone.utc
    now = dt.datetime(2026, 12, 3, 12, tzinfo=U)
    old = {"id": "a", "score": 9.5, "domain": "a.com", "published_at": (now - dt.timedelta(hours=170)).isoformat()}
    big = {"id": "b", "score": 12.0, "domain": "b.com", "published_at": (now - dt.timedelta(hours=12)).isoformat()}
    new = {"id": "c", "score": 7.0, "domain": "c.com", "published_at": (now - dt.timedelta(hours=2)).isoformat()}
    assert [i["id"] for i in news.rank([old, big, new], 0.75, now, 36)] == ["b", "c", "a"]
    assert [i["id"] for i in news.rank([old, big, new], 0.75, now, 0)] == ["b", "a", "c"]   # no decay: old order


def test_new_covid_variant_story_kept_and_boosted(tmp_path):
    U = dt.timezone.utc
    raw = [{"title": "New COVID variant spreading fast in the US, CDC says", "link": "https://www.statnews.com/x",
            "domain": "statnews.com", "outlet": "STAT", "text": "", "published": dt.datetime(2026, 11, 30, 9, tzinfo=U),
            "feed": "t1_sites_0", "tier_hint": 1}]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert out and "new_variant" in out[0]["score_reasons"]


@pytest.mark.parametrize("title,domain,kept", [
    ("A new COVID-19 variant is driving up cases in the US. Here's what to know", "wral.com", True),
    ("What to know about the new 'Perijove' Covid variant", "boston25news.com", True),
    ("5 signs of meningitis you can mistake for a cold", "dailymail.co.uk", False),
])
def test_explainers_of_real_news_survive_listicles_dont(tmp_path, title, domain, kept):
    U = dt.timezone.utc
    raw = [{"title": title, "link": f"https://www.{domain}/x", "domain": domain, "outlet": domain, "text": "",
            "published": dt.datetime(2026, 11, 30, 9, tzinfo=U), "feed": "t3_gnews_0", "tier_hint": 3}]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert bool(out) is kept
    if kept and "variant" in title.lower() and "new" in title.lower():
        assert "new_variant" in out[0]["score_reasons"]


def test_filtered_story_is_reconsidered_next_run(tmp_path):
    U = dt.timezone.utc
    raw = [{"title": "Stock market rallies on jobs data", "link": "https://www.apnews.com/x", "domain": "apnews.com",
            "outlet": "AP", "text": "", "published": dt.datetime(2026, 11, 30, 9, tzinfo=U), "feed": "t3_gnews_0", "tier_hint": 3}]
    st = news.load_state(tmp_path / "s.json")
    assert news.process(raw, load_json(CONFIG / "news.json"), st, NOW) == []
    assert "https://www.apnews.com/x" not in st["urls"] and not any("apnews.com/x" in u for u in st["urls"])


def test_county_only_headlines_need_a_real_us_county():
    assert news.unplaceable_county("Mayom County", "sudanspost.com", "Sudans Post")      # South Sudan, .com outlet
    assert not news.unplaceable_county("Grant County", "wkow.com", "WKOW")
    assert news.unplaceable_county("Grant County", "asiae.co.kr", "Asia Economy")        # foreign outlet
    assert not news.unplaceable_county("Ohio", "sudanspost.com", "Sudans Post")          # not a county headline


def test_place_in_a_pathogen_name_is_not_the_story_location():
    countries = news.compile_terms(load_json(CONFIG / "news.json")["locations"])
    t = ("Genomic Landscape of Antimicrobial Resistance in Salmonella Kentucky and High-Resolution Delineation "
         "of a Corresponding Outbreak — Suzhou City, Jiangsu Province, China, 2023–2026")
    assert news.find_location(t, countries) == "China"
    assert news.find_location("Salmonella outbreak in Ohio linked to cucumbers", countries) == "Ohio"
    assert news.find_location("Colorado tick fever case reported in Montana", countries) == "Montana"
    assert news.is_us("", "U.S. measles cases top 6,000")


def test_http_get_retries_a_dropped_body(monkeypatch):
    import http.client
    import urllib.request
    from pipeline import common
    calls = {"n": 0}

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n):
            calls["n"] += 1
            if calls["n"] == 1:
                raise http.client.IncompleteRead(b"partial")
            return b"{}"

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: Resp())
    monkeypatch.setattr(common.time, "sleep", lambda s: None)
    assert common.http_get("https://example.org/x") == b"{}"
    assert calls["n"] == 2


def test_nndss_pull_skipped_only_when_data_and_inputs_unchanged(tmp_path):
    stamp = tmp_path / "last_pull.json"
    assert not nndss.up_to_date(1764800000, stamp)                    # never pulled
    stamp.write_text(json.dumps({"rows_updated_at": 1764800000, "inputs": nndss.inputs_hash()}))
    assert nndss.up_to_date(1764800000, stamp)                        # same release, same config and code
    assert not nndss.up_to_date(1764900000, stamp)                    # CDC published
    assert not nndss.up_to_date(None, stamp)                          # metadata unavailable: pull
    stamp.write_text(json.dumps({"rows_updated_at": 1764800000, "inputs": "something-else"}))
    assert not nndss.up_to_date(1764800000, stamp)                    # config or code changed


def test_map_source_links_escape_text():
    from pipeline import disease_pages
    out = disease_pages.links('US from [JHU](https://github.com/x/y) & <b>')
    assert out == 'US from <a href="https://github.com/x/y" rel="noopener noreferrer" target="_blank">JHU</a> &amp; &lt;b&gt;'


def test_h5_counts_sites_by_week_and_state():
    weeks = ["2026-11-21", "2026-11-28"]
    rows = [
        {"site": "a", "state_territory": "CA", "sample_collect_date": "2026-11-24T00:00:00.000", "pcr_target_detect": "yes"},
        {"site": "a", "state_territory": "CA", "sample_collect_date": "2026-11-26T00:00:00.000", "pcr_target_detect": "no"},
        {"site": "b", "state_territory": "CA", "sample_collect_date": "2026-11-20T00:00:00.000", "pcr_target_detect": "no"},
        {"site": "c", "state_territory": "TX", "sample_collect_date": "2026-11-28T00:00:00.000", "pcr_target_detect": "no"},
        {"site": "d", "state_territory": "TX", "sample_collect_date": "2026-10-01T00:00:00.000", "pcr_target_detect": "yes"},
    ]
    out = resp.summarize_h5(rows, weeks)
    assert out["national"]["tested"] == [1, 2] and out["national"]["detected"] == [0, 1]
    ca = next(s for s in out["states"] if s["area"] == "CA")
    assert ca["sites_recent"] == 2 and ca["detected_recent"] == 1 and ca["last_detection"] == "2026-11-24"
    tx = next(s for s in out["states"] if s["area"] == "TX")
    assert tx["detected_recent"] == 0 and tx["last_detection"] is None   # the October detection is outside the window


def test_vaccine_survey_keeps_latest_week_against_last_season():
    f = resp.VAX_SURVEYS["flu"]
    row = lambda geo, level, week, past, est, pest: {"geography_name": geo, "geographic_level": level, "curr_season": "2026-2027",
        "past_season": past, "current_season_week_ending": week + "T00:00:00.000", "curr_estimate": est, "past_estimate": pest,
        "curr_ci_halfwidth": "3.1"}
    rows = [row("Texas", "State", "2026-10-31", "2025-2026", "33.0", "28.8"),
            row("Texas", "State", "2026-10-31", "2024-2025", "33.0", "27.6"),   # an older comparison: ignored
            row("Texas", "State", "2026-10-24", "2025-2026", "31.1", "26.1"),
            row("National", "National", "2026-10-24", "2025-2026", "29.0", "27.0"),
            row("National", "National", "2026-10-31", "2025-2026", "31.0", "28.0")]
    out = resp.survey_coverage(rows, f)
    assert out["week"] == "2026-10-31" and out["national"] == {"est": 31.0, "ci": 3.1, "past": 28.0}
    assert out["states"] == [{"area": "TX", "name": "Texas", "est": 33.0, "ci": 3.1, "past": 28.8}]
    assert out["series"] == [["2026-10-24", 29.0, 27.0], ["2026-10-31", 31.0, 28.0]]


def test_kindergarten_mmr_and_exemptions():
    row = lambda geo, gt, y, vac, dose, v: {"geography": geo, "geography_type": gt, "year_season": y, "vaccine": vac,
                                            "dose": dose, "coverage_estimate": v}
    rows = [row("Idaho", "States", "2025-26", "MMR", None, "78.5"), row("Idaho", "States", "2024-25", "MMR", None, "79.9"),
            row("Idaho", "States", "2025-26", "Exemption", "Any Exemption", "15.2"),
            row("Idaho", "States", "2025-26", "Exemption", "Medical Exemption", "0.3"),
            row("United States", "National", "2025-26", "MMR", None, "92.5"),
            row("U.S. Median", "National", "2025-26", "MMR", None, "93.0")]
    out = resp.kindergarten_coverage(rows)
    assert out["year"] == "2025-26" and out["prev_year"] == "2024-25"
    assert out["national"]["mmr"] == 92.5
    assert out["states"] == [{"area": "ID", "name": "Idaho", "mmr": 78.5, "exempt": 15.2, "mmr_prev": 79.9, "exempt_prev": None}]


def test_links_stripped_from_titles_and_social_media_dropped(tmp_path):
    t = ("Raccoon tests positive for rabies in Henrico County. It's the 12th case of 2026. "
         "Full story: https://www.henricocitizen.com/raccoon-tests-positive")
    assert news.clean_title(t) == "Raccoon tests positive for rabies in Henrico County. It's the 12th case of 2026."
    U = dt.timezone.utc
    mk = lambda d, o, n: {"title": "Wisconsin reports 3rd measles death", "link": f"https://news.example/{n}",
                          "domain": d, "outlet": o, "published": dt.datetime(2026, 11, 24, n, tzinfo=U),
                          "text": "", "feed": "t2_0_0", "tier_hint": 2}
    cfg = load_json(CONFIG / "news.json")
    assert len(news.process([mk("nbcnews.com", "NBC News", 1)], cfg, news.load_state(tmp_path / "a.json"), NOW)) == 1
    raw = [mk("instagram.com", "Instagram", 1), mk("", "Instagram", 2)]
    assert news.process(raw, cfg, news.load_state(tmp_path / "b.json"), NOW) == []


def test_same_event_under_different_headlines_kept_once(tmp_path):
    U = dt.timezone.utc
    heads = [("CDC updates measles death count to 17 to match state reports", "reuters.com"),
             ("CDC raises measles death toll to 17, resolving contentious debate over data", "washingtonpost.com"),
             ("CDC measles death tally now matches what's been reported by states", "apnews.com"),
             ("C.D.C. Updates Measles Death Tally to 17, Ending Feud With States", "nytimes.com"),
             ("CDC Recognizes All 17 Measles Deaths Reported by States", "cwibc.co.id"),
             ("South Carolina senator proposes mandatory measles vaccines for students", "live5news.com"),
             ("Measles encephalitis case in South Carolina as anti-vaccine sentiment grows", "the-independent.com")]
    raw = [{"title": t, "link": f"https://www.{d}/{n}", "domain": d, "outlet": d, "text": "", "feed": "t2_0_0",
            "tier_hint": 2, "published": dt.datetime(2026, 11, 28, n, tzinfo=U)} for n, (t, d) in enumerate(heads)]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    cdc = [i for i in out if "17" in i["title"] or "tally" in i["title"].lower()]
    assert len(cdc) == 1 and cdc[0]["related"] >= 3
    assert sum("South Carolina" in i["title"] for i in out) == 2   # same place and disease, different stories


def test_outbreak_linked_to_a_source_is_not_research_and_dropped_stories_keep_novelty(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, h: {"title": t, "link": f"https://www.{d}/{h}", "domain": d, "outlet": d, "text": "",
                          "feed": "t2_0_0", "tier_hint": 2, "published": dt.datetime(2026, 12, 12, h, tzinfo=U)}
    raw = [mk("Researchers study cyclospora in imported herbs", "example-local.com", 7),   # low score: dropped
           mk("Health officials found 'major' irregularities at plant linked to cyclospora outbreak",
              "washingtonpost.com", 10)]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"),
                       dt.datetime(2026, 12, 12, 12, tzinfo=U))
    wapo = next(i for i in out if i["domain"] == "washingtonpost.com")
    assert "research_coverage" not in wapo["score_reasons"] and "novel" in wapo["score_reasons"]
    rx = next(p["pattern"] for p in load_json(CONFIG / "news.json")["penalties"] if p["name"] == "research_coverage")
    assert re.search(rx, "Vaccine exemptions tied to 16% higher risk of outbreaks")


def test_typhus_tracked_and_rule_change_rescores_dropped_stories(tmp_path):
    U = dt.timezone.utc
    now = dt.datetime(2026, 12, 13, 12, tzinfo=U)
    raw = [{"title": "Los Angeles County reports rise in flea-borne typhus cases", "link": "https://www.latimes.com/t",
            "domain": "latimes.com", "outlet": "Los Angeles Times", "text": "", "feed": "t2_0_0", "tier_hint": 2,
            "published": dt.datetime(2026, 12, 12, 9, tzinfo=U)}]
    cfg = load_json(CONFIG / "news.json")
    st = news.load_state(tmp_path / "s.json")
    st["urls"][news.canonical_url(raw[0]["link"])] = "2026-12-12T10:00:00+00:00"   # dropped under old rules
    st["rules"] = "old"
    out = news.process(raw, cfg, st, now)
    assert [i["pathogens"] for i in out] == [["Typhus"]]
    assert st["rules"] == news.rules_version(cfg)
    st["items"] = []
    assert news.process(raw, cfg, st, now) == []   # same rules: a seen URL is not scored again


def test_more_diseases_and_mystery_illness_recognized():
    pats = news.compile_terms(load_json(CONFIG / "news.json")["pathogens"])
    cases = {"Salmonellosis cases rise in Arizona": ["Salmonella"],
             "Mystery illness sickens dozens in Congo village": ["Unknown illness"],
             "Brain-eating amoeba kills child in Texas": ["Naegleria"],
             "Chickenpox outbreak at Ohio school": ["Varicella"],
             "Strep A deaths rise among children": ["Group A strep"],
             "H5N5 bird flu death in Washington": ["H5N5"],
             "Bird flu found in dairy herd": ["H5N1"],
             "Rift Valley fever outbreak in Senegal": ["Rift Valley fever"]}
    for title, want in cases.items():
        assert news.find_pathogens(title, pats) == want, title


def test_week_news_keeps_a_storys_best_score(tmp_path):
    item = lambda i, t, p, loc, score, dom="nbcnews.com": {
        "id": i, "title": t, "url": f"https://{dom}/{i}", "domain": dom, "outlet": dom, "tier": "national",
        "published_at": "2026-12-01T10:00:00+00:00", "pathogens": [p], "location": loc, "score": score,
        "related": 0, "topic": ""}
    news.archive_week_news([item("a", "Wisconsin baby dies of congenital measles", "Measles", "Wisconsin", 9)], tmp_path)
    news.archive_week_news([item("a", "Wisconsin baby dies of congenital measles", "Measles", "Wisconsin", 7)], tmp_path)
    week = load_json(tmp_path / "2026-W48.json")
    assert next(i for i in week if i["id"] == "a")["score"] == 9          # a story keeps its best score


def test_one_busy_outbreak_does_not_fill_the_ranking():
    now = dt.datetime(2026, 12, 13, 12, tzinfo=dt.timezone.utc)
    mk = lambda i, p, score: {"id": i, "domain": f"d{i}.com", "pathogens": [p], "score": score,
                              "published_at": "2026-12-13T10:00:00+00:00"}
    items = [mk(f"m{k}", "Measles", 8 - 0.1 * k) for k in range(6)] + [mk("t", "Typhus", 5.0)]
    assert [i["id"] for i in news.rank(items, 0.0, now)].index("t") == 6
    assert [i["id"] for i in news.rank(items, 0.0, now, disease_penalty=0.75)].index("t") <= 4


def test_political_stories_are_policy_and_exposure_alerts_dropped(tmp_path):
    U = dt.timezone.utc
    now = dt.datetime(2026, 12, 13, 12, tzinfo=U)
    mk = lambda t, d, n: {"title": t, "link": f"https://www.{d}/{n}", "domain": d, "outlet": d, "text": "",
                          "feed": "t2_0_0", "tier_hint": 2, "published": dt.datetime(2026, 12, 13, 9, n, tzinfo=U)}
    cfg = load_json(CONFIG / "news.json")
    st = news.load_state(tmp_path / "s.json")
    raw = [mk("Shapiro jabs at CDC, Kennedy on acknowledgement of measles deaths", "inquirer.com", 1),
           mk("As measles cases tick up, state officials warn of exposure in Montgomery County", "pennlive.com", 2),
           mk("Maryland Department of Health reports possible measles exposure in Bethesda", "cbsnews.com", 3)]
    out = news.process(raw, cfg, st, now)
    assert [(i["domain"], i["topic"]) for i in out] == [("inquirer.com", "policy")]
    st["items"][0]["topic"] = "policy"
    out = news.process([], cfg, st, now)   # re-checked from the headline alone: keeps its policy tag
    assert out[0]["topic"] == "policy"


def test_rescored_story_is_not_judged_against_itself_and_noise_is_dropped(tmp_path):
    U = dt.timezone.utc
    now = dt.datetime(2026, 12, 13, 20, tzinfo=U)
    cfg = load_json(CONFIG / "news.json")
    mk = lambda t, d, h, n: {"title": t, "link": f"https://www.{d}/{n}", "domain": d, "outlet": d, "text": "",
                             "feed": "t2_0_0", "tier_hint": 2, "published": dt.datetime(2026, 12, 12, h, tzinfo=U)}
    wapo = mk("Health officials found 'major' irregularities at plant linked to cyclospora outbreak", "washingtonpost.com", 18, 1)
    st = news.load_state(tmp_path / "s.json")
    st["pathogens"]["Cyclospora"] = "2026-12-12T18:00:00+00:00"   # its own sighting, old string format
    out = news.process([wapo], cfg, st, now)
    assert "novel" in out[0]["score_reasons"]
    raw = [mk("Catching the Black Death: 'I survived the bubonic plague'", "nowtolove.co.nz", 10, 2),
           mk("Death rate from malaria, 2024", "ourworldindata.org", 11, 3),
           mk("GOP divisions plague the 119th Congress right to the very end", "usatoday.com", 12, 4)]
    out = news.process(raw, cfg, news.load_state(tmp_path / "t.json"), now)
    assert all("Plague" not in i["pathogens"] for i in out)
    assert not any(i["domain"] in ("nowtolove.co.nz", "ourworldindata.org") for i in out)


def test_stored_stories_get_new_penalties_and_hide_overrides(tmp_path):
    U = dt.timezone.utc
    now = dt.datetime(2026, 12, 13, 20, tzinfo=U)
    cfg = load_json(CONFIG / "news.json")
    st = news.load_state(tmp_path / "s.json")
    base = {"domain": "example.com", "outlet": "Example", "tier": "national", "location": "", "topic": "",
            "related": 0, "is_novel": False, "published_at": "2026-12-13T10:00:00+00:00"}
    st["items"] = [{**base, "id": "a", "url": "https://example.com/a", "pathogens": ["Measles"], "score": 4.0,
                    "base_score": 4.0, "score_reasons": [],
                    "title": "Maryland reports possible measles exposure in Bethesda"},
                   {**base, "id": "b", "url": "https://example.com/b", "pathogens": ["Measles"], "score": 9.0,
                    "base_score": 9.0, "score_reasons": [], "title": "Measles outbreak grows to 40 cases",
                    "published_at": "2026-12-13T08:00:00+00:00"}]
    out = news.process([], cfg, st, now, {"https://example.com/b": {"hide": True}})
    assert out == []   # a: exposure alert penalty applied to the stored headline; b: hidden by override


def test_outlet_country_places_unplaced_foreign_headlines():
    cfg = load_json(CONFIG / "news.json")
    countries = news.compile_terms(news.location_terms(cfg))
    place = lambda t, d, o, tier="local": news.place(t, d, o, tier, cfg, countries)
    assert place("Dengue cases surge 80% to 92,562, deaths rise to 84", "themalaysianreserve.com", "The Malaysian Reserve") == "Malaysia"
    assert place("Rubella outbreak at a school", "thestar.com.my", "The Star") == "Malaysia"
    assert place("Mum's MenB vaccine plea", "bbc.com", "BBC", "national") == "United Kingdom"
    assert place("Taliban ban on Afghan women polio workers", "france24.com", "France 24") == ""
    assert place("Measles cases climb", "cbsnews.com", "CBS News", "national") == ""
    assert place("Yellow fever spreads", "paho.org", "PAHO", "agency") == ""
    assert place("Measles in Ohio", "thestar.com.my", "The Star") == "Ohio"   # the headline's place wins


def test_us_city_headline_from_foreign_outlet_is_us():
    cfg = load_json(CONFIG / "news.json")
    countries = news.compile_terms(news.location_terms(cfg))
    place = lambda t, d, o, tier="local": news.place(t, d, o, tier, cfg, countries)
    assert place("Typhus outbreaks in Los Angeles send 10 people to the hospital", "independent.co.uk", "The Independent", "national") == "California"
    assert place("Flu sends hundreds to hospital", "independent.co.uk", "The Independent", "national") == ""
    assert place("US bird flu vaccine to be trialled in SA sea lions", "abc.net.au", "ABC News") == ""
    assert news.find_location("St. Louis encephalitis found in mosquitoes", countries) == ""
    assert place("Startup raises US$3.7m for long COVID", "htworld.co.uk", "Health Tech World") == "United Kingdom"


def test_lead_pathogen_is_the_first_named():
    pats = news.compile_terms(load_json(CONFIG / "news.json")["pathogens"])
    assert news.find_pathogens("Dengue and chikungunya cases rise in Brazil", pats)[:2] == ["Dengue", "Chikungunya"]


def test_death_increments_and_nearby_us():
    assert news.death_count("Ohio reports 2 new measles deaths") == (0, False)
    assert news.death_count("3 additional flu deaths in Iowa") == (0, False)
    assert news.death_count("Texas: CDC says US measles deaths reach 3") == (3, True)
    assert news.death_count("Texas measles deaths reach 3") == (3, False)


def test_registered_domain_second_levels():
    assert news.registered_domain("abc.net.au") == "abc.net.au"
    assert news.registered_domain("www.mhlw.go.jp") == "mhlw.go.jp"
    assert news.registered_domain("thestar.com.my") == "thestar.com.my"


def test_better_source_replaces_earlier_syndicated_copy(tmp_path):
    U = dt.timezone.utc
    mk = lambda d, o, m, feed, hint: {"title": "Measles cases top 900 in Wisconsin outbreak", "link": f"https://www.{d}/x",
                                      "domain": d, "outlet": o, "published": dt.datetime(2026, 11, 29, 12, m, tzinfo=U),
                                      "text": "", "feed": feed, "tier_hint": hint}
    raw = [mk("wkow.com", "WKOW", 0, "t3_gnews_0", 3), mk("apnews.com", "AP News", 30, "t2_0_0", 2)]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert [(i["domain"], i["related"]) for i in out] == [("apnews.com", 1)]


def test_weak_story_never_replaces_a_listed_one(tmp_path):
    U = dt.timezone.utc
    cfg = load_json(CONFIG / "news.json")
    raw = [{"title": "Wisconsin measles cases climb to 120", "link": "https://www.wkow.com/a", "domain": "wkow.com",
            "outlet": "WKOW", "published": dt.datetime(2026, 11, 29, 12, tzinfo=U), "text": "", "feed": "t3_gnews_0", "tier_hint": 3},
           {"title": "Wisconsin measles cases climb to 140", "link": "https://www.apnews.com/b", "domain": "apnews.com",
            "outlet": "AP News", "published": dt.datetime(2026, 11, 29, 14, tzinfo=U), "text": "", "feed": "t2_0_0", "tier_hint": 2}]
    st = news.load_state(tmp_path / "s.json")
    first = news.process(raw[:1], cfg, st, NOW)
    cfg["tier_weights"]["wire"] = -50    # the AP story now scores under min_score
    out = news.process(raw[1:], cfg, st, NOW)
    assert [i["domain"] for i in out] == ["wkow.com"] and out[0]["related"] == 1 and first


# --- bluesky ----------------------------------------------------------------------

from pipeline import bluesky   # noqa: E402
from pipeline.common import write_json   # noqa: E402


class FakeBsky:
    def __init__(self):
        self.posts, self.did = [], "did:plc:x"

    def upload(self, data, mime):
        return {"$type": "blob", "mimeType": mime, "size": len(data)}

    def post(self, record):
        self.posts.append(record)
        return {}


def test_bluesky_posts_the_next_two_unposted(tmp_path):
    words = ["Measles in Ohio", "Cholera in Zambia", "Dengue in Peru", "Plague in Madagascar", "Mumps in Iowa"]
    items = [{"id": str(n), "title": words[n], "outlet": f"Outlet {n}", "domain": f"o{n}.com"}
             for n in range(5)]
    write_json(tmp_path / "news.json", items)
    fake = FakeBsky()
    run = lambda: bluesky.run(tmp_path / "news.json", tmp_path / "posted.json", client=fake, env={})
    rec = run()
    assert rec["text"] == "Measles in Ohio\n\nCholera in Zambia" and "Outlet" not in rec["text"]
    assert rec["embed"]["external"]["uri"].endswith("/news/") and rec["embed"]["external"]["thumb"]
    assert run()["text"] == "Dengue in Peru\n\nPlague in Madagascar"   # same list, next two
    assert run()["text"] == "Mumps in Iowa"
    assert run() is None and len(fake.posts) == 3   # nothing left


def test_bluesky_text_fits_and_skips_without_secrets(tmp_path):
    long = [{"id": str(n), "title": "Very long headline about an outbreak " * 4, "outlet": "Outlet"} for n in range(3)]
    text = bluesky.post_text(long)
    assert len(text) <= 300 and text.count("\n\n") == 2
    assert bluesky.run(tmp_path / "n.json", tmp_path / "p.json", env={}) is None


def test_direct_feeds_carry_outlet_names():
    reqs = {r["domain"]: r["outlet"] for r in news.build_requests(load_json(CONFIG / "news.json")) if r.get("domain")}
    assert reqs["cidrap.umn.edu"] == "CIDRAP" and reqs["cdc.gov"] == "CDC"


def test_non_infectious_vaccine_trials_left_out(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, n: {"title": t, "link": f"https://www.biospace.com/{n}", "domain": "biospace.com", "outlet": "BioSpace",
                       "published": dt.datetime(2026, 11, 29, 12, n, tzinfo=U), "text": "", "feed": "t3_policy_4", "tier_hint": 3}
    raw = [mk("Scancell Announces First Patient Dosed for Global Phase 3 Trial of Lead Cancer Vaccine in Advanced Melanoma", 1),
           mk("Nuravax Announces Phase 1 Study of Dual Vaccine Targeting Two Hallmarks of Alzheimer's Pathology", 2),
           mk("HPV vaccine cuts cervical cancer rates in phase 3 follow-up", 3),
           mk("Apollo Announces Phase 1 Data for the First Pan-Rhinovirus Vaccine", 4)]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    titles = " | ".join(i["title"] for i in out)
    assert "Scancell" not in titles and "Nuravax" not in titles
    assert "HPV" in titles and "Rhinovirus" in titles


def test_bluesky_top_three_come_from_three_sources():
    mk = lambda n, d: {"id": str(n), "title": f"Story {n}", "domain": d}
    items = [mk(0, "cidrap.umn.edu"), mk(1, "cidrap.umn.edu"), mk(2, "apnews.com"), mk(3, "apnews.com"), mk(4, "wkow.com")]
    assert [i["id"] for i in bluesky.new_top(items, {}, 3)] == ["0", "2", "4"]
    assert [i["id"] for i in bluesky.new_top(items, {"0": "x"})] == ["1", "2"]   # posted ones skipped, then sources


def test_how_to_service_pieces_are_penalized():
    cfg = load_json(CONFIG / "news.json")
    compiled = {k: [{**s, "rx": re.compile(s["pattern"], re.I)} for s in cfg[k]] for k in ("boosts", "penalties")}
    hit = lambda t: "how_to" in news.score_item({"title": t, "tier": "local", "domain": "wgrz.com"}, cfg, compiled)[1]
    assert hit("How to protect yourself after Erie County reports 2 new measles cases over the weekend")
    assert hit("Flea-borne typhus is spreading in L.A. Symptoms and how to stay safe")
    assert not hit("Doctors learn how to treat Nipah") and not hit("CDC changes how to count measles cases")


def test_history_level_and_track():
    keys, pos = bs.week_index(2023, (2026, 10))
    rare = {k: (1 if k[1] % 4 == 0 else 0) for k in keys}          # about one case every 4 weeks
    common = {k: 3 for k in keys}                                   # 12 per 4 weeks
    assert bs.history_level(rare, keys, pos, [2023, 2024, 2025]) < 5
    assert bs.history_level(common, keys, pos, [2023, 2024, 2025]) == 12
    assert bs.track({"status": "above"}, False)["status"] == "untracked"
    quiet = bs.track({"status": "sparse"}, True)
    assert quiet["status"] == "normal" and quiet["few"]
    assert bs.track({"status": "incomplete"}, True)["status"] == "incomplete"


def test_policy_head_and_aggregators():
    from pipeline import news
    assert news.policy_head("Florida Leprosy Cases Surge: Brevard County Leads Amid Declining Vaccination Rates") == \
        "Florida Leprosy Cases Surge: Brevard County Leads"
    assert news.policy_head("RFK Jr. cuts vaccine funding amid measles outbreak") == "RFK Jr. cuts vaccine funding"
    cfg = {"aggregator_domains": ["newsbreak.com"]}
    assert news.is_aggregator("www.newsbreak.com", cfg) and not news.is_aggregator("apnews.com", cfg)


def test_every_recognized_disease_is_searched_for():
    """A disease the pipeline recognizes but never searches for only shows up when a big outlet covers it:
    the McGary Middle School TB case from WFIE and WEHT was never fetched."""
    cfg = load_json(CONFIG / "news.json")
    queries = [t.strip('"').lower() for chunk in cfg["tier3_pathogen_chunks"] for t in chunk]
    searched = " ".join(queries)
    by_name = {}
    for term, name in cfg["pathogens"].items():
        by_name.setdefault(name, []).append(term.lower())
    # "bubonic plague" is found by the plain "plague" search
    missing = [n for n, terms in by_name.items()
               if not any(t in searched or any(q in t.split() for q in queries) for t in terms)]
    assert missing == [], f"recognized but never searched for: {missing}"


def test_single_case_local_story_is_kept(tmp_path):
    """A local station's single-case report (TB at McGary Middle School) was dropped: "cases" counted, "case" didn't."""
    U = dt.timezone.utc
    raw = [{"title": "Vanderburgh County Health Dept. reports case of tuberculosis at McGary Middle School",
            "link": "https://www.14news.com/tb", "domain": "14news.com", "outlet": "14 News",
            "published": dt.datetime(2026, 11, 29, 12, tzinfo=U), "text": "", "feed": "t3_gnews_11", "tier_hint": 3}]
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW)
    assert [(i["pathogens"][0], i["location"]) for i in out] == [("Tuberculosis", "Vanderburgh County")]


def test_dropped_stories_are_logged_with_their_reason(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, n: {"title": t, "link": f"https://www.{d}/{n}", "domain": d, "outlet": d,
                          "published": dt.datetime(2026, 11, 29, 12, n, tzinfo=U), "text": "", "feed": "t3_gnews_11",
                          "tier_hint": 3}
    raw = [mk("Measles cases climb to 140 in Ohio", "wkow.com", 1),                       # listed
           mk("Tuberculosis reported at Evansville school", "wabx.net", 2),             # local, no outbreak word
           mk("Cancer vaccine trial enrolls first patient", "biospace.com", 3),         # non-infectious
           mk("Local bakery wins award", "wkow.com", 4)]                                # noise: counted, not logged
    cfg, drops = load_json(CONFIG / "news.json"), []
    items = news.process(raw, cfg, news.load_state(tmp_path / "s.json"), NOW, drops=drops)
    path = tmp_path / "dropped.json"
    counts = news.update_dropped_log(drops, items, cfg, NOW, path)
    logged = {e["title"]: e["reason"] for e in load_json(path)["stories"]}
    assert logged == {"Tuberculosis reported at Evansville school": "local_no_outbreak_word",
                      "Cancer vaccine trial enrolls first patient": "non_infectious"}
    assert counts["no_pathogen"] == 1 and counts["non_infectious"] == 1 and counts["local_no_outbreak_word"] == 1
    assert news.show_dropped("evansville", path)[0]["outlet"] == "wabx.net"
    # once a story makes the list it leaves the log
    news.update_dropped_log([], [{"url": "https://www.wabx.net/2"}], cfg, NOW, path)
    assert [e["title"] for e in load_json(path)["stories"]] == ["Cancer vaccine trial enrolls first patient"]


def test_news_history_keeps_each_diseases_newest_stories(tmp_path):
    mk = lambda n, p, day: {"id": str(n), "title": f"Story {n}", "url": f"https://x.com/{n}", "domain": "x.com",
                            "outlet": "X", "tier": "local", "published_at": f"2026-12-{day:02d}T12:00:00+00:00",
                            "pathogens": p, "location": "", "score": 5, "related": 0, "topic": ""}
    path = tmp_path / "h.json"
    assert news.update_news_history([mk(1, ["Typhus"], 1), mk(2, ["Chandipura", "Nipah"], 2)], path, keep=2)
    news.update_news_history([mk(3, ["Typhus"], 3), mk(4, ["Typhus"], 4)], path, keep=2)   # story 1 leaves the list
    h = load_json(path)
    assert [i["id"] for i in h["Typhus"]] == ["4", "3"] and h["Chandipura"][0]["id"] == "2" == h["Nipah"][0]["id"]
    assert not news.update_news_history([], path, keep=2)   # nothing new, nothing written


def test_news_only_pages_cover_every_tracked_disease():
    from pipeline import disease_pages
    assert disease_pages.news_only_id("Spotted fever") == "spotted_fever"
    ref = disease_pages.load_reference("typhus")
    body = disease_pages.news_only_body("Typhus", ref, [{"title": "Flea-borne typhus cases rise", "url": "https://x.com/t",
                                                          "pathogens": ["Typhus"], "published_at": "2026-12-12"}])
    assert "Flea-borne typhus cases rise" in body and "Rickettsia typhi" in body
    assert "No stories yet" in disease_pages.news_only_body("Bourbon virus", disease_pages.load_reference("bourbon_virus"), [])
    assert "In the news" in disease_pages.index_body([("Typhus", "typhus", "latest Dec 18", "", "news")])


def test_exposure_penalty_spares_case_reports():
    cfg = load_json(CONFIG / "news.json")
    hits = lambda t: news.score_item({"title": t, "tier": "local", "domain": "kiro7.com"}, cfg, news.compile_scoring(cfg))[1]
    assert "exposure_notice" not in hits("Measles confirmed in King County infant, possible exposure reported at Seattle locations")
    assert "exposure_notice" in hits("Possible measles exposure at Sea-Tac Airport, health officials say")


def test_new_county_in_a_running_outbreak_counts_as_new(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, day: {"title": t, "link": f"https://www.{d}/{day}", "domain": d, "outlet": d,
                            "published": dt.datetime(2026, 11, day, 12, tzinfo=U), "text": "", "feed": "t3_gnews_0",
                            "tier_hint": 3}
    cfg, st = load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json")
    news.process([mk("Spokane County measles cases climb to 5 in Washington", "krem.com", 20)], cfg, st, NOW)
    out = news.process([mk("Measles confirmed in King County infant in Washington", "kiro7.com", 27),
                        mk("Spokane County measles case reported in Washington school", "kxly.com", 27)], cfg, st, NOW)
    novel = {i["title"][:30]: "novel" in i["score_reasons"] for i in out if "Washington" in i["title"]}
    assert novel.get("Measles confirmed in King Coun") is True
    assert novel.get("Spokane County measles case re", False) is False


def test_ranked_out_stories_are_logged(tmp_path):
    U = dt.timezone.utc
    cfg = load_json(CONFIG / "news.json")
    cfg["max_items"] = 1
    raw = [{"title": f"{s} cases climb in {st}", "link": f"https://www.x{n}.com/a", "domain": f"x{n}.com",
            "outlet": f"X{n}", "published": NOW - dt.timedelta(hours=n), "text": "", "feed": "t3_gnews_0", "tier_hint": 3}
           for n, (s, st) in enumerate([("Measles", "Ohio"), ("Mumps", "Iowa"), ("Pertussis", "Utah")])]
    drops = []
    news.process(raw, cfg, news.load_state(tmp_path / "s.json"), NOW, drops=drops)
    assert sum(d["reason"] == "ranked_out" for d in drops) == 1   # 1 listed, 1 in reserve, 1 gone


def test_story_dropped_for_its_score_is_reconsidered(tmp_path):
    """A rule change can list a story an earlier run scored too low (KIRO's King County measles case)."""
    U = dt.timezone.utc
    raw = [{"title": "Measles confirmed in Ohio infant", "link": "https://www.wkyc.com/m", "domain": "wkyc.com",
            "outlet": "WKYC", "published": NOW - dt.timedelta(hours=2), "text": "", "feed": "t3_gnews_0", "tier_hint": 3}]
    cfg, st = load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json")
    strict = {**cfg, "min_score": 99}
    assert news.process(raw, strict, st, NOW) == []
    assert [i["title"] for i in news.process(raw, cfg, st, NOW)] == ["Measles confirmed in Ohio infant"]


def test_ai_rewrites_and_aggregators_are_dropped(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, o, n, text="": {"title": t, "link": f"https://www.{d}/{n}", "domain": d, "outlet": o,
                                       "published": NOW - dt.timedelta(hours=n), "text": text, "feed": "t3_gnews_0",
                                       "tier_hint": 3}
    raw = [mk("Measles cases climb to 140 in Ohio outbreak", "geneonline.com", "GeneOnline", 1),
           mk("Measles cases climb to 141 in Ohio outbreak", "newsbreak.com", "NewsBreak", 2),
           mk("Dengue cases surge in Florida", "example-health.com", "Example Health", 3, "Powered by Example AI."),
           mk("Measles cases climb to 140 in Ohio", "wkyc.com", "WKYC", 4)]
    drops = []
    out = news.process(raw, load_json(CONFIG / "news.json"), news.load_state(tmp_path / "s.json"), NOW, drops=drops)
    assert [i["domain"] for i in out] == ["wkyc.com"]
    assert sorted(d["reason"] for d in drops) == ["ai_generated", "blocked_source", "blocked_source"]


def test_history_drops_sites_blocked_later(tmp_path):
    path = tmp_path / "h.json"
    rec = lambda n, d: {"id": n, "title": f"Story {n}", "url": f"https://{d}/{n}", "domain": d, "outlet": d,
                        "tier": "local", "published_at": "2026-12-10", "pathogens": ["Measles"], "location": "",
                        "score": 5, "related": 0, "topic": ""}
    news.update_news_history([rec("1", "geneonline.com"), rec("2", "wkyc.com")], path)   # before the block
    news.update_news_history([], path, cfg=load_json(CONFIG / "news.json"))
    assert [r["domain"] for r in load_json(path)["Measles"]] == ["wkyc.com"]


def test_history_keeps_30_days_and_pages_show_15_then_more(tmp_path):
    rec = lambda n, day: {"id": str(n), "title": f"Measles story {n}", "url": f"https://x.com/{n}", "domain": "x.com",
                          "outlet": "X", "tier": "local", "published_at": f"2026-{day}T12:00:00+00:00",
                          "pathogens": ["Measles"], "location": "", "score": 5, "related": 0, "topic": ""}
    path = tmp_path / "h.json"
    now = dt.datetime(2026, 12, 19, tzinfo=dt.timezone.utc)
    items = [rec(n, f"12-{n:02d}") for n in range(1, 19)] + [rec(99, "11-01")]   # Nov 1 is past 30 days
    news.update_news_history(items, path, now=now)
    kept = load_json(path)["Measles"]
    assert len(kept) == 18 and kept[0]["id"] == "18"
    from pipeline import disease_pages
    html = disease_pages.news_html(kept)
    assert html.count("<li>") == 18 and "More news (3)" in html


def test_bluesky_tag_lines_and_hashtag_links():
    items = [{"id": "1", "title": "US issues level 2 health alert for Cuba over chikungunya cases",
              "pathogens": ["Chikungunya"], "location": "Cuba", "domain": "a.com"},
             {"id": "2", "title": "Senate hearing on vaccine schedule", "pathogens": [], "location": "",
              "topic": "policy", "domain": "b.com"},
             {"id": "3", "title": "E. coli outbreak grows to 44", "pathogens": ["E. coli"], "location": "Ohio", "domain": "c.com"}]
    text = bluesky.post_text(items)
    assert text.startswith("#Chikungunya · Cuba\nUS issues") and "Health policy\nSenate" in text and "#Ecoli · Ohio" in text
    facets = bluesky.tag_facets(text, items)
    raw = text.encode()
    assert [raw[f["index"]["byteStart"]:f["index"]["byteEnd"]].decode() for f in facets] == ["#Chikungunya", "#Ecoli"]
    assert bluesky.hashtag("Hepatitis B") == "HepatitisB" and bluesky.hashtag("Unknown illness") == ""

# --- pediatric flu deaths (FluView) -----------------------------------------------

from pipeline import flu_peds   # noqa: E402


def test_flu_peds_reads_fluview_wording():
    p = lambda t: flu_peds.parse(t)
    assert p("No influenza-associated pediatric deaths occurring during the 2026-2027 season have been reported to CDC.") \
        == {"reported": 0, "total": 0}
    assert p("The first influenza-associated pediatric death occurring during the 2026-27 influenza season was reported "
             "to CDC this week.") == {"reported": 1, "total": 1}
    assert p("Five pediatric deaths associated with seasonal influenza virus infection occurring during the 2026-2027 "
             "influenza season were reported to CDC this week for a total of 15 deaths this season. Six "
             "influenza-associated pediatric deaths were reported to CDC during Week 48.") == {"reported": 5, "total": 15}
    assert p("Fifteen influenza-associated pediatric deaths occurring in the 2025-2026 season were reported to CDC this "
             "week, bringing the season total to 32 reported influenza-related pediatric deaths.") == {"reported": 15, "total": 32}
    assert flu_peds.to_int("twenty-three") == 23


def test_flu_peds_update_fills_gaps_and_skips_unreadable(tmp_path):
    pages = {
        (2026, 40): "No influenza-associated pediatric deaths occurring during the 2026-2027 season have been reported.",
        (2026, 41): "Two pediatric deaths associated with seasonal influenza virus infection occurring during the 2026-27 "
                    "influenza season were reported to CDC this week.",
        (2026, 42): "Nothing about children here.",
        (2026, 43): "One pediatric death associated with seasonal influenza virus infection occurring during the 2026-2027 "
                    "influenza season was reported to CDC this week for a total of 3 deaths this season.",
    }

    def fetch(url):
        y, w = int(url.split("/")[-1][:4]), int(url.split("-week-")[1][:2])
        if (y, w) not in pages:
            raise OSError("404")
        return pages[(y, w)].encode()

    path = tmp_path / "fp.json"
    assert flu_peds.update(fetch, path, today=dt.date(2026, 11, 7))   # week 44 now, so reports through week 43
    rows = [(w["week"], w["reported"], w["total"]) for w in load_json(path)["weeks"]]
    assert rows == [(40, 0, 0), (41, 2, 2), (43, 1, 3)]   # week 41's total filled; unreadable week 42 left out
    from pipeline import disease_pages
    html = disease_pages.flu_peds_html(load_json(path))
    assert "<b>3</b> deaths this season (2026–27) as of week 43" in html and 'id="pediatric"' in html


def test_described_enterovirus_and_named_diseases():
    pats = news.compile_terms(load_json(CONFIG / "news.json")["pathogens"])
    f = lambda t: news.find_pathogens(t, pats)
    assert f("Respiratory virus that causes breathing issues, paralysis in rare cases spreading across West Coast") == ["Enterovirus"]
    assert f("Polio virus left child paralyzed in Pakistan") == ["Polio"]
    assert f("EV-D68 detected in Colorado wastewater") == ["Enterovirus"]
    assert f("Botulism outbreak leaves 3 paralyzed") == ["Botulism"]


def test_bluesky_skips_agency_notices():
    items = [{"id": "1", "title": "Nipah virus infection-India", "tier": "agency", "domain": "who.int"},
             {"id": "2", "title": "Measles cases climb in Ohio", "tier": "local", "domain": "wkyc.com"},
             {"id": "3", "title": "Mpox clade I case in Germany", "tier": "national", "domain": "dw.de"}]
    assert [i["id"] for i in bluesky.new_top(items, {})] == ["2", "3"]

def test_local_outbreak_words_and_saint_counties(tmp_path):
    """Real stories the dropped log showed turned away: deaths as "die", spread, "very high" rates, St. counties."""
    U = dt.timezone.utc
    cfg = load_json(CONFIG / "news.json")
    kept = lambda t, d: bool(news.process(
        [{"title": t, "link": f"https://www.{d}/x", "domain": d, "outlet": d, "published": NOW - dt.timedelta(hours=3),
          "text": "", "feed": "t3_gnews_0", "tier_hint": 3}], cfg, news.load_state(tmp_path / f"{d}.json"), NOW))
    assert kept("2 more people die from measles in Indiana, including infant", "wlky.com")
    assert kept("Tennessee among few states with 'very high' flu rates: CDC", "wkrn.com")
    assert kept("St. Joseph County reports highest number of measles cases in the state", "sturgisjournal.com")
    assert not kept("Is it the flu? Should I go to the ER, urgent care or try to see my doctor?", "statesman.com")
    assert news.COUNTY.search("St. Louis County health leaders urge vaccination").group(0) == "St. Louis County"


def test_more_countries_regions_and_outlet_nationalities():
    cfg = load_json(CONFIG / "news.json")
    countries = news.compile_terms(news.location_terms(cfg))
    place = lambda t, d, o: news.place(t, d, o, "local", cfg, countries)
    assert place("Ten-year-old boy dies after battling dengue and influenza", "dominicantoday.com", "Dominican Today") == "Dominican Republic"
    assert place("WHO flags Telangana Nipah cluster", "telanganatoday.com", "Telangana Today") == "India"
    assert place("Iloilo dengue cases rise 16.23%; 28 deaths recorded", "panaynews.net", "Panay News") == "Philippines"
    assert place("Ireland reports first mpox clade I case", "rte.ie", "RTÉ") == "Ireland"
    assert place("Tribal health officials report flu surge", "indiancountrytoday.com", "Indian Country Today") == ""
    assert news.find_location("Reports of a major syphilis outbreak in Japan draw attention; Singapore on alert", countries) == "Japan"


def test_local_us_story_with_no_place_gets_the_us_lift():
    """MPR's "Tuberculosis cases confirmed at Appleton immigration prison" names no place the pipeline knows."""
    assert news.us_story("", "Tuberculosis cases confirmed at Appleton immigration prison", "local", "mprnews.org", "MPR News")
    assert not news.us_story("", "Dengue cases rise", "local", "thestar.com.my", "The Star")      # foreign outlet
    assert not news.us_story("", "Dengue cases rise", "national", "bbc.com", "BBC")              # not a local outlet
    assert not news.us_story("India", "Nipah cluster in Kerala", "local", "kstp.com", "KSTP")    # placed abroad


def test_unknown_sites_are_other_and_local_news_is_recognized():
    cfg = load_json(CONFIG / "news.json")
    t = lambda d, o="": news.tier_of(d, cfg, o or d)
    assert t("kstp.com", "KSTP") == "local"                     # call letters
    assert t("ky3.com", "KY3") == "local"
    assert t("fox59.com", "Fox 59") == "local"                  # network affiliate
    assert t("hawaiinewsnow.com", "Hawaii News Now") == "local"
    assert t("greeleytribune.com", "Greeley Tribune") == "local"  # newspaper name
    assert t("mprnews.org", "MPR News") == "local"              # known local site
    assert t("rochesternh.gov") == "local"                      # local government
    assert t("viruswatcher.com", "Virus Watcher") == "other"    # SEO and content sites
    assert t("ibtimes.com", "International Business Times") == "other"
    assert t("wa.gov.au", "Gov WA") == "local" and t("wired.com", "WIRED") == "other"


def test_unknown_source_listed_only_as_first_report(tmp_path):
    U = dt.timezone.utc
    now = dt.datetime(2026, 12, 20, 12, tzinfo=U)
    mk = lambda t, d, o, n: {"title": t, "link": f"https://www.{d}/{n}", "domain": d, "outlet": o, "text": "",
                             "feed": "t3_0", "tier_hint": 3, "published": dt.datetime(2026, 12, 20, 9, n, tzinfo=U)}
    cfg = load_json(CONFIG / "news.json")
    st = news.load_state(tmp_path / "s.json")
    out = news.process([mk("Measles outbreak in Ohio grows to 40 cases", "wtol.com", "WTOL", 1),
                        mk("Ohio measles outbreak reaches 41 cases, officials say", "healthbuzzdaily.net", "HealthBuzz", 2)],
                       cfg, st, now)
    assert [i["domain"] for i in out] == ["wtol.com"]
    assert out[0]["tier"] == "local" and out[0]["tier_w"] == cfg["tier_weights"]["local"]


def test_local_favor_ranks_but_does_not_lower_the_bar():
    cfg = load_json(CONFIG / "news.json")
    w = cfg["tier_weights"]["local"]
    assert news.below_min({"tier": "local", "score": cfg["min_score"] + cfg["local_favor"] - 0.5}, cfg)
    assert not news.below_min({"tier": "local", "score": cfg["min_score"] + cfg["local_favor"]}, cfg)
    i = {"domain": "viruswatcher.com", "outlet": "Virus Watcher", "tier": "local", "score": 6.0, "base_score": 6.0}
    news.retier(i, cfg)   # stored as local under the old weight (1.0)
    assert i["tier"] == "other" and i["score"] == 6.0 - 1.0 + cfg["tier_weights"]["other"]
    j = {"domain": "kstp.com", "outlet": "KSTP", "tier": "local", "score": 6.0}
    news.retier(j, cfg)
    assert j["score"] == 6.0 - 1.0 + w and j["tier_w"] == w


def test_deaths_for_in_focus(tmp_path):
    from pipeline import deaths
    text = "U.S. Deaths 2026 2025 Total Deaths 22* *Measles-associated deaths are classified"
    assert deaths.measles_deaths(text, 2026) == 22
    assert deaths.measles_deaths(text, 2027) is None          # last year's table never counts as this year's
    assert deaths.measles_deaths("no table here", 2026) is None
    assert deaths.season_start(dt.date(2026, 12, 20)) == ("2026-27", "2026-10-10")
    assert deaths.season_start(dt.date(2027, 2, 1))[0] == "2026-27"
    row = lambda e, c, f: {"group": "By Week", "state": "United States", "start_date": "", "end_date": e + "T00:00:00.000",
                           "covid_19_deaths": c, "influenza_deaths": f}
    got = deaths.season_deaths([row("2026-10-03", "182", "79"), row("2026-10-10", "187", "98"),
                                row("2026-10-17", "193", None)], "2026-10-10")
    assert (got["covid"], got["flu"], got["through"], got["weeks"]) == (380, 98, "2026-10-17", 2)
    # a failed source keeps its last value
    path = tmp_path / "deaths.json"
    page = b"<h3>U.S. Deaths</h3><table><tr><th></th><th>2026</th><th>2025</th></tr><tr><td>Total Deaths</td><td>22*</td></tr></table>"
    side = dict(measles_path=tmp_path / "m.json", resp_path=tmp_path / "r.json")   # never the real data files
    deaths.update(fetch=lambda u: page, soql=lambda d, p: [row("2026-10-10", "187", "98")], path=path,
                  peds_path=tmp_path / "none.json", today=dt.date(2026, 12, 20), **side)
    def boom(*a):
        raise OSError("down")
    deaths.update(fetch=boom, soql=boom, path=path, peds_path=tmp_path / "none.json", today=dt.date(2026, 12, 21), **side)
    out = load_json(path)
    assert out["measles"]["deaths"] == 22 and out["resp"]["covid"] == 187
    assert load_json(tmp_path / "m.json") == {"2026": {"51": 22}}
    assert load_json(tmp_path / "r.json")["areas"]["US"]["flu"] == [["2026-10-10", 98]]


def test_old_death_count_under_a_new_headline_is_dropped(tmp_path):
    U = dt.timezone.utc
    mk = lambda t, d, o, day, h: {"title": t, "link": f"https://www.{d}/{day}", "domain": d, "outlet": o, "text": "",
                                  "feed": "t2_0_0", "tier_hint": 2, "published": dt.datetime(2026, 12, day, h, tzinfo=U)}
    cfg = load_json(CONFIG / "news.json")
    st = news.load_state(tmp_path / "s.json")
    news.process([mk("Pennsylvania measles-related deaths climb to 11 as cases near 2,000", "nbcphiladelphia.com",
                     "NBC10 Philadelphia", 16, 20)], cfg, st, dt.datetime(2026, 12, 16, 21, tzinfo=U))
    assert news.find_location("Two more Pennsylvanians die from measles, death toll now 11", []) == "Pennsylvania"
    assert news.death_count("Two more Pennsylvanians die from measles, death toll now 11")[0] == 11
    out = news.process([mk("Two more Pennsylvanians die from measles, death toll now 11", "wesanews.org", "90.5 WESA", 20, 19)],
                       cfg, st, dt.datetime(2026, 12, 20, 20, tzinfo=U))
    assert all("WESA" not in i["outlet"] for i in out)
    # a higher count is still news
    out = news.process([mk("Pennsylvania measles deaths climb to 12", "wesanews.org", "90.5 WESA", 21, 9)],
                       cfg, st, dt.datetime(2026, 12, 21, 10, tzinfo=U))
    assert any(i["title"] == "Pennsylvania measles deaths climb to 12" for i in out)


def test_bluesky_skips_old_stories_and_repeats_of_posted_news():
    now = dt.datetime(2026, 12, 20, 21, tzinfo=dt.timezone.utc)
    it = lambda i, t, when, dom: {"id": i, "title": t, "pathogens": ["Measles"], "location": "Pennsylvania",
                                  "tier": "local", "domain": dom, "outlet": dom, "published_at": when, "score": 8}
    posted = {"a": "2026-12-16T22:00:00+00:00"}
    stories = {"a": {"title": "Pennsylvania says 2 more people have died from measles, bringing state total to 11 deaths",
                     "pathogens": ["Measles"], "location": "Pennsylvania"}}
    items = [it("b", "Pennsylvania: 2 more people have died from measles, state total now 11 deaths",
                "2026-12-20T19:00:00+00:00", "x.com"),
             it("c", "Measles reaches Erie County", "2026-12-17T19:00:00+00:00", "y.com"),
             it("d", "Measles case confirmed at Erie school", "2026-12-20T15:00:00+00:00", "z.com")]
    assert [i["id"] for i in bluesky.new_top(items, posted, stories=stories, now=now)] == ["d"]


def test_measles_deaths_by_week(tmp_path):
    import datetime as dt
    from pipeline import deaths
    p = tmp_path / "measles_deaths.json"
    p.write_text('{"2026": {"unplaced": 22}}')
    assert deaths.record_measles_weeks(22, 2026, dt.date(2026, 12, 21), p) == {"unplaced": 22}
    rec = deaths.record_measles_weeks(24, 2026, dt.date(2026, 12, 21), p)   # MMWR week 51 of 2026
    assert rec == {"51": 2, "unplaced": 22}
    assert deaths.record_measles_weeks(23, 2026, dt.date(2026, 12, 28), p) == rec   # a lower total changes nothing
    assert deaths.record_measles_weeks(1, 2027, dt.date(2027, 1, 1), p) == {"1": 1}   # last days of MMWR 2026 week 52


def test_resp_deaths_series():
    from pipeline import deaths
    row = lambda st, end, c, f: {"group": "By Week", "state": st, "end_date": end + "T00:00:00.000",   # noqa: E731
                                 **({"covid_19_deaths": str(c)} if c is not None else {}),
                                 **({"influenza_deaths": str(f)} if f is not None else {})}
    rows = [row("United States", "2026-12-05", 300, 400), row("United States", "2026-12-12", 250, 380),
            row("Alaska", "2026-12-12", None, 12), row("New York", "2026-12-12", 20, 30),
            row("New York City", "2026-12-12", 10, None), row("United States", "2026-01-03", 1, 1),
            {"group": "By Month", "state": "United States", "end_date": "2026-12-31"}]
    got = deaths.resp_series(rows, "2026-06-01", "2026-10-04")
    assert got["season_start"] == "2026-10-04"
    assert got["areas"]["US"]["covid"] == [["2026-12-05", 300], ["2026-12-12", 250]]
    assert got["areas"]["AK"] == {"covid": [["2026-12-12", None]], "flu": [["2026-12-12", 12]]}
    assert got["areas"]["NY"] == {"covid": [["2026-12-12", 30]], "flu": [["2026-12-12", None]]}
    assert "NYC" not in got["areas"]


def test_wastewater_detections_for_disease_pages():
    from pipeline import disease_pages, resp, share_cards
    weeks = ["2026-11-07", "2026-11-14"]
    rows = [{"site": "a", "state_territory": "wi", "sample_collect_date": "2026-11-04", "pcr_target_detect": "yes"},
            {"site": "b", "state_territory": "wi", "sample_collect_date": "2026-11-10", "pcr_target_detect": "no"},
            {"site": "c", "state_territory": "ny", "sample_collect_date": "2026-11-12", "pcr_target_detect": "no"}]
    e = dict(resp.summarize_h5(rows, weeks), latest_week="2026-11-14")
    assert e["national"]["detected_recent"] == 1 and e["national"]["sites_recent"] == 3
    paths = {"Wisconsin": "M0 0", "New York": "M1 1", "Ohio": "M2 2"}
    page = disease_pages.ww_detect_html(e, "Measles", paths, "wastewater", "/disease/measles/wastewater/")
    assert "Found at <b>1</b> of 3 sites" in page and "Wisconsin 1" in page and "New York 1" not in page
    assert disease_pages.ww_detect_html({"national": {"sites_recent": 0}}, "Measles", paths, "x", "") == ""
    card = share_cards.ww_detect_card(e, "Mpox clade I", paths)
    assert card["big"] == "1 of 3" and card["title"] == "Mpox clade I in wastewater"


def test_deaths_query_quotes_the_reserved_word(tmp_path):
    from pipeline import deaths
    asked = []
    deaths.update(fetch=lambda url: b"", soql=lambda ds, params: asked.append(params["$where"]) or [],
                  path=tmp_path / "deaths.json", peds_path=tmp_path / "none.json", today=dt.date(2026, 12, 22),
                  measles_path=tmp_path / "m.json", resp_path=tmp_path / "resp.json")
    assert asked and asked[0].startswith("`group` = 'By Week'")


def test_cdc_action_only_one_local_paper_has_is_held(tmp_path):
    U = dt.timezone.utc
    now = dt.datetime(2026, 12, 24, 15, tzinfo=U)
    OUT = {"wataugademocrat.com": "Watauga Democrat", "cleveland.com": "Cleveland.com", "nbcnews.com": "NBC News"}
    mk = lambda t, d, n: {"title": t, "link": f"https://www.{d}/{n}", "domain": d, "outlet": OUT[d], "text": "",
                          "feed": "policy_0", "tier_hint": 3, "published": dt.datetime(2026, 12, 24, 6, n, tzinfo=U)}
    cfg = load_json(CONFIG / "news.json")
    jj = "CDC, FDA recommend pause of Johnson and Johnson vaccine after six people develop blood clots"
    lone, st, drops = [mk(jj, "wataugademocrat.com", 1)], news.load_state(tmp_path / "s.json"), []
    assert news.process(lone, cfg, st, now, drops=drops) == []
    assert [d["reason"] for d in drops] == ["one_local_outlet"]
    # looked at again: listed once a second outlet has it, and it stays listed on the next run
    out = news.process(lone + [mk(jj, "cleveland.com", 2)], cfg, st, now)
    assert len(out) == 1
    assert len(news.process([], cfg, st, now + dt.timedelta(hours=2))) == 1
    # a national outlet alone is enough, and a headline that names a place is local reporting
    for t, d in ((jj, "nbcnews.com"), ("CDC recommends measles vaccine for infants in Kentucky", "cleveland.com")):
        assert len(news.process([mk(t, d, 3)], cfg, news.load_state(tmp_path / "x.json"), now)) == 1, t


def test_bluesky_holds_repeats_legal_news_and_explainers():
    now = dt.datetime(2026, 12, 20, 20, tzinfo=dt.timezone.utc)
    mk = lambda t, p="", loc="", **k: {"id": t[:9], "title": t, "pathogens": [p] if p else [], "location": loc, "tier": "local", **k}
    at = "2026-12-19T08:00:00+00:00"
    done = [dict(mk("Indiana reports 2 measles-related deaths as US death toll rises to 22", "Measles", "Indiana"), at=at),
            dict(mk("Pennsylvania says 2 more people have died from measles, bringing state total to 11 deaths", "Measles", "Pennsylvania"),
                 at="2026-12-10T08:00:00+00:00"),
            dict(mk("Kentucky reaches 324 confirmed measles cases in 2026", "Measles", "Kentucky"), at=at)]
    why = lambda *a, **k: bluesky.why_not(mk(*a, **k), done, now)
    assert why("As US measles cases pass 9,000, Indiana reports two more deaths", "Measles", "Indiana")   # the 9,000 is national
    assert why("Two more Pennsylvanians die from measles, death toll now 11", "Measles", "Pennsylvania")
    assert why("Kentucky measles cases reach 351", "Measles", "Kentucky") == ""                           # a higher count is news
    assert why("Kentucky measles outbreak slows", "Measles", "Kentucky")
    assert why("Settlement reached in fatal Magrudis Listeria case", "Listeria")
    assert why("Pediatricians sue over vaccine schedule", topic="policy", related=2) == ""                # health policy, not a side story
    assert why("Flu sends ER visits to a five-year high in Ohio", "Influenza", "Ohio") == ""
    assert why("Why are COVID cases surging in Italy?", "COVID-19", "Italy")
    held = {}
    out = bluesky.new_top([mk("Settlement reached in fatal Listeria case", "Listeria", domain="a.com"),
                           mk("Cholera outbreak in Mozambique", "Cholera", "Mozambique", domain="b.com")], {}, now=now, held=held)
    assert bluesky.new_top([mk("Salad recall roundup", "Listeria", score=4.5)], {}, now=now) == []   # too weak to post
    assert [i["location"] for i in out] == ["Mozambique"] and [h["reason"] for h in held.values()] == ["legal or ceremonial news"]


def test_who_news_is_not_the_outlets_country():
    cfg = load_json(CONFIG / "news.json")
    c = news.compile_terms(news.location_terms(cfg))
    assert news.place("WHO chief urges pause in hostilities to curb Ebola outbreak", "aa.com.tr", "Anadolu Ajansı", "wire", cfg, c) == ""
    assert news.find_pathogens("Avian flu strikes turkey operations", news.compile_terms(cfg["pathogens"])) == ["H5N1"]


def test_article_date_reads_the_pages_own_date():
    from pipeline import article_date as ad
    ld = '{"@graph":[{"@type":"WebPage","datePublished":"2026-12-24"},{"@type":["NewsArticle"],"datePublished":"2021-04-13T12:00:00-04:00"}]}'
    assert ad.date_in({"ld": ["not json", ld], "meta": []}) == dt.date(2021, 4, 13)
    assert ad.date_in({"meta": [["townnews.content.published_time", "2021-04-13T16:00:00Z"]]}) == dt.date(2021, 4, 13)
    assert ad.date_in({"url": "https://x.com/2021/4/13/pause"}) == dt.date(2021, 4, 13)
    assert ad.date_in({"meta": [["article:published_time", "Apr 13, 2021"]]}) == dt.date(2021, 4, 13)
    assert ad.date_in({"url": "https://x.com/news", "meta": [["date", "yesterday"]]}) is None


def test_bluesky_opens_the_article_before_posting(tmp_path):
    now = dt.datetime(2026, 12, 24, 15, tzinfo=dt.timezone.utc)
    mk = lambda n, t, p, loc, tier="local": {"id": n, "title": t, "pathogens": [p], "location": loc, "tier": tier, "score": 9,
                                             "url": f"https://{n}.com/a", "domain": f"{n}.com", "published_at": "2026-12-24T06:00:00+00:00"}
    items = [mk("old", "Mumps outbreak in Iowa", "Mumps", "Iowa"), mk("shut", "Cholera in Zambia", "Cholera", "Zambia"),
             mk("ap", "Dengue in Peru", "Dengue", "Peru", "wire"), mk("ok", "Plague in Madagascar", "Plague", "Madagascar")]
    dates = {"https://old.com/a": dt.date(2021, 4, 13), "https://ok.com/a": dt.date(2026, 12, 23)}
    held = {}
    out = bluesky.new_top(items, {}, now=now, held=held, date_of=dates.get)
    assert [i["id"] for i in out] == ["ap", "ok"]   # AP's page wouldn't open, but a wire story can go without
    assert held["old"]["reason"] == "old article" and held["shut"]["reason"].startswith("couldn't check")
    state = {"posted": {}}
    bluesky.log_held(state, held, now, "2026-12-10")
    write_json(tmp_path / "b.json", state)
    assert news.old_articles(tmp_path / "b.json") == {"https://old.com/a": {"hide": True}}   # off the news page too


def test_antivaccine_claims_are_never_listed(tmp_path):
    cfg = load_json(CONFIG / "news.json")
    bad = lambda t: news.vaccine_misinformation(t, cfg)
    for t in ("‘My 5-month-old son won’t get a single vaccine’: Dr. Kory challenges ‘safety’ after COVID Vax deaths",
              "‘Deaths would’ve gone down in 2021, but didn't’: Dr McCullough, Johnson expose COVID vaccine ‘lies’",
              "‘Big pharma made billions!’: Witness drops shocking COVID vaccine ‘revelation’ at fiery hearing",
              "'Spike proteins in tumor?': Chilling claim on 'mRNA COVID vaccines causing Cancer' at Senate hearing",
              "EXCLUSIVE: CIA Secrets And COVID Vaccine Deaths? Inside The Lawsuit Headed For Trial"):
        assert bad(t), t
    for t in ("Vaccine committee remade by RFK Jr. elects leaders who have made false claims about immunizations",
              "WHO says no proven link between paracetamol, vaccines and autism",
              "Fact check: No, mRNA vaccines do not cause turbo cancer",
              "After RFK Jr. revamp, childhood vaccine injury panel plots meeting by year-end",
              "Catholic Bishops Clash With Texas Over School Vaccine Rules",
              "Unvaccinated teen in Ohio dies from measles complications", "Mitch McCullough named hospital CEO"):
        assert not bad(t), t
    now = dt.datetime(2026, 12, 27, 15, tzinfo=dt.timezone.utc)
    raw = [{"title": "Dr. Kory says COVID vaccines cause deaths", "link": "https://www.nbcnews.com/a", "domain": "nbcnews.com",
            "outlet": "NBC News", "text": "", "feed": "policy_0", "tier_hint": 3, "published": now}]
    drops = []
    assert news.process(raw, cfg, news.load_state(tmp_path / "s.json"), now, drops=drops) == []   # whoever publishes it
    assert [d["reason"] for d in drops] == ["vaccine_misinformation"]


def test_tabloids_and_video_clips_are_dropped():
    cfg = load_json(CONFIG / "news.json")
    blocked = set(cfg["blocked_sources"])
    for d in ("firstpost.com", "news18.com", "wionews.com", "thesun.co.uk", "mirror.co.uk", "finalcall.com"):
        assert news.blocked_source(d, "", blocked), d
    for d in ("ndtv.com", "thehindu.com", "bbc.com", "nypost.com", "dailymirror.lk"):
        assert not news.blocked_source(d, "", blocked), d
    for t in ("New Covid Outbreak as Perijove Variant Spreads in US & Europe: 900 Hospitalised in Italy | Vantage",
              "Watch Dr. Marc Siegel warns of surging norovirus and 'triple-demic' cases - America's Newsroom",
              "Video | Tiger Hunt Day 5 | Nipah Death Toll Rises In Telangana",
              "Video Measles cases approaching 7,000 in the US: CDC", "WATCH: Measles exposure at airport"):
        assert news.video_clip(t, cfg), t
    for t in ("Watch for measles symptoms, health officials say", "Video shows raccoon with rabies attacking man",
              "Ebola watch: 12 new cases", "Hurricane watch issued as cholera spreads"):
        assert not news.video_clip(t, cfg), t
