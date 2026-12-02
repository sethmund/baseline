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
