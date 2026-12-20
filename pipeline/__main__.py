"""Command line: python -m pipeline <command>

  baseline   fetch CDC NNDSS data and rebuild the baseline JSON
  news       fetch, dedupe and rank infectious disease news (the News section)
  bluesky    post the next two unposted news stories to Bluesky (needs BSKY_HANDLE, BSKY_APP_PASSWORD)
  flupeds    pediatric flu deaths this season from CDC's weekly FluView report (flu Advanced page)
  deaths     deaths for the In focus cards: measles (CDC), COVID-19 and flu (NCHS), children with flu (FluView)
  dropped    list news stories turned away in the last 3 days and why: python -m pipeline dropped tuberculosis
  resp       forecast hub ensembles, CFA Rt, NWSS wastewater (Forecasts page)
  flu        state flu forecast model (Forecasts page; about 2 minutes)
  aphis      USDA APHIS H5N1 detections in wild birds (H5 section; --csv FILE to use a downloaded table)
  content    rebuild the weekly note from content/
  site       build site/ for local preview      (--prod for the real domain)
  sample     build synthetic data in data/sample/ for layout work
  all        baseline + resp + flu + aphis + news + content + site
"""
from __future__ import annotations

import argparse
import logging
import sys

from pathlib import Path

from . import aphis, bluesky, build_site, deaths, flu_peds, content, flu, news, nndss, resp, sample
from .common import PROCESSED, SAMPLE


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["baseline", "news", "bluesky", "dropped", "resp", "flu", "flupeds", "deaths", "aphis", "content", "site", "sample", "all"])
    ap.add_argument("term", nargs="?", default="", help="dropped: only stories whose headline, outlet or reason has this")
    ap.add_argument("--csv", type=Path, help="aphis: summarize this downloaded APHIS CSV instead of fetching it")
    ap.add_argument("--prod", action="store_true", help="build for the production domain (analytics, CNAME)")
    ap.add_argument("--sample", action="store_true", help="build the site from data/sample instead of real data")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")

    if args.prod and args.sample:
        ap.error("--prod and --sample can't be combined")
    data_dir = SAMPLE / "processed" if args.sample else PROCESSED

    if args.command == "sample":
        sample.run()
        build_site.build(SAMPLE / "processed")
        return 0
    if args.command in ("baseline", "all"):
        nndss.run()
    if args.command in ("news", "all"):
        news.run()
    if args.command == "dropped":
        news.show_dropped(args.term)
        return 0
    if args.command == "bluesky":
        bluesky.run()
        return 0
    if args.command in ("resp", "all"):
        resp.run()
    if args.command in ("flu", "all"):
        flu.run()
    if args.command in ("flupeds", "all"):
        flu_peds.run()
    if args.command in ("deaths", "all"):
        deaths.run()
    if args.command in ("aphis", "all"):
        aphis.run(csv_path=args.csv)
    if args.command in ("content", "all"):
        content.run()
    if args.command in ("site", "all"):
        build_site.build(data_dir, prod=args.prod)
    return 0


if __name__ == "__main__":
    sys.exit(main())
