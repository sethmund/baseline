from pipeline import forecast_archive as fa


def flu(ref="2026-12-12", median=100.0):
    return {"model": "m", "reference_date": ref, "data_through": "2026-12-05", "generated": "g",
            "states": {"US": {"fc_dates": ["2026-12-12"], "fc": [[50, 80, median, 120, 200]]},
                       "AL": {"fc_dates": [], "fc": None}}}


def test_runs_append_only_when_numbers_change(tmp_path):
    e = fa.own_flu(flu())[0]
    assert fa.save(e, tmp_path)
    assert not fa.save(fa.own_flu(flu())[0], tmp_path)          # same numbers: no new run
    assert fa.save(fa.own_flu(flu(median=110))[0], tmp_path)   # refit: kept beside the first
    doc = fa.load_json(tmp_path / "endemicity-flu" / "2026-12-12.json")
    assert [r["targets"]["hosp"]["US"][0][3] for r in doc["runs"]] == [100.0, 110.0]
    assert "AL" not in doc["runs"][0]["targets"]["hosp"]


def test_hub_states_only_from_same_reference_date():
    q = [{"date": "2026-12-05", "q025": 1, "q25": 2, "q50": 3, "q75": 4, "q975": 5}]
    nat = {"generated": "g", "hubs": [{"id": "flu", "ensemble": "FluSight-ensemble", "reference_date": "2026-12-05",
                                       "targets": {"hosp": {"ensemble": q}}}]}
    st = {"reference": {"flu": "2026-11-28"}, "hubs": {"flu": {"hosp": {"AL": {"ensemble": q}}}}}
    [e] = fa.hub_ensembles(nat, st)
    assert e["source"] == "flusight-ensemble" and list(e["targets"]["hosp"]) == ["US"]
    st["reference"]["flu"] = "2026-12-05"
    assert list(fa.hub_ensembles(nat, st)[0]["targets"]["hosp"]) == ["US", "AL"]
