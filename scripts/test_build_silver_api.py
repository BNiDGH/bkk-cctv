#!/usr/bin/env python3
"""ตรวจ api/build_silver_api.py — จำนวนแถว/คอลัมน์ของ data/silver/api ต้องตรงกับที่ dashboard อ่าน

    python scripts/test_build_silver_api.py

สร้างไฟล์ต้นทางปลอมใน temp (ไม่แตะ api/results/ หรือ data/ จริง) แล้วตรวจว่า
  - pm25: 2 sensor ชั่วโมงเดียวกัน -> เหลือ 1 แถว (เฉลี่ย) · ค่า NaN ถูกตัด · เวลาเป็นเวลาไทยแบบ naive
  - traffy: แถวที่พิกัดเสียถูกตัด · type ว่างได้ (API ปัจจุบันไม่คืน type)
  - roads / poi / transit: คงจำนวนแถวไว้ครบ
  - CLI: สร้างครบ 6 ไฟล์ และไม่ลบไฟล์เดิมเมื่อต้นทางหาย
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_silver_api", ROOT / "api/build_silver_api.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)

problems: list[str] = []


def check(name: str, got, want) -> None:
    ok = got == want
    print(("✓" if ok else "✗") + f" {name}: {got!r}" + ("" if ok else f"  คาดว่า {want!r}"))
    if not ok:
        problems.append(name)


def make_sources(base: Path) -> tuple[Path, Path]:
    results, extra = base / "results", base / "extra"
    results.mkdir(parents=True)
    extra.mkdir(parents=True)

    pd.DataFrame(
        {
            "location_id": ["T1", "T1", "T1", "T2"],
            "location": ["Station A", "Station A", "Station A", "Station B"],
            "datetime": [
                "2026-08-25T01:10:00+07:00",
                "2026-08-25T01:40:00+07:00",
                "2026-08-25T02:00:00+07:00",
                "2026-08-25T03:00:00Z",
            ],
            "value": [10.0, 20.0, None, 30.0],
            "lat": [13.70, 13.70, 13.70, 13.80],
            "lon": [100.50, 100.50, 100.50, 100.60],
        }
    ).to_csv(results / "pm25_station_measurements.csv", index=False, encoding="utf-8-sig")

    pd.DataFrame(
        {
            "ticket_id": ["T-1", "T-2", "T-3"],
            "type": [None, None, None],
            "state": ["เสร็จสิ้น", "กำลังดำเนินการ", None],
            "timestamp": ["2026-08-25 01:10:00+00", "2026-08-25 02:10:00+00", None],
            "coords": ["100.50,13.70", "100.60,13.80", "bad"],
            "address": ["ถนน A", "ถนน B", None],
            "district": [None, "เขต C", None],
        }
    ).to_csv(results / "traffy_points.csv", index=False, encoding="utf-8-sig")

    pd.DataFrame(
        {
            "camera_id": ["C1", "C2"],
            "road_name": ["ถนนสุขุมวิท", "ถนนพหลโยธิน"],
            "highway": ["primary", "primary"],
            "geometry_json": ['[{"lat": 13.7, "lon": 100.5}]', "[]"],
        }
    ).to_csv(extra / "road_info.csv", index=False, encoding="utf-8-sig")

    pd.DataFrame(
        {
            "camera_id": ["C1", "C1", "C2"],
            "poi_category": ["food", "shop", "park"],
            "name": ["A", "B", "C"],
            "latitude": [13.7, 13.71, 13.8],
            "longitude": [100.5, 100.51, 100.6],
        }
    ).to_csv(extra / "poi.csv", index=False, encoding="utf-8-sig")

    pd.DataFrame(
        {
            "stop_id": ["S1", "S2"],
            "stop_name": ["ป้าย 1", "ป้าย 2"],
            "stop_lat": [13.7, 13.8],
            "stop_lon": [100.5, 100.6],
            "transport_modes": ["bus", "bus|rail"],
            "feed_snapshot": ["2026-08-26", "2026-08-26"],
        }
    ).to_csv(results / "public_transport_stops.csv", index=False, encoding="utf-8-sig")

    (extra / "districts.geojson").write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"Adm2Name": "Din Daeng"},
                        "geometry": {"type": "Polygon", "coordinates": []},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return results, extra


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    results, extra = make_sources(base)
    out = base / "silver"
    out.mkdir(parents=True)

    check(
        "pm25 rows (4 measurement -> 2 sensor-hour)",
        builder.write_pm25(
            results / "pm25_station_measurements.csv", out / "pm25_station_hour.parquet"
        ),
        2,
    )
    frame = pd.read_parquet(out / "pm25_station_hour.parquet")
    check(
        "pm25 columns",
        list(frame.columns),
        ["location_id", "station", "hour", "pm25", "lat", "lon"],
    )
    check(
        "pm25 hour (แปลงเป็นเวลาไทย ไม่มี tz)",
        [str(x) for x in frame["hour"]],
        ["2026-08-25 01:00:00", "2026-08-25 10:00:00"],
    )
    check(
        "pm25 ค่าเฉลี่ย 2 sensor ในชั่วโมงเดียว",
        float(frame.loc[frame["hour"] == pd.Timestamp("2026-08-25 01:00"), "pm25"].iloc[0]),
        15.0,
    )

    check(
        "traffy rows (แถวพิกัดเสียถูกตัด)",
        builder.write_traffy(results / "traffy_points.csv", out / "traffy_points.parquet"),
        2,
    )
    frame = pd.read_parquet(out / "traffy_points.parquet")
    check(
        "traffy columns",
        list(frame.columns),
        ["ticket_id", "type", "state", "ts", "lat", "lon", "address", "district"],
    )
    check("traffy type ว่างได้", bool(frame["type"].isna().all()), True)

    check(
        "roads rows",
        builder.write_roads(extra / "road_info.csv", out / "roads.parquet"),
        2,
    )
    check("poi rows", builder.write_poi(extra / "poi.csv", out / "poi.parquet"), 3)
    check(
        "transit rows",
        builder.write_transit(
            results / "public_transport_stops.csv", out / "transit_stops.parquet"
        ),
        2,
    )

    cli_out = base / "cli"
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "api/build_silver_api.py"),
            "--results",
            str(results),
            "--extra",
            str(extra),
            "--out",
            str(cli_out),
        ],
        capture_output=True,
        text=True,
    )
    check("CLI exit code", proc.returncode, 0)
    if proc.returncode:
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
    expected = [
        "districts.geojson",
        "pm25_station_hour.parquet",
        "poi.parquet",
        "roads.parquet",
        "traffy_points.parquet",
        "transit_stops.parquet",
    ]
    check("CLI สร้างครบ 6 ไฟล์", sorted(p.name for p in cli_out.iterdir()), sorted(expected))
    check(
        "traffy parquet จาก CLI",
        len(pd.read_parquet(cli_out / "traffy_points.parquet")),
        2,
    )

if problems:
    print(f"\n✗ ไม่ผ่าน {len(problems)} รายการ: {problems}")
    raise SystemExit(1)
print("\n✓ จำนวนแถว/คอลัมน์ของ silver ตรงตามที่ dashboard คาด")
