"""ทดสอบ dashboard_layers.py ด้วย streamlit.testing.AppTest (ใช้ใน CI)

รันแอปจริงแบบ headless แล้วตรวจว่า
  - ไม่มี exception ตอนเรนเดอร์ (ทั้งกรณีมีข้อมูลเสริมและไม่มี)
  - KPI 4 ตัวขึ้นครบ + checkbox ชั้นข้อมูลขึ้นครบ
  - ชั้นที่ไม่มีไฟล์ต้องถูกปิด (disabled), ชั้นที่มีไฟล์เปิดได้
  - เปิด/ปิดชั้น และเลื่อนช่วงชั่วโมงได้โดยไม่ error

ต้องมี data/gold/camera_hour.parquet ก่อน (รัน build_gold.py)

    python scripts/test_dashboard_layers.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


ROOT = Path(__file__).resolve().parent.parent


def exists(*paths: str) -> bool:
    return any(Path(p).exists() for p in paths)


def main() -> None:
    # dashboard อ่าน path สัมพันธ์กับ cwd จึงต้องยืนที่ root ของโปรเจกต์
    os.chdir(ROOT)
    gold = Path("data/gold/camera_hour.parquet")
    if not gold.exists():
        sys.exit("[x] ไม่พบ data/gold/camera_hour.parquet — รัน build_gold.py ก่อน")

    ch = pd.read_parquet(gold)
    has_weather = (
        {"precipitation_mm", "temp_c", "is_rain"} <= set(ch.columns)
        and ch["precipitation_mm"].notna().any()
    )
    # dashboard อ่าน silver (data/silver/api) ก่อน แล้วค่อย fallback ไปไฟล์ raw ของ collector
    pm25 = exists(
        "data/silver/api/pm25_station_hour.parquet",
        "api/results/pm25_station_measurements.csv",
        "additional_data/pm25_station_measurements.csv",
    )
    districts = exists(
        "data/silver/api/districts.geojson",
        "additional_data/districts.geojson",
        "additional_data/districts.csv",
    )
    roads = exists("data/silver/api/roads.parquet", "additional_data/road_info.csv")
    poi = exists("data/silver/api/poi.parquet", "additional_data/poi.csv")
    stops = exists(
        "data/silver/api/transit_stops.parquet",
        "api/results/public_transport_stops.csv",
        "additional_data/public_transport_stops.csv",
    )
    traffy = exists(
        "data/silver/api/traffy_points.parquet",
        "api/results/traffy_points.csv",
        "additional_data/traffy_points.csv",
    )

    at = AppTest.from_file(str(ROOT / "dashboard_layers.py"), default_timeout=180).run()
    assert len(at.exception) == 0, f"dashboard_layers มี error: {[e.value for e in at.exception]}"
    assert len(at.error) == 0, f"dashboard_layers ขึ้น error: {[e.value for e in at.error]}"
    assert len(at.metric) == 4, f"ต้องมี KPI 4 ตัว (พบ {len(at.metric)})"
    assert len(at.checkbox) >= 12, f"ต้องมี checkbox ชั้นข้อมูล 12 อัน (พบ {len(at.checkbox)})"
    assert at.slider, "ไม่พบ slider ช่วงชั่วโมง"

    print("✓ เรนเดอร์ได้ — KPI:", [(m.label, m.value) for m in at.metric])
    print("✓ ชั้นข้อมูลที่เปิดได้:", [c.label for c in at.checkbox if not c.disabled])

    # ชั้นที่ไม่มีไฟล์ต้องถูกปิดไว้ ไม่ใช่ error
    expected_disabled = {
        "layer_rain": not has_weather,
        "layer_temp": not has_weather,
        "layer_pm25": not pm25,
        "layer_districts": not districts,
        "layer_roads": not roads,
        "layer_poi": not poi,
        "layer_transit": not stops,
        "layer_traffy": not traffy,
    }
    for key, want in expected_disabled.items():
        got = at.checkbox(key=key).disabled
        assert got == want, f"{key}: disabled={got} (คาดว่า {want})"
    print("✓ ชั้นที่ไม่มีข้อมูลถูกปิดตามที่ออกแบบ")

    # เปิดทุกชั้นที่มีข้อมูล แล้วต้องไม่ error
    opened = []
    for key, want_disabled in expected_disabled.items():
        if not want_disabled:
            at.checkbox(key=key).set_value(True)
            opened.append(key)
    if opened:
        at.run()
        assert len(at.exception) == 0, f"error หลังเปิดชั้น {opened}: {[e.value for e in at.exception]}"
        print("✓ เปิดชั้นข้อมูลเพิ่มเติมได้:", ", ".join(opened))
        for key in opened:
            at.checkbox(key=key).set_value(False)
        at.run()
    else:
        print("i ไม่มีไฟล์ข้อมูลเสริม — ข้ามการเปิดชั้น api/ (ทดสอบได้เฉพาะชั้น gold)")

    # เปิด/ปิดชั้น Traffic
    at.checkbox(key="layer_traffic").set_value(False).run()
    assert len(at.exception) == 0, f"error หลังปิดชั้น Traffic: {[e.value for e in at.exception]}"
    at.checkbox(key="layer_traffic").set_value(True).run()
    assert len(at.exception) == 0, f"error หลังเปิดชั้น Traffic: {[e.value for e in at.exception]}"
    print("✓ เปิด/ปิดชั้น Traffic ได้")

    # ช่วงชั่วโมงต้องกรองจริง
    full_day = at.metric[0].value
    at.slider[0].set_value((7, 9)).run()
    assert len(at.exception) == 0, f"error หลังเลื่อน slider: {[e.value for e in at.exception]}"
    morning = at.metric[0].value
    assert morning != full_day, f"time slider ไม่กรองข้อมูล (ยังได้ {morning})"
    print(f"✓ time slider กรองจริง — ทั้งวัน {full_day} → 07:00–09:00 {morning}")

    print("✓ ทดสอบ dashboard_layers ผ่านทั้งหมด")


if __name__ == "__main__":
    main()
