import pytest

from pipeline import build_site, stories

GOOD = """title: Measles in Testland
date: 2026-12-22
disease: measles
answer: No
{extra}---
First <b>paragraph</b>.

Second one.

## Chart
2025: 1,200
2026: 3400*

## Updates
2026-12-30: Now 4,000.
"""


def test_parse_reads_text_chart_and_updates():
    s = stories.parse(GOOD.format(extra=""), "x")
    assert s["paragraphs"] == ["First <b>paragraph</b>.", "Second one."]
    assert s["chart"] == [("2025", 1200, False), ("2026", 3400, True)]
    assert s["updates"] == [("2026-12-30", "Now 4,000.")]
    page = stories.write_up(s)
    assert "<b>" not in page and "&lt;b&gt;" in page


@pytest.mark.parametrize("bad", ["title: x\n", "title: x\ndate: 2026-13-01\nanswer: No\n---\nhi", "title: x\ndate: 2026-12-01\n---\nhi",
                                 "title: x\ndate: 2026-12-01\nanswer: No\n---\nhi\n## Chart\n2026: lots"])
def test_bad_files_are_skipped_not_fatal(tmp_path, bad):
    (tmp_path / "bad.md").write_text(bad)
    (tmp_path / "good.md").write_text(GOOD.format(extra=""))
    assert [s["slug"] for s in stories.load(tmp_path)] == ["good"]


def test_drafts_stay_off_the_live_site(tmp_path):
    (tmp_path / "a.md").write_text(GOOD.format(extra="draft: yes\n"))
    assert stories.load(tmp_path) == []
    assert len(stories.load(tmp_path, drafts=True)) == 1


def test_every_story_in_the_repo_parses():
    files = list(stories.STORY_DIR.glob("*.md"))
    assert len(stories.load(drafts=True)) == len(files)


def test_disease_page_lists_its_stories_above_the_news():
    s = stories.parse(GOOD.format(extra=""), "x")
    body = build_site.with_stories('<h1>M</h1><section class="dz-news">n</section>', "measles", [s])
    assert body.index("/normal/x/") < body.index("dz-news\">n")
    assert build_site.with_stories("<h1>M</h1>", "mumps", [s]) == "<h1>M</h1>"


def test_home_block_order_and_fallback(tmp_path):
    for name, order in (("a", 2), ("b", 1)):
        (tmp_path / f"{name}.md").write_text(GOOD.format(extra=f"order: {order}\n"))
    written = stories.load(tmp_path)
    assert [s["slug"] for s in written] == ["b", "a"]
    assert "/normal/b/" in stories.home_html(written, "Me")
    assert stories.home_html([], "Me") == "" and 'id="note-body"' in build_site.NOTE_BLOCK


def test_average_line_leaves_out_the_marked_year():
    text = GOOD.format(extra="average: yes\n").replace("2025: 1,200", "2024: 1,000\n2025: 1,201")
    page = stories.write_up(stories.parse(text, "x"))
    assert "st-avg" not in page   # fewer than six years draw as rows, which have no average line
    rows = [(str(y), 100 + y - 2016, False) for y in range(2016, 2026)] + [("2026", 900, True)]
    chart = stories.chart_html(rows, True)
    assert 'class="st-avg"' in chart and "2016 to 2025 average, 104" in chart
    assert "st-avg" not in stories.chart_html(rows)


def test_home_section_links_follow_what_is_published():
    assert build_site.home_toc(True).index("#normal") < build_site.home_toc(True).index("#daily")
    assert "#normal" not in build_site.home_toc(False)   # the weekly note has the spot


def test_share_card_marks_the_year_and_the_average():
    rows = [(str(y), 100, False) for y in range(2016, 2026)] + [("2026", 95, True)]
    s = {"title": "A <b>", "answer": "Yes", "chart": rows, "average": True}
    card = build_site.og_image.story_card_html("E", "https://e.org", stories.HEADING, s, "First.")
    assert "average 100" in card and card.count(f'fill="{build_site.og_image.COUNT}"/>') == 1 and "A &lt;b&gt;" in card
    assert "First." in build_site.og_image.story_card_html("E", "https://e.org", "Q", dict(s, chart=[]), "First.")


def test_share_sits_with_the_chart():
    s = stories.parse(GOOD.format(extra=""), "x")
    page = stories.body(s, {}, [], {})
    assert page.count('class="linkish share"') == 1 and page.index("st-bar") < page.index("st-share") < page.index("<figcaption>")
    assert 'data-share-url="/normal/x/"' in page
    assert stories.body(dict(s, chart=[]), {}, [], {}).count('class="linkish share"') == 1
    assert "share" not in stories.home_html([s], "Me")
