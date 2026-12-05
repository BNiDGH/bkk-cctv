#!/usr/bin/env python3
"""แปลงผลจาก api/collect_*.py -> data/silver/api/* (ชั้น silver ที่ dashboard อ่าน)

    python api/build_silver_api.py
    python api/build_silver_api.py --out data/silver/api

อ่านถ้ามี (ไม่ย้าย/ไม่ลบไฟล์เดิม — เก็บ raw ไว้เป็นหลักฐาน)
  api/results/pm25_station_measurements.csv  -> data/silver/api/pm25_station_hour.parquet
  api/results/traffy_points.csv              -> data/silver/api/traffy_points.parquet
  additional_data/road_info.csv              -> data/silver/api/roads.parquet
  additional_data/poi.csv                    -> data/silver/api/poi.parquet
  additional_data/districts.geojson          -> data/silver/api/districts.geojson
  api/results/public_transport_stops.csv     -> data/silver/api/transit_stops.parquet

รูปแบบ silver (คอลัมน์เดียวกับที่ dashboard ใช้)
  pm25_station_hour : location_id, station, hour, pm25, lat, lon   (เฉลี่ยหลาย sensor ต่อชั่วโมง)
  traffy_points     : ticket_id, type, state, ts, lat, lon, address, district
  roads             : camera_id, road_name, highway, geometry_json (คง JSON ไว้ให้อ่านง่าย)
  poi / transit     : คงคอลัมน์เดิมของ collector (dashboard อ่านชื่อเดิม)
  districts.geojson : คัดลอกทั้งไฟล์ (1 เขตมีได้หลาย polygon)

รันซ้ำได้ตลอด — ไฟล์ที่ไม่มีต้นทางจะถูกข้าม (ไม่ลบของเดิม)
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent            # api/
PROJECT = ROOT.parent
RESULTS = ROOT / "results"
EXTRA = PROJECT / "additional_data"
SILVER = PROJECT / "data/silver/api"


def local_time(values) -> pd.Series:
    """แปลงคอลัมน์เวลาเป็นเวลาไทยแบบ naive

    ใช้ utc=True เพื่อรองรับไฟล์ที่ผสม tz (+07:00 กับ Z) ซึ่ง pandas จะ raise
    "ValueError: Mixed timezones" — ค่า naive จะถูกตีความเป็น UTC แล้วแปลงเป็นเวลาไทย
    """
    ts = pd.to_datetime(values, errors="coerce", utc=True)
    return ts.dt.tz_convert("Asia/Bangkok").dt.tz_localize(None)


def write_pm25(src: Path, out: Path) -> int:
    df = pd.read_csv(src, encoding="utf-8-sig", low_memory=False)
    lower = {str(c).strip().lower(): c for c in df.columns}
    value_col = lower.get("value")
    time_col = lower.get("ts_local") or lower.get("datetime")
    if value_col is None or time_col is None:
        raise ValueError("ต้องมีคอลัมน์ value + datetime/ts_local")

    frame = pd.DataFrame(
        {
            "location_id": df[lower["location_id"]].astype(str) if "location_id" in lower else "",
            "station": df[lower["location"]].astype(str) if "location" in lower else "",
            "hour": local_time(df[time_col]).dt.floor("h"),
            "pm25": pd.to_numeric(df[value_col], errors="coerce"),
        }
    )
    lat_col = next((lower[c] for c in ("lat", "latitude") if c in lower), None)
    lon_col = next((lower[c] for c in ("lon", "longitude") if c in lower), None)
    frame["lat"] = pd.to_numeric(df[lat_col], errors="coerce") if lat_col else float("nan")
    frame["lon"] = pd.to_numeric(df[lon_col], errors="coerce") if lon_col else float("nan")

    catalog = ROOT / "pm25_station_catalog.csv"
    if catalog.exists():
        cat = pd.read_csv(catalog, dtype={"location_id": str}, encoding="utf-8-sig")
        if {"location_id", "station_name"} <= set(cat.columns):
            names = dict(zip(cat["location_id"].astype(str), cat["station_name"]))
            frame["station"] = frame["location_id"].map(names).fillna(frame["station"])

    frame = frame.dropna(subset=["hour", "pm25"])
    frame = frame.groupby(["location_id", "hour"], as_index=False).agg(
        station=("station", "first"),
        pm25=("pm25", "mean"),
        lat=("lat", "mean"),
        lon=("lon", "mean"),
    )
    frame = frame[["location_id", "station", "hour", "pm25", "lat", "lon"]]
    frame.to_parquet(out, index=False)
    return len(frame)


def write_traffy(src: Path, out: Path) -> int:
    df = pd.read_csv(src, encoding="utf-8-sig", low_memory=False)
    lower = {str(c).strip().lower(): c for c in df.columns}

    lat_col = next((lower[c] for c in ("lat", "latitude") if c in lower), None)
    lon_col = next((lower[c] for c in ("lon", "longitude", "lng") if c in lower), None)
    if lat_col and lon_col:
        lon = pd.to_numeric(df[lon_col], errors="coerce")
        lat = pd.to_numeric(df[lat_col], errors="coerce")
    elif "coords" in lower:
        parts = df[lower["coords"]].astype(str).str.split(",", expand=True)
        lon = pd.to_numeric(parts[0], errors="coerce")
        lat = pd.to_numeric(parts[1], errors="coerce") if 1 in parts else float("nan")
    else:
        lon = lat = pd.Series([float("nan")] * len(df), index=df.index)

    frame = pd.DataFrame(
        {
            "ticket_id": df[lower["ticket_id"]].astype(str) if "ticket_id" in lower else "",
            "type": df[lower["type"]] if "type" in lower else "",
            "state": df[lower["state"]] if "state" in lower else "",
            "ts": local_time(df[lower["timestamp"]]) if "timestamp" in lower else pd.NaT,
            "lat": lat,
            "lon": lon,
            "address": df[lower["address"]] if "address" in lower else "",
            "district": df[lower["district"]] if "district" in lower else "",
        }
    )
    frame = frame.dropna(subset=["lat", "lon"])
    frame.to_parquet(out, index=False)
    return len(frame)


def write_roads(src: Path, out: Path) -> int:
    df = pd.read_csv(src, encoding="utf-8-sig", low_memory=False)
    keep = [
        c for c in ("camera_id", "road_name", "road_name_en", "highway", "lanes",
                    "oneway", "maxspeed", "geometry_json")
        if c in df.columns
    ]
    if "geometry_json" not in keep:
        raise ValueError("ต้องมีคอลัมน์ geometry_json")
    df[keep].to_parquet(out, index=False)
    return len(df)


def write_poi(src: Path, out: Path) -> int:
    df = pd.read_csv(src, encoding="utf-8-sig", low_memory=False)
    keep = [
        c for c in ("camera_id", "poi_category", "name", "name_en", "latitude", "longitude")
        if c in df.columns
    ]
    if not {"latitude", "longitude"} <= set(keep):
        raise ValueError("ต้องมีคอลัมน์ latitude/longitude")
    df[keep].to_parquet(out, index=False)
    return len(df)


def write_transit(src: Path, out: Path) -> int:
    df = pd.read_csv(src, encoding="utf-8-sig", low_memory=False)
    keep = [
        c for c in ("stop_id", "stop_name", "stop_lat", "stop_lon",
                    "transport_modes", "feed_snapshot")
        if c in df.columns
    ]
    if not {"stop_lat", "stop_lon"} <= set(keep):
        raise ValueError("ต้องมีคอลัมน์ stop_lat/stop_lon")
    df[keep].to_parquet(out, index=False)
    return len(df)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="แปลงผลจาก api/collect_*.py เป็น data/silver/api/*")
    ap.add_argument("--out", type=Path, default=SILVER)
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--extra", type=Path, default=EXTRA)
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    jobs = [
        ("pm25_station_hour.parquet", write_pm25, [args.results / "pm25_station_measurements.csv"]),
        ("traffy_points.parquet", write_traffy, [args.results / "traffy_points.csv"]),
        ("roads.parquet", write_roads, [args.extra / "road_info.csv", args.results / "road_info.csv"]),
        ("poi.parquet", write_poi, [args.extra / "poi.csv", args.results / "poi.csv"]),
        ("transit_stops.parquet", write_transit,
         [args.results / "public_transport_stops.csv", args.extra / "public_transport_stops.csv"]),
    ]

    done, skipped, failed = 0, 0, 0
    for name, fn, candidates in jobs:
        src = next((p for p in candidates if p.exists()), None)
        if src is None:
            print(f"  – {name:26s} ไม่มีต้นทาง (ข้าม)")
            skipped += 1
            continue
        try:
            rows = fn(src, args.out / name)
        except Exception as exc:
            print(f"  ✗ {name:26s} {src} -> {exc}")
            failed += 1
            continue
        print(f"  ✓ {name:26s} {rows:>7,} แถว  <- {src}")
        done += 1

    geo = next((p for p in (args.extra / "districts.geojson", args.results / "districts.geojson")
                if p.exists()), None)
    if geo is None:
        print(f"  – {'districts.geojson':26s} ไม่มีต้นทาง (ข้าม)")
        skipped += 1
    else:
        shutil.copyfile(geo, args.out / "districts.geojson")
        print(f"  ✓ {'districts.geojson':26s} {'':>7}       <- {geo}")
        done += 1

    print()
    print(f"เสร็จ: {done} ไฟล์ · ข้าม {skipped} · ล้มเหลว {failed} -> {args.out}")
    if not done:
        print("ยังไม่มีไฟล์จาก collector — รันก่อน เช่น python api/collect_pm25.py")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
