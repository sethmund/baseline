"""Command line: python -m pipeline <command>

  baseline   fetch CDC NNDSS data and rebuild the baseline JSON
  news       fetch, dedupe and rank infectious disease news (the News section)
  resp       forecast hub ensembles, CFA Rt, NWSS wastewater (Forecasts page)
  flu        state flu forecast model (Forecasts page; about 2 minutes)
  content    rebuild note and papers from content/
  site       build site/ for local preview      (--prod for the real domain)
  sample     build synthetic data in data/sample/ for layout work
  email      save the Monday email as a draft in Kit   (--dry-run writes site/email-preview.html)
  bluesky    post whatever is due to Bluesky          (--dry-run prints the posts)
  all        baseline + resp + flu + news + content + site
"""
from __future__ import annotations

import argparse
import logging
import sys

from . import build_site, content, flu, news, nndss, recap, resp, sample, social
from .common import PROCESSED, SAMPLE


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["baseline", "news", "resp", "flu", "content", "site", "sample", "all", "email", "bluesky"])
    ap.add_argument("--prod", action="store_true", help="build for the production domain (analytics, CNAME)")
    ap.add_argument("--sample", action="store_true", help="build the site from data/sample instead of real data")
    ap.add_argument("--dry-run", action="store_true", help="email/bluesky: show the result without sending")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")

    if args.prod and args.sample:
        ap.error("--prod and --sample can't be combined")
    data_dir = SAMPLE / "processed" if args.sample else PROCESSED

    if args.command == "email":
        recap.run(dry_run=args.dry_run, data_dir=data_dir)
        return 0
    if args.command == "bluesky":
        social.run(dry_run=args.dry_run, data_dir=data_dir)
        return 0
    if args.command == "sample":
        sample.run()
        build_site.build(SAMPLE / "processed")
        return 0
    if args.command in ("baseline", "all"):
        nndss.run()
    if args.command in ("news", "all"):
        news.run()
    if args.command in ("resp", "all"):
        resp.run()
    if args.command in ("flu", "all"):
        flu.run()
    if args.command in ("content", "all"):
        content.run()
    if args.command in ("site", "all"):
        build_site.build(data_dir, prod=args.prod)
    return 0


if __name__ == "__main__":
    sys.exit(main())
