"""Albers USA projection (d3.geoAlbersUsa conventions) with an added Puerto Rico inset,
rendering state polygons to SVG path strings."""
from __future__ import annotations

import json
from math import cos, radians, sin, sqrt

K = 1070.0
TX, TY = 480.0, 250.0


def _conic(parallels, rotate, center, scale, translate):
    p0, p1 = radians(parallels[0]), radians(parallels[1])
    n = (sin(p0) + sin(p1)) / 2
    c = 1 + sin(p0) * (2 * n - sin(p0))
    r0 = sqrt(c) / n

    def raw(lon, lat):
        lam = radians(lon + rotate)
        r = sqrt(max(c - 2 * n * sin(radians(lat)), 0)) / n
        return r * sin(n * lam), r0 - r * cos(n * lam)

    cx, cy = raw(center[0] - rotate, center[1])  # center given in rotated frame

    def proj(lon, lat):
        x, y = raw(lon, lat)
        return translate[0] + scale * (x - cx), translate[1] - scale * (y - cy)
    return proj


LOWER48 = _conic((29.5, 45.5), 96, (-0.6, 38.7), K, (TX, TY))
ALASKA = _conic((55, 65), 154, (-2, 58.5), 0.35 * K, (TX - 0.307 * K, TY + 0.201 * K))
HAWAII = _conic((8, 18), 157, (-3, 19.9), K, (TX - 0.205 * K, TY + 0.212 * K))
PUERTO_RICO = _conic((8, 18), 66, (0, 18.2), 1.4 * K, (TX + 0.36 * K, TY + 0.235 * K))


def _projector(name):
    return {"Alaska": ALASKA, "Hawaii": HAWAII, "Puerto Rico": PUERTO_RICO}.get(name, LOWER48)


def _ring_path(ring, proj, min_d=0.6):
    pts, last = [], None
    for lon, lat in ring:
        if lon > 0 and proj is ALASKA:   # Aleutians across the antimeridian
            lon -= 360
        x, y = proj(lon, lat)
        if last is None or abs(x - last[0]) + abs(y - last[1]) >= min_d:
            pts.append((x, y)); last = (x, y)
    if len(pts) < 3:
        return ""
    return "M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z"


def state_paths(geojson_path) -> dict[str, str]:
    g = json.load(open(geojson_path))
    out = {}
    for f in g["features"]:
        name = f["properties"]["name"]
        proj = _projector(name)
        geom = f["geometry"]
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        d = "".join(_ring_path(r, proj) for poly in polys for r in poly)
        out[name] = d
    return out
