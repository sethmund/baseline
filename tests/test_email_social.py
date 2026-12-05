import datetime as dt
import json
from pathlib import Path

from pipeline import news, recap, social


def test_last_week_is_previous_monday_to_sunday():
    assert recap.last_week(dt.date(2026, 12, 7)) == (dt.date(2026, 11, 30), dt.date(2026, 12, 6))   # a Monday
    assert recap.last_week(dt.date(2026, 12, 9)) == (dt.date(2026, 11, 30), dt.date(2026, 12, 6))   # midweek


def story(i, title, score, day, us=True, path=("Measles",), place="Indiana"):
    return {"id": str(i), "title": title, "url": f"https://example.com/{i}", "outlet": "Outlet", "score": score,
            "published_at": f"{day}T12:00:00+00:00", "pathogens": list(path), "location": place,
            "score_reasons": ["us"] if us else []}


def test_top_stories_us_first_one_per_outbreak_and_in_week_only():
    archive = [story(1, "a", 9, "2026-12-01"), story(2, "a again", 8, "2026-12-02"),          # same pathogen + place
               story(3, "b", 7, "2026-12-03", path=("Dengue",), place="Florida"),
               story(4, "abroad", 9, "2026-12-03", us=False, place="Gaza"),
               story(5, "too old", 10, "2026-11-20")]
    us, world = recap.top_stories(archive, dt.date(2026, 11, 30), dt.date(2026, 12, 6))
    assert [x["title"] for x in us] == ["a", "b"]
    assert [x["title"] for x in world] == ["abroad"]


def test_archive_keeps_ten_days_and_highest_score(tmp_path):
    now = dt.datetime(2026, 12, 7, tzinfo=dt.timezone.utc)
    path = tmp_path / "a.json"
    news.update_archive([story(1, "x", 3, "2026-12-05"), story(2, "old", 5, "2026-11-20")], now, path)
    kept = news.update_archive([story(1, "x", 6, "2026-12-05")], now, path)
    assert [(x["id"], x["score"]) for x in kept] == [("1", 6)]


def test_kit_draft_request_never_schedules_a_send():
    seen = {}

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"broadcast": {"id": 1, "status": "draft"}}'

    def opener(req, timeout):
        seen["body"], seen["headers"], seen["url"] = json.loads(req.data), dict(req.headers), req.full_url
        return Resp()

    out = recap.save_draft({"subject": "s", "preview_text": "p", "content": "<p>c</p>", "description": "d"}, "k", opener)
    assert out["status"] == "draft"
    assert seen["url"] == "https://api.kit.com/v4/broadcasts"
    assert seen["body"]["send_at"] is None and seen["body"]["public"] is False
    assert seen["headers"]["X-kit-api-key"] == "k"


SUMMARY = {"current": {"year": 2026, "week": 47, "week_ending": "2026-11-28"},
           "headline": {"above": 2, "total": 4, "other": 0},
           "diseases": [{"id": "a", "name": "Alpha"}, {"id": "b", "name": "Beta"}, {"id": "c", "name": "Gamma"}],
           "watchlist": [{"id": "measles", "name": "Measles", "ytd": 600, "prev_ytd": 100, "ratio": 6.0, "off_chart": True},
                         {"id": "dengue", "name": "Dengue", "ytd": 50, "prev_ytd": 40, "late_weekly": True,
                          "state_surges": [{"id": "FL", "name": "Florida", "ytd": 30, "prev_ytd": 10, "ratio": 3.0}]},
                         {"id": "plague", "name": "Plague", "ytd": 0}]}
US = {"results": {"a": {"status": "above", "ratio": 2.0}, "b": {"status": "above", "ratio": 1.5},
                  "c": {"status": "below", "ratio": 0.5}}}


def test_weekly_post_text_and_link(tmp_path):
    p = social.weekly_post(SUMMARY, US, "https://endemicity.org", tmp_path)
    assert p["link"] == "https://endemicity.org/week-2026-47.html"
    assert p["text"].startswith("MMWR week 47: 2 of 4 tracked diseases are above baseline.")
    assert "Alpha 2.0×, Beta 1.5×" in p["text"] and "Gamma 0.5×" in p["text"]
    assert len(p["text"]) <= social.MAX_TEXT


def test_focus_posts_cover_national_and_state_surges(tmp_path):
    posts = social.focus_posts(SUMMARY, "https://endemicity.org", tmp_path)
    assert [p["link"] for p in posts] == ["https://endemicity.org/disease/measles/",
                                         "https://endemicity.org/disease/dengue/?area=FL"]
    assert "weeks late" in posts[1]["text"]


def test_due_skips_posted_links_and_spaces_stories(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "areas").mkdir(parents=True)
    (data / "baseline.json").write_text(json.dumps(SUMMARY))
    (data / "areas" / "US.json").write_text(json.dumps(US))
    now = dt.datetime(2026, 12, 7, 18, tzinfo=dt.timezone.utc)
    (data / "news.json").write_text(json.dumps([story(1, "Big US story", 9, "2026-12-07"),
                                                story(2, "Abroad", 12, "2026-12-07", us=False)]))
    posted = {"https://endemicity.org/week-2026-47.html", "https://endemicity.org/disease/measles/"}
    kinds = [(p["kind"], p["link"]) for p in social.due(data, tmp_path, posted, [], now)]
    assert kinds == [("focus", "https://endemicity.org/disease/dengue/?area=FL"), ("story", "https://example.com/1")]
    # a story posted 3 hours ago: no second one today
    recent = [(now - dt.timedelta(hours=3)).isoformat()]
    assert all(p["kind"] != "story" for p in social.due(data, tmp_path, posted, recent, now))


def test_bluesky_post_record_shape(tmp_path):
    calls = []

    class Resp:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(self.body).encode()

    def opener(req, timeout):
        method = req.full_url.split("/xrpc/")[1].split("?")[0]
        calls.append((method, req.data, dict(req.headers)))
        if method == "com.atproto.server.createSession":
            return Resp({"did": "did:plc:x", "accessJwt": "jwt"})
        if method == "com.atproto.repo.uploadBlob":
            return Resp({"blob": {"$type": "blob", "ref": {"$link": "b"}, "mimeType": "image/png", "size": 3}})
        return Resp({"uri": "at://did:plc:x/app.bsky.feed.post/1"})

    img = tmp_path / "c.png"
    img.write_bytes(b"png")
    b = social.Bluesky("endemicity.org", "pw", opener=opener)
    assert b.post("hello", "https://endemicity.org/", "T", "D", img).startswith("at://")
    method, data, headers = calls[-1]
    rec = json.loads(data)["record"]
    assert method == "com.atproto.repo.createRecord" and headers["Authorization"] == "Bearer jwt"
    assert rec["text"] == "hello" and rec["embed"]["external"]["uri"] == "https://endemicity.org/"
    assert rec["embed"]["external"]["thumb"]["ref"]["$link"] == "b"
