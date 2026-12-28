#!/usr/bin/env python3
"""Build geojson10m/, geojson50m/, geojson110m/ from Natural Earth on a server.

Intended to run inside GitHub Actions (no local internet needed): the runner
downloads the layers from raw.githubusercontent.com, renames .json ->
.geojson, generates the simplified 50m/110m road layers, and copies the
shared map assets (map.html, leaflet.js, serve_map.py) into each folder.
"""

from __future__ import annotations

import json
import shutil
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
UPSTREAM = "https://raw.githubusercontent.com/martynafford/natural-earth-geojson/master"
USER_AGENT = "offline-diary-map-builder/1.0"

# (remote path relative to UPSTREAM, local file name inside the scale folder)
LAYERS = {
    "10m": {
        "cultural/ne_10m_admin_0_countries.json": "ne_10m_admin_0_countries.geojson",
        "cultural/ne_10m_admin_1_states_provinces.json": "ne_10m_admin_1_states_provinces.geojson",
        "cultural/ne_10m_ports.json": "ne_10m_ports.json",
        "cultural/ne_10m_railroads.json": "ne_10m_railroads.json",
        "cultural/ne_10m_roads.json": "ne_10m_roads.json",
        "physical/ne_10m_bathymetry_L_0.json": "ne_10m_bathymetry_L_0.geojson",
        "physical/ne_10m_coastline.json": "ne_10m_coastline.json",
        "physical/ne_10m_geography_regions_elevation_points.json": "ne_10m_geography_regions_elevation_points.geojson",
        "physical/ne_10m_geography_regions_polys.json": "ne_10m_geography_regions_polygons.geojson",
        "physical/ne_10m_lakes.json": "ne_10m_lakes.geojson",
        "physical/ne_10m_reefs.json": "ne_10m_reefs.json",
        "physical/ne_10m_rivers_lake_centerlines.json": "ne_10m_rivers_lake_centerlines.geojson",
    },
    "50m": {
        "cultural/ne_50m_admin_0_countries.json": "ne_50m_admin_0_countries.geojson",
        "cultural/ne_50m_admin_1_states_provinces.json": "ne_50m_admin_1_states_provinces.geojson",
        "physical/ne_50m_geography_regions_elevation_points.json": "ne_50m_geography_regions_elevation_points.geojson",
        "physical/ne_50m_geography_regions_polys.json": "ne_50m_geography_regions_polygons.geojson",
        "physical/ne_50m_lakes.json": "ne_50m_lakes.geojson",
        "physical/ne_50m_rivers_lake_centerlines.json": "ne_50m_rivers_lake_centerlines.geojson",
    },
    "110m": {
        "cultural/ne_110m_admin_0_countries.json": "ne_110m_admin_0_countries.geojson",
        "cultural/ne_110m_admin_1_states_provinces.json": "ne_110m_admin_1_states_provinces.geojson",
        "physical/ne_110m_geography_regions_elevation_points.json": "ne_110m_geography_regions_elevation_points.geojson",
        "physical/ne_110m_geography_regions_polys.json": "ne_110m_geography_regions_polygons.geojson",
        "physical/ne_110m_lakes.json": "ne_110m_lakes.geojson",
        "physical/ne_110m_rivers_lake_centerlines.json": "ne_110m_rivers_lake_centerlines.geojson",
    },
}

# Road simplification mirrors download_natural_earth_geojson.py
ROADS = {
    "50m": "ne_50m_roads.geojson",
    "110m": "ne_110m_roads.geojson",
}
ROAD_TOLERANCE = {"50m": 0.04, "110m": 0.08}


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def download_layer(scale: str, remote: str, name: str) -> None:
    target = BASE / f"geojson{scale}" / name
    if target.exists() and target.stat().st_size > 0:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    data = fetch(f"{UPSTREAM}/{scale}/{remote}")
    if not data:
        raise RuntimeError(f"empty download: {scale}/{remote}")
    json.loads(data)  # validate
    target.write_bytes(data)
    print(f"[ok] geojson{scale}/{name} ({len(data)/1e6:.1f} MB)")


def _perp(point, start, end):
    if start[0] == end[0] and start[1] == end[1]:
        return ((point[0] - start[0]) ** 2 + (point[1] - start[1]) ** 2) ** 0.5
    num = abs(
        (end[1] - start[1]) * point[0]
        - (end[0] - start[0]) * point[1]
        + end[0] * start[1]
        - end[1] * start[0]
    )
    den = ((end[1] - start[1]) ** 2 + (end[0] - start[0]) ** 2) ** 0.5
    return num / den


