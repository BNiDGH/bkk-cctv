#!/usr/bin/env python3
"""Read-only audit of CCTV project data assumptions.

Run from the repository root:
    python scripts/analyze_assumptions.py
Optional inputs are discovered under data/, cctv_images/, api/, and the repo root.
No files are written.
"""
from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def id_set(rows: list[dict], key: str = "camera_id") -> set[str]:
    return {str(r.get(key, "")).strip() for r in rows if str(r.get(key, "")).strip()}


def report(title: str, value) -> None:
    print(f"\n## {title}")
    if isinstance(value, (dict, list)):
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    else:
        print(value)


def point_in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    for i, (x1, y1) in enumerate(ring):
        x2, y2 = ring[(i + 1) % len(ring)]
        # Treat points on an edge as inside, within a small coordinate tolerance.
        cross = (lon - x1) * (y2 - y1) - (lat - y1) * (x2 - x1)
        if abs(cross) < 1e-10 and min(x1, x2)-1e-10 <= lon <= max(x1, x2)+1e-10 and min(y1, y2)-1e-10 <= lat <= max(y1, y2)+1e-10:
            return True
        if (y1 > lat) != (y2 > lat):
            x_cross = (x2 - x1) * (lat - y1) / (y2 - y1) + x1
            if lon < x_cross:
                inside = not inside
    return inside


def point_in_polygon(lon: float, lat: float, rings: list[list[list[float]]]) -> bool:
    return bool(rings) and point_in_ring(lon, lat, rings[0]) and not any(point_in_ring(lon, lat, hole) for hole in rings[1:])


def point_in_geometry(lon: float, lat: float, geometry: dict) -> bool:
    kind, coords = geometry.get("type"), geometry.get("coordinates", [])
    if kind == "Polygon":
        return point_in_polygon(lon, lat, coords)
    if kind == "MultiPolygon":
        return any(point_in_polygon(lon, lat, polygon) for polygon in coords)
    return False


def load_manifest_ids() -> tuple[set[str] | None, str | None, list[dict] | None]:
    candidates = [ROOT / "data/bronze/manifest.csv", ROOT / "api/manifest.csv", ROOT / "manifest.csv"]
    for p in candidates:
        if p.exists():
            rows = read_csv(p)
            return id_set(rows), str(p.relative_to(ROOT)), rows
    parquet_candidates = [ROOT / "data/bronze/manifest.parquet", ROOT / "data/silver/counts.parquet"]
    for p in parquet_candidates:
        if p.exists():
            try:
                import pandas as pd
                frame = pd.read_parquet(p, columns=["camera_id"])
                return set(frame.camera_id.dropna().astype(str).str.strip()), str(p.relative_to(ROOT)), None
            except Exception as e:
                return None, f"{p.relative_to(ROOT)} (could not read: {e})", None
    images = ROOT / "cctv_images"
    if images.exists():
        return {p.name.strip() for p in images.iterdir() if p.is_dir()}, "cctv_images/ directory names", None
    return None, None, None


