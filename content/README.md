# Content you edit by hand

Everything in this folder is written by you. The pipeline reads it, checks it, and copies it into the site.

## `note.md`: the weekly note

Two header lines, a `---`, then the note:

```
issue: 12
date: 2027-02-23
---
Pertussis is still above its range in the Midwest...
```

Plain text. A blank line starts a new paragraph.

## `papers.md`: selected papers

One block per paper, blank line between blocks:

```
https://doi.org/10.3201/eid3201.250000
added: 2026-12-01
why: One or two lines in your words on why it matters.
pathogen: Measles
place: United States
type: Outbreak investigation
```

Only the link is required. Title, journal, date and first author come from Crossref using the DOI
(cached in `data/raw/papers_meta.json`, so each DOI is looked up once). Any of `title:`, `journal:`,
`published:` or `authors:` overrides the lookup. If a link has no DOI in it (some EID article pages),
add a `doi:` line or a `title:` line. `added` sets the order, newest first. The homepage shows the
newest 6; `reading.html` lists them all, with the books from `books.md`. Pushing a change to this file rebuilds the site.

## `news_overrides.json`

The News section fills itself. Use this file to correct it, keyed by the item's link:

```json
{
  "overrides": {
    "https://www.cidrap.umn.edu/...": {"ref": "Highest for this week since 2019", "pin": true},
    "https://example.org/irrelevant": {"hide": true}
  }
}
```

## `stories/<name>.md`: Is this normal?

One file per write-up. The file name is the address: `stories/us-measles-2026.md` is `/normal/us-measles-2026/`,
so don't rename it once it's shared.

```
title: Measles in the US
date: 2026-12-22
disease: measles
place: Ohio, Utah
answer: Not since 1991
order: 1
draft: yes
source: CDC NNDSS
average: yes
chart_note: Reported cases by year. 2026 is through Dec 12.
bluesky: https://bsky.app/profile/endemicity.org/post/...
---
The write-up. A blank line starts a new paragraph.

## Chart
2024: 285
2025: 2289
2026: 7496*

## Updates
2027-01-05: The year closed at ...
```

The newest three lead In the news on the home page; with none published, the weekly note shows there instead. `order`
sorts write-ups with the same date.

Only `title`, `date` and `answer` are required. `draft: yes` keeps it off the live site (`make site` still shows it);
delete the line to publish. `disease` is the name in the disease page's address and lists the write-up there. `place`
pulls in kept news from that place. Six or more years draw as columns, anything else as labeled bars, and `*` marks the
one the write-up is about. `average: yes` adds a dashed line at the average of the unmarked years, on column charts. The numbers never update themselves; add a dated line under `## Updates` instead.
