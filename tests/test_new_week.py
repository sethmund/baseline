import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("new_week", Path(__file__).parents[1] / "scripts" / "new_week.py")
new_week = importlib.util.module_from_spec(spec)
spec.loader.exec_module(new_week)


def data(year, week, ytd):
    return {"current": {"year": year, "week": week, "week_ending": "2026-12-19"},
            "headline": {"above": 12, "below": 6, "total": 30}, "watchlist": [{"id": "measles", "ytd": ytd}]}


def test_only_a_newer_week_gets_a_message():
    assert new_week.summary(data(2026, 49, 7496), data(2026, 49, 7600)) == ""
    text = new_week.summary(data(2026, 49, 7496), data(2026, 50, 7800))
    assert "week 50, 2026" in text and "7,800 this year, +304 since" in text


def test_new_year_counts_as_newer():
    text = new_week.summary(data(2026, 52, 8000), data(2027, 1, 90))
    assert "week 1, 2027" in text and "since the last update" not in text