def _rdp(points, tol):
    if len(points) <= 2:
        return [list(p) for p in points]
    maxd, idx = -1.0, 0
    s, e = points[0], points[-1]
    for i in range(1, len(points) - 1):
        d = _perp(points[i], s, e)
        if d > maxd:
            maxd, idx = d, i
    if maxd > tol:
        left = _rdp(points[: idx + 1], tol)
        right = _rdp(points[idx:], tol)
        return left[:-1] + right
    return [list(s), list(e)]


def _simplify_line(points, tol):
    if len(points) < 2:
        return [list(p) for p in points]
    simplified = _rdp(points, tol)
    if len(simplified) < 2:
        return [list(points[0]), list(points[-1])]
    return simplified


def _simplify_ring(points, tol):
    if len(points) < 4:
        return [list(p) for p in points]
    closed = points[0] == points[-1]
    working = points[:-1] if closed else points
    simplified = _rdp(working, tol)
    if len(simplified) < 3:
        simplified = [list(p) for p in working[:3]]
    if simplified[0] != simplified[-1]:
        simplified.append(list(simplified[0]))
    return simplified


def _simplify_geometry(geometry, tol):
    if not isinstance(geometry, dict):
        return geometry
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if gtype == "LineString" and isinstance(coords, list):
        return {"type": gtype, "coordinates": _simplify_line(coords, tol)}
    if gtype == "MultiLineString" and isinstance(coords, list):
        return {
            "type": gtype,
            "coordinates": [
                _simplify_line(part, tol) for part in coords if isinstance(part, list) and len(part) >= 2
            ],
        }
    if gtype == "Polygon" and isinstance(coords, list):
        return {
            "type": gtype,
            "coordinates": [
                _simplify_ring(ring, tol) for ring in coords if isinstance(ring, list) and len(ring) >= 4
            ],
        }
    if gtype == "MultiPolygon" and isinstance(coords, list):
        polys = []
        for polygon in coords:
            if not isinstance(polygon, list):
                continue
            rings = [
                _simplify_ring(ring, tol) for ring in polygon if isinstance(ring, list) and len(ring) >= 4
            ]
            polys.append(rings)
        return {"type": gtype, "coordinates": polys}
    if gtype == "GeometryCollection":
        geoms = geometry.get("geometries")
        if isinstance(geoms, list):
            return {"type": gtype, "geometries": [_simplify_geometry(g, tol) for g in geoms]}
    return geometry


def generate_simplified_roads() -> None:
    source = None
    for candidate in (BASE / "geojson10m/ne_10m_roads.json", BASE / "ne_10m_roads.json"):
        if candidate.exists():
            source = candidate
            break
    if source is None:
        raise RuntimeError("ne_10m_roads.json missing; cannot generate simplified roads")

    payload = json.loads(source.read_text(encoding="utf-8"))
    if payload.get("type") != "FeatureCollection":
        raise RuntimeError("unexpected road source format")

    for scale, name in ROADS.items():
        target = BASE / f"geojson{scale}" / name
        if target.exists() and target.stat().st_size > 0:
            continue
        tol = ROAD_TOLERANCE[scale]
        features = []
        for feature in payload.get("features", []):
            if not isinstance(feature, dict):
                continue
            new_feature = dict(feature)
            new_feature["geometry"] = _simplify_geometry(feature.get("geometry"), tol)
            features.append(new_feature)
        out = dict(payload)
        out["features"] = features
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
        print(f"[gen] geojson{scale}/{name} (tol={tol})")


def copy_map_assets() -> None:
    """Each scale folder gets its own map.html, leaflet.js, serve_map.py."""
    serve_src = BASE / "geojson10m/serve_map.py"
    for scale in ("10m", "50m", "110m"):
        folder = BASE / f"geojson{scale}"
        folder.mkdir(parents=True, exist_ok=True)
        for asset in ("map.html", "leaflet.js", "serve_map.py"):
            dst = folder / asset
            if dst.exists():
                continue
            src = None
            if asset == "serve_map.py":
                src = serve_src
            elif (BASE / f"geojson{scale}").joinpath(asset).exists():
                src = BASE / f"geojson{scale}" / asset
            else:
                src = BASE / asset
            if src and src.exists() and src != dst:
                shutil.copy2(src, dst)
                print(f"[copy] geojson{scale}/{asset} <- {src.relative_to(BASE)}")


def main() -> int:
    copy_map_assets()
    for scale, layers in LAYERS.items():
        for remote, name in layers.items():
            download_layer(scale, remote, name)
    generate_simplified_roads()
    print("Geo data build complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())