"""Download the site's fonts (SIL Open Font License) into web/assets/fonts/.

The fonts are self-hosted so visitors' browsers never contact Google.
Run once:  python scripts/get_fonts.py
Without the files the site falls back to system fonts.
"""
from __future__ import annotations

import re
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "web" / "assets" / "fonts"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# file name -> (family, css2 axis spec)
FONTS = {
    "IBMPlexMono-Regular.woff2": ("IBM Plex Mono", "wght@400"),
    "IBMPlexMono-SemiBold.woff2": ("IBM Plex Mono", "wght@600"),
    "IBMPlexSansCondensed-Bold.woff2": ("IBM Plex Sans Condensed", "wght@700"),
    "SourceSerif4-Regular.woff2": ("Source Serif 4", "wght@400"),
    "SourceSerif4-SemiBold.woff2": ("Source Serif 4", "wght@600"),
    "SourceSerif4-Italic.woff2": ("Source Serif 4", "ital,wght@1,400"),
}


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
        return r.read()


def latin_woff2(css: str) -> str:
    blocks = re.findall(r"/\*\s*latin\s*\*/\s*@font-face\s*{([^}]*)}", css)
    if not blocks:
        raise ValueError("no latin block in Google Fonts CSS")
    m = re.search(r"url\((https://fonts\.gstatic\.com/[^)]+\.woff2)\)", blocks[0])
    if not m:
        raise ValueError("no woff2 url found")
    return m.group(1)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (family, axes) in FONTS.items():
        css_url = f"https://fonts.googleapis.com/css2?family={family.replace(' ', '+')}:{axes}&display=swap"
        url = latin_woff2(get(css_url).decode())
        (OUT / name).write_bytes(get(url))
        print("saved", name)


if __name__ == "__main__":
    main()
