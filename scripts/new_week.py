"""Prints a short summary when data/processed/baseline.json has moved to a newer CDC week than the given earlier
copy, and nothing when it hasn't. The Update data workflow posts it as an issue comment, which GitHub emails.

    python scripts/new_week.py old-baseline.json data/processed/baseline.json
"""
import json
import sys


def week(d: dict) -> tuple[int, int]:
    return d["current"]["year"], d["current"]["week"]


def summary(old: dict, new: dict, url: str = "https://endemicity.org") -> str:
    if week(new) <= week(old):
        return ""
    cur, h = new["current"], new["headline"]
    lines = [f"MMWR week {cur['week']}, {cur['year']} (ending {cur['week_ending']}) is out.", "",
             f"- {h['above']} of {h['total']} diseases above baseline, {h['below']} below"]
    before = {w["id"]: w for w in old.get("watchlist", [])}
    m = next((w for w in new.get("watchlist", []) if w["id"] == "measles"), None)
    if m:
        line = f"- Measles: {m['ytd'] or 0:,} this year"
        if "measles" in before and week(old)[0] == cur["year"]:
            line += f", {(m['ytd'] or 0) - (before['measles']['ytd'] or 0):+,} since the last update"
        lines.append(line)
    return "\n".join([*lines, "", f"{url}/baseline/"])


if __name__ == "__main__":
    old, new = (json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3])
    print(summary(old, new))
