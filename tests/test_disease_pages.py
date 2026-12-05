from pipeline import disease_pages as dp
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