def main() -> None:
    coords_path, pop_path = API / "camera_coordinates.csv", API / "population.csv"
    coords = read_csv(coords_path) if coords_path.exists() else []
    population = read_csv(pop_path) if pop_path.exists() else []
    coord_ids = id_set(coords)
    duplicate_camera_ids = {k: n for k, n in Counter(r.get("camera_id", "").strip() for r in coords).items() if k and n > 1}

    report("Inputs", {
        "camera_coordinates": {"path": str(coords_path.relative_to(ROOT)), "rows": len(coords), "unique_camera_ids": len(coord_ids)},
        "population": {"path": str(pop_path.relative_to(ROOT)), "rows": len(population)},
        "data_directory_present": (ROOT / "data").exists(),
        "camera_image_directory_present": (ROOT / "cctv_images").exists(),
    })

    if coords:
        bad_coords = []
        for r in coords:
            try:
                lat, lon = float(r["latitude"]), float(r["longitude"])
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    bad_coords.append(r.get("camera_id"))
            except (KeyError, ValueError):
                bad_coords.append(r.get("camera_id"))
        duplicate_points = Counter((r.get("latitude", ""), r.get("longitude", "")) for r in coords)
        report("Camera coordinate checks", {
            "duplicate_camera_ids": duplicate_camera_ids,
            "invalid_or_missing_coordinates": bad_coords,
            "duplicate_coordinate_pairs": [list(k) for k, n in duplicate_points.items() if n > 1],
            "claim": "These checks establish file consistency, not that camera IDs match the image folders/manifest or that coordinates are current/correct.",
        })

    if population:
        years = sorted({r.get("year", "") for r in population})
        district_year = Counter((r.get("district", "").strip(), r.get("year", "").strip()) for r in population)
        try:
            total_pop = sum(int(float(r["population"])) for r in population)
            male = sum(int(float(r["male"])) for r in population)
            female = sum(int(float(r["female"])) for r in population)
        except (KeyError, ValueError):
            total_pop = male = female = None
        report("Population checks", {
            "rows": len(population), "unique_districts": len({r.get("district", "").strip() for r in population}),
            "years": years, "duplicate_district_year_keys": [k for k, n in district_year.items() if n > 1],
            "population_sum": total_pop, "male_sum": male, "female_sum": female,
            "scope_values": sorted({r.get("population_scope", "") for r in population}),
            "claim": "Population records are keyed by district and year. A camera_id join is invalid.",
        })

    manifest_ids, manifest_source, manifest_rows = load_manifest_ids()
    if manifest_ids is None:
        report("Camera ID join check", {
            "status": "NOT CHECKABLE", "reason": "No manifest CSV/Parquet, counts Parquet, or cctv_images folder found.",
            "coordinate_inventory_ids": len(coord_ids),
            "next_input": "Provide the image manifest or image folders, then compare exact camera_id values before joining.",
        })
    else:
        matched, coords_only, image_only = coord_ids & manifest_ids, coord_ids - manifest_ids, manifest_ids - coord_ids
        report("Camera ID join check", {
            "manifest_source": manifest_source, "coordinate_ids": len(coord_ids), "image_side_ids": len(manifest_ids),
            "exact_matches": len(matched), "coordinate_ids_without_image_match": sorted(coords_only),
            "image_ids_without_coordinate_match": sorted(image_only),
            "join_key": "Exact trimmed camera_id strings; no digit extraction or fuzzy matching.",
        })

    boundaries = next((p for p in [API / "additional_data/districts.geojson", API / "districts.geojson", ROOT / "additional_data/districts.geojson"] if p.exists()), None)
    if not coords or not population:
        report("Camera-to-district population check", {"status": "NOT CHECKABLE", "reason": "Camera coordinates or population file missing."})
    elif not boundaries:
        report("Camera-to-district population check", {
            "status": "NOT CHECKABLE", "reason": "No district-boundary GeoJSON found.",
            "population_districts": len({r.get("district", "").strip() for r in population}),
            "next_input": "Obtain/verify district polygons, spatially assign each camera point, audit unmatched/boundary points and names, then join on district + year.",
        })
    else:
        geo = json.loads(boundaries.read_text(encoding="utf-8-sig"))
        features = geo.get("features", [])
        assignments, unmatched = [], []
        for c in coords:
            try:
                lat, lon = float(c["latitude"]), float(c["longitude"])
            except (KeyError, ValueError):
                unmatched.append(c.get("camera_id")); continue
            hits = []
            for feature in features:
                props = feature.get("properties", {})
                name = next((props[k] for k in ("Adm2Name", "district", "DISTRICT", "name") if props.get(k)), None)
                if name and point_in_geometry(lon, lat, feature.get("geometry") or {}):
                    hits.append(str(name).strip())
            if len(hits) == 1:
                assignments.append((c.get("camera_id"), hits[0]))
            else:
                unmatched.append({"camera_id": c.get("camera_id"), "boundary_hits": hits})
        population_names = {r.get("district", "").strip() for r in population}
        assigned_names = {d for _, d in assignments}
        report("Camera-to-district population check", {
            "boundary_source": str(boundaries.relative_to(ROOT)), "boundary_features": len(features),
            "camera_points_assigned_once": len(assignments), "unmatched_or_multiple_hits": unmatched,
            "boundary_names_without_exact_population_name": sorted(assigned_names - population_names),
            "population_districts_without_camera": sorted(population_names - assigned_names),
            "join_rule": "Only after review: spatial camera assignment, then district name + year. This simple point-in-polygon check should be reviewed for CRS, boundary and naming differences.",
        })

    # Inspect existing optional processed data without requiring it.
    for rel in ("data/bronze/manifest.parquet", "data/silver/counts.parquet", "data/gold/camera_hour.parquet", "data/gold/hotspot.parquet"):
        p = ROOT / rel
        if p.exists():
            try:
                import pandas as pd
                df = pd.read_parquet(p)
                report(f"Available artifact: {rel}", {"rows": len(df), "columns": list(df.columns)})
                if "ts_source" in df.columns:
                    report("Timestamp provenance", df.ts_source.fillna("missing").value_counts().to_dict())
                if {"camera_id", "n_vehicles"} <= set(df.columns):
                    report("Snapshot count diagnostics", {
                        "rows_are_image_or_camera_observations": True,
                        "n_vehicles_summary": df.n_vehicles.describe().to_dict(),
                        "warning": "Image detections are vehicles visible in snapshots, not passing flow per hour.",
                    })
            except Exception as e:
                report(f"Available artifact: {rel}", f"Present but could not be read: {e}")

    dashboard = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    report("Dashboard aggregation audit", {
        "simple_mean_of_camera_hour_vpf": "df.groupby(camera_id).mean(vehicles_per_frame); each camera-hour gets equal weight despite different frame counts.",
        "overall_peak_hour": "sum(vehicles) by hour_of_day; this is sensitive to cameras reporting and frames sampled per hour.",
        "whole_period_summary": "hotspot summary reads the precomputed full-period file and does not use the dashboard date/hour filters.",
        "top_n_map_behavior": "Top N is applied to table and heatmap; map uses all aggregated cameras.",
        "source_lines": {"aggregation": "dashboard.py:89-100", "peak": "dashboard.py:106-113", "summary": "dashboard.py:235-244", "top_n": "dashboard.py:181-184"},
        "angle_quality_comparability": "Cannot be established from these CSVs; camera views and image quality require image-level review or calibration metadata.",
        "dashboard_loaded": bool(dashboard),
    })

    report("Interpretation", [
        "Treat missing inputs as unverified, not as evidence that the assumption is true or false.",
        "Do not join population directly to camera_id. Use verified coordinate-to-district assignment and district + year.",
        "Compare temporal patterns within the same camera where possible; use coverage/frame counts and camera reporting as denominators or diagnostics.",
        "Snapshot vehicle detections support visible-vehicle counts per sampled frame, not vehicle passage rates.",
    ])


if __name__ == "__main__":
    main()
