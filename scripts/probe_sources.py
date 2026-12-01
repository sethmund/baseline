"""One-off: print the layout of upstream sources so the pipeline can be wired to them. Run in Actions."""
import csv
import io
import json
import os
import urllib.parse
import urllib.request

TOKEN = os.environ.get("GITHUB_TOKEN", "")


def get(url, gh=False):
    h = {"User-Agent": "phealthy-probe"}
    if gh and TOKEN:
        h["Authorization"] = f"Bearer {TOKEN}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
        return r.read()


def ls(repo, path):
    try:
        return json.loads(get(f"https://api.github.com/repos/{repo}/contents/{path}", gh=True))
    except Exception as e:
        print("  ERR", path, e)
        return []


for repo in ("cdcepi/FluSight-forecast-hub", "CDCgov/covid19-forecast-hub", "CDCgov/rsv-forecast-hub"):
    print("=" * 30, repo)
    td = ls(repo, "target-data")
    print("target-data:", [(f["name"], f.get("size")) for f in td])
    for f in td:
        if f["name"].endswith(".csv") and f.get("size", 0) < 40_000_000:
            txt = get(f["download_url"]).decode()
            lines = txt.splitlines()
            print("  ", f["name"], "| header:", lines[0], "| last:", lines[-1], "| n=", len(lines))
            rows = list(csv.DictReader(io.StringIO(txt)))
            for col in ("target", "location"):
                if rows and col in rows[0]:
                    print("    distinct", col, sorted({r[col] for r in rows})[:8])
    mo = ls(repo, "model-output")
    names = [f["name"] for f in mo]
    print("model-output dirs:", names)
    ens = [n for n in names if "ensemble" in n.lower()]
    for e in ens:
        files = sorted(f["name"] for f in ls(repo, f"model-output/{e}"))
        print("  ", e, files[-3:])
    if ens:
        e = [n for n in ens if n.endswith("-ensemble") or n.startswith(("FluSight", "CovidHub", "RSVHub"))] or ens
        files = sorted(ls(repo, f"model-output/{e[0]}"), key=lambda f: f["name"])
        if files:
            raw = get(files[-1]["download_url"])
            if files[-1]["name"].endswith(".csv"):
                lines = raw.decode().splitlines()
                print("  ensemble file", files[-1]["name"], "header:", lines[0], "| row:", lines[1])
                rows = list(csv.DictReader(io.StringIO(raw.decode())))
                print("    targets", sorted({r["target"] for r in rows}), "horizons", sorted({r["horizon"] for r in rows}))
                print("    output types", sorted({r["output_type"] for r in rows}),
                      sorted({r["output_type_id"] for r in rows if r["output_type"] == "quantile"})[:30])

print("=" * 30, "socrata catalog")
for q in ("Rt estimates", "epidemic trends", "RespVaxView", "vaccination coverage respiratory", "NSSP emergency department visits"):
    url = "https://api.us.socrata.com/api/catalog/v1?" + urllib.parse.urlencode({"domains": "data.cdc.gov", "q": q, "limit": 8})
    try:
        res = json.loads(get(url))["results"]
    except Exception as e:
        print(q, "ERR", e)
        continue
    print("--", q)
    for r in res:
        rs = r["resource"]
        print(f"   {rs['id']} | {rs['name']} | updated {rs.get('data_updated_at')} | cols {rs.get('columns_field_name', [])[:16]}")

print("=" * 30, "WVAL atcp-73re")
for q in ("$select=pathogen_target,site_wval_category,min(site_wval),max(site_wval),count(*)&$group=pathogen_target,site_wval_category",
          "$select=max(week_end),min(week_end)",
          "$select=state_territory,count(*)&$group=state_territory&$limit=80",
          "$limit=3&$order=week_end DESC"):
    url = "https://data.cdc.gov/resource/atcp-73re.json?" + q.replace(" ", "%20")
    try:
        print(json.dumps(json.loads(get(url)))[:3000])
    except Exception as e:
        print("ERR", q, e)
