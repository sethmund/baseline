import datetime as dt

from pipeline import disease_pages as dp
from pipeline import resp
from pipeline.common import CONFIG, load_json


def test_parse_reference_sections_bullets_and_meta():
    ref = dp.parse_reference("cdc: https://www.cdc.gov/x/\nnews: Vibrio, Cholera\n\n## What it is\nLine one\ncontinues.\n\n"
                             "Second para.\n\n## Signs\n- one\n- *two*\n")
    assert ref["meta"]["cdc"] == "https://www.cdc.gov/x/"
    assert ref["meta"]["news"] == ["Vibrio", "Cholera"]
    assert ref["sections"][0]["blocks"] == [("p", "Line one continues."), ("p", "Second para.")]
    assert ref["sections"][1]["blocks"] == [("ul", ["one", "*two*"])]
    assert "<em>two</em>" in dp.reference_html(ref)


def test_every_tracked_disease_has_reference_notes():
    cfg = load_json(CONFIG / "baseline.json")
    ids = [d["id"] for d in cfg["diseases"]] + [w["id"] for w in cfg.get("watchlist", [])]
    missing = [i for i in ids if not (dp.REF_DIR / f"{i}.md").exists()]
    assert not missing
    for i in ids:
        ref = dp.load_reference(i)
        assert ref["meta"].get("case_definition", "").startswith("https://ndc.services.cdc.gov/"), i
        assert len(ref["sections"]) >= 4, i


def test_news_matches_label_or_headline_word_only():
    meta = {"news": ["Vibrio"], "news_words": "flesh-eating"}
    items = [{"title": "Vibrio cases up", "pathogens": ["Vibrio"]},
             {"title": "Flesh-eating bacteria warning", "pathogens": []},
             {"title": "Measles outbreak", "pathogens": ["Measles"]}]
    assert [i["title"] for i in dp.news_for(meta, "Vibriosis", items)] == items_titles(items[:2])


def items_titles(items):
    return [i["title"] for i in items]


def test_season_chart_skips_missing_weeks_and_scales():
    season = {"band_lo": [0, 1, None, 1], "band_hi": [2, 3, None, 3], "median": [1, 2, None, 2],
              "this_year": [1, 4, None, None]}
    svg = dp.season_svg(season, "above")
    assert 'class="dz-line up"' in svg
    assert svg.count("Z") == 1          # one band polygon for the unbroken run before the gap
    assert ">5<" in svg                 # nice axis maximum above the peak of 4


def test_map_setting_embeds_https_only():
    ref = dp.parse_reference("map: https://sethmund.github.io/measles-map/\n\n## What it is\nx\n")
    out = dp.map_html(ref, "Measles")
    assert 'src="https://sethmund.github.io/measles-map/"' in out and "Open full map" in out
    assert dp.map_html(dp.parse_reference("map: javascript:alert(1)\n\n## A\nx\n"), "X") == ""
    assert dp.map_html(dp.parse_reference("map: http://example.com/\n\n## A\nx\n"), "X") == ""


def test_map_origins_cover_measles():
    assert "https://sethmund.github.io" in dp.map_origins()


# ---- COVID-19, flu and RSV against past seasons ----

def ed_rows(value, last="2026-12-12", areas=("United States", "Indiana")):
    """Weekly rows from 2022-10-01; value(week_end) -> percent for all three viruses."""
    day, out = dt.date(2022, 10, 1), []
    while day <= dt.date.fromisoformat(last):
        v = value(day)
        out += [{"week_end": f"{day}T00:00:00.000", "geography": a, **{c: v for c in resp.ED_COLUMNS.values()}} for a in areas]
        day += dt.timedelta(days=7)
    return out


def test_seasons_average_matches_mmwr_weeks_across_a_53_week_year():
    # each past season holds its own level, so any week's average and range are known; week 53 of 2025 must not
    # push the weeks after it out of line
    level = {2021: 1, 2022: 1, 2023: 2, 2024: 3, 2025: 6, 2026: 6}
    obj = resp.seasons_from(ed_rows(lambda d: level[resp.season_of(d.isoformat())[0]] + resp.season_of(d.isoformat())[1] / 100))
    assert obj["past"] == ["2022–23", "2023–24", "2024–25", "2025–26"] and obj["season"] == "2026–27"
    us = obj["viruses"]["flu"]["US"]
    at = {w: i for i, w in enumerate(obj["weeks"])}
    for week in (40, 49, 1, 10):
        assert us["avg"][at[week]] == round(3 + week / 100, 2)
        assert (us["lo"][at[week]], us["hi"][at[week]]) == (round(1 + week / 100, 2), round(6 + week / 100, 2))
    assert us["latest"] == 6.49 and us["ratio"] == 1.9 and us["read"] == "1.9× the average for this week."
    assert us["now"][at[49]] == 6.49 and us["now"][at[50]] is None
    assert len(us["avg"]) == resp.WINTER_WEEKS and len(obj["viruses"]["covid"]["US"]["avg"]) == 52


def test_seasons_missing_latest_week_says_so():
    rows = ed_rows(lambda d: 2.0)
    for r in rows[-2:]:
        if r["geography"] == "Indiana":
            for c in resp.ED_COLUMNS.values():
                r.pop(c)
    a = resp.seasons_from(rows)["viruses"]["flu"]["IN"]
    assert a["latest"] is None and a["ratio"] is None and a["read"] == "Not reported this week."


def test_covid_reading_also_names_last_winters_peak():
    read = lambda latest: resp.season_read("covid", {"latest": latest, "ratio": 0.7, "winter_peak": 2.0})
    assert read(1.0) == "0.7× the average for this week, 50% of last winter's peak."
    assert read(2.1) == "0.7× the average for this week, above last winter's peak."


def test_resp_page_opens_on_past_seasons_and_falls_back_without_them():
    v = {"id": "flu", "name": "Influenza", "hub": "flu"}
    info = {"last": 5, "last_date": "2026-12-12", "weekly": [1, 2, 3, 5], "dates": ["2026-11-21", "2026-11-28", "2026-12-05", "2026-12-12"], "change": 400}
    ref = {"meta": {"news": []}, "sections": []}
    page = dp.resp_body(v, info, ref, [], deaths=True, seasons=resp.seasons_from(ed_rows(lambda d: 2.0)))
    assert page.index('data-m="seasons" aria-pressed="true"') < page.index('data-m="cases" aria-pressed="false"') < page.index('data-m="deaths"')
    assert "At the average for this week." in page and 'data-show="cases" hidden' in page
    plain = dp.resp_body(v, info, ref, [], deaths=False)
    assert "dz-measure" not in plain and 'data-show="cases">' in plain
