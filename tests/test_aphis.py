import datetime as dt

import pytest

from pipeline import aphis, disease_pages

HEAD = "State,County,Collection Date,Date Detected,HPAI Strain,Bird Species,WOAH Classification,Sampling Method,Submitting Agency\n"


def csv_bytes(rows):
    return (HEAD + "".join(f"{s},X,{d},{d},EA H5,Mallard,Wild bird,Hunter harvest,NWDP\n" for s, d in rows)).encode()


def test_summarize_counts_recent_days_and_weeks():
    latest = dt.date(2026, 12, 2)
    rows = [("Illinois", latest.strftime("%m/%d/%Y"))] * 3 + [("Texas", (latest - dt.timedelta(days=29)).strftime("%m/%d/%Y"))]
    rows += [("Ohio", (latest - dt.timedelta(days=30)).strftime("%m/%d/%Y"))]   # one day outside the window
    obj = aphis.summarize(aphis.read_rows(csv_bytes(rows)))
    assert obj["latest"] == "2026-12-02"
    assert obj["recent"] == 4 and obj["recent_states"] == 2
    assert obj["states"][0] == {"name": "Illinois", "area": "IL", "n": 3}
    assert len(obj["weekly"]) == aphis.WEEKS and sum(obj["weekly"]) == 5
    assert dt.date.fromisoformat(obj["weeks"][-1]).weekday() == 5   # weeks end on Saturday


def test_read_rows_rejects_a_changed_table():
    with pytest.raises(ValueError):
        aphis.read_rows(b"State,Count\nIllinois,3\n")


def test_wild_birds_and_mmr_blocks_render():
    obj = aphis.summarize(aphis.read_rows(csv_bytes([("Illinois", "12/02/2026")])))
    assert "Wild birds" in disease_pages.wild_birds_html(obj)
    m = {"year": "2025-26", "prev_year": "2024-25", "national": {"mmr": 92.4, "exempt": 4.2, "mmr_prev": 92.5},
         "states": [{"area": "ID", "name": "Idaho", "mmr": 75.2}]}
    html = disease_pages.mmr_html(m, {"Idaho": "M0 0", "Montana": "M1 1"})
    assert 'id="mmr"' in html and "Idaho 75.2%" in html and 'class="st nd"' in html
    assert disease_pages.mmr_html({}, {}) == ""
