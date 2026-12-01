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
newest 6; `papers.html` lists them all. Pushing a change to this file rebuilds the site.

## `emerging/`: Off the chart

`emerging/events.json` lists tracked events. Each event has a CSV of cumulative counts named after its `id`.

```json
{
  "growth_threshold": 0.2,
  "events": [
    {
      "id": "ebola-drc-2026",
      "pathogen": "Ebola (Bundibugyo)",
      "place": "DRC and Uganda",
      "scope": "international",
      "declared": "2026-05-15",
      "active": true,
      "ended": "",
      "what_it_means": "CDC rates the risk to the US public as low.",
      "source_name": "WHO DON",
      "source_url": "https://www.who.int/emergencies/disease-outbreak-news"
    }
  ]
}
```

`emerging/ebola-drc-2026.csv`, one row per situation report, cumulative numbers:

```
date,cum_cases,cum_deaths,source_url
2026-05-15,12,4,https://...
2026-05-19,31,9,https://...
```

The pipeline turns cumulative counts into weekly new cases, then labels the event Growing, Holding or Slowing by comparing the last two weeks to the two before (the threshold is `growth_threshold`, 20% by default). Set `"active": false` and fill `ended` when an event is declared over; it moves to the "Recently ended" line for 60 days.

## `signals_overrides.json`

The signals feed is automatic. Use this file to correct it, keyed by the item's link:

```json
{
  "overrides": {
    "https://www.cidrap.umn.edu/...": {"ref": "Highest for this week since 2019", "pin": true},
    "https://example.org/irrelevant": {"hide": true}
  }
}
```
