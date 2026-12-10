# Endemicity · endemicity.org

Weekly US infectious disease surveillance, comparing each disease to its own recent history. The weekly report is called Baseline.

The site is static: a Python pipeline turns CDC data and your hand-written content into JSON files, and a plain HTML/CSS/JS page renders them. There is no server, database or framework to maintain.

```
CDC NNDSS (data.cdc.gov) ──┐
WHO / CDC / ECDC / CIDRAP ─┤──► pipeline/ ──► data/processed/*.json ──► site/ ──► GitHub Pages ──► endemicity.org
content/ (you write) ──────┘                   (committed)              (built)
```

## Run it locally

Requires Python 3.11 or newer.

```bash
make setup     # install matplotlib, defusedxml, pyarrow, pytest
make fonts     # download the fonts once (Familjen Grotesk, Fragment Mono, Libre Caslon Text; SIL Open Font License)
make sample    # build the site from synthetic data, to look at the layout
make serve     # open http://127.0.0.1:8000
```

With real data:

```bash
make data      # pull CDC NNDSS, respiratory sources and news, rebuild content
make site      # build site/ from data/processed
make serve
```

No `make` (e.g. Windows)? Use the commands directly: `python -m pipeline baseline`, `python -m pipeline news`, `python -m pipeline content`, `python -m pipeline site`, `python scripts/serve.py`.

`make sample` writes to `data/sample/` and shows a yellow "Sample data" banner, so synthetic numbers never end up in the real files.

## Your weekly routine

Everything you edit is in `content/` (format notes in [content/README.md](content/README.md)):

| File | What it is |
|---|---|
| `content/note.md` | This week's note, in your words |
| `content/news_overrides.json` | Hide, pin, or add a reference point to a news item (keyed by its link) |

Commit and push. Once deployment is on, GitHub rebuilds the site by itself.

## What runs automatically

| Workflow | When | What |
|---|---|---|
| `update-data.yml` | daily, and when `content/` changes | CDC NNDSS (commits only when CDC publishes a new week), forecasts, Rt, wastewater, content |
| `update_news.yml` | every 6 hours (midnight, 6 am, noon, 6 pm Eastern in winter) | news ingestion, dedup and ranking; commits only when the ranked list changes |
| `deploy.yml` | after each data update, or when code changes | builds and publishes the site. **Off** until you set `DEPLOY_ENABLED` |
| `ci.yml` | every push and pull request | tests + sample build |

Each newly published CDC week is archived as first published in `data/raw/nndss/`, in case CDC revises or withdraws the dataset.

Every forecast the site shows (our flu model and the FluSight, COVID and RSV hub ensembles) is saved to `data/raw/forecasts/<source>/<reference date>.json`, so forecasts can be scored against what was later reported. A refit for the same reference date is kept as another run in that file.

## Configuration

- `config/baseline.json`: the diseases (by their exact NNDSS label), groups, the Rare in the US watchlist, baseline years and thresholds. To swap a disease, change its `labels.default`; the exact label strings are in the dataset's `label` column.
- `config/news.json`: news sources by tier, pathogen and place dictionaries, scoring weights, windows.
- `config/site.json`: title, tagline, links, trackers, newsletter form, analytics, security contact.

## Layout

```
config/        settings you edit
content/       writing you edit each week
pipeline/      Python: nndss.py (CDC), baseline_stats.py (Figure 1 math), news.py, feeds.py, resp.py,
               content.py (weekly note), og_image.py, build_site.py
web/           page templates, CSS, JS
data/processed JSON the site reads (committed; updated by Actions)
data/raw/      weekly CDC archive
scripts/       serve.py (local preview), get_fonts.py
tests/         pytest
docs/          DEPLOY.md: going live on endemicity.org
```

## Going live

See [docs/DEPLOY.md](docs/DEPLOY.md). In short: point endemicity.org at GitHub Pages, set `DEPLOY_ENABLED=true`, add security headers at Cloudflare.

## Security

See [SECURITY.md](SECURITY.md).
