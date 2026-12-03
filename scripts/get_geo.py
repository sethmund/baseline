"""Download US county shapes (us-atlas 3.0.1, Census cartographic boundaries) into web/assets/geo/.

The Advanced page uses them to zoom a state into its counties. Self-hosted, like the fonts, so visitors'
browsers only ever talk to this site. Without the file the maps still work at state level.
Run once:  python scripts/get_geo.py
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

URL = "https://cdn.jsdelivr.net/npm/us-atlas@3.0.1/counties-10m.json"
OUT = Path(__file__).resolve().parent.parent / "web" / "assets" / "geo" / "counties-10m.json"


def main() -> None:
    with urllib.request.urlopen(URL, timeout=60) as r:  # noqa: S310  fixed https URL
        data = r.read()
    topo = json.loads(data)
    counties = topo["objects"]["counties"]["geometries"]
    if topo.get("type") != "Topology" or len(counties) < 3000 or "transform" not in topo:
        raise ValueError("unexpected file: not the us-atlas county topology")
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data) // 1024} KB, {len(counties)} counties)")


if __name__ == "__main__":
    main()
