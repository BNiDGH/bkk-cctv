#!/usr/bin/env python3
"""สร้างแผนภาพ end-to-end dataflow พร้อมตัวเลขจริงจากไฟล์ที่ collector/API รันแล้ว

    python scripts/build_dataflow.py

อ่าน (ถ้ามี — ไม่มีก็ขึ้น "—"):
  api/results/pm25_station_measurements.csv · traffy_points.csv · public_transport_stops.csv
  additional_data/weather.csv · road_info.csv · poi.csv · districts.geojson
  data/silver/api/* · data/gold/camera_hour.parquet

เขียน docs/dataflow/dataflow.html แล้ว render เป็น dataflow.png ด้วย Chrome/Edge headless
(โฟลเดอร์ docs/dataflow/ อยู่ใน .gitignore — เป็นภาพที่ generate ใหม่ได้ ไม่ commit)
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs/dataflow"
RESULTS = ROOT / "api/results"
EXTRA = ROOT / "additional_data"
SILVER = ROOT / "data/silver/api"
GOLD = ROOT / "data/gold"

BROWSERS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "google-chrome",
    "chromium",
    "msedge",
]


def rows(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        if path.suffix == ".parquet":
            return len(pd.read_parquet(path))
        return len(pd.read_csv(path, low_memory=False))
    except Exception:
        return None


def frames(path: Path) -> pd.DataFrame | None:
    if not path.exists():
        return None
    try:
        return pd.read_parquet(path)
    except Exception:
        return None


def status(path: Path) -> str:
    if not path.exists():
        return "ยังไม่ได้รัน"
    try:
        counts = pd.read_csv(path).status.value_counts().to_dict()
    except Exception:
        return "อ่านสถานะไม่ได้"
    ok = int(counts.get("ok", 0))
    other = sum(int(v) for k, v in counts.items() if k != "ok")
    return f"ok {ok}" + (f" · อื่น ๆ {other}" if other else "")


def features(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        return len(json.loads(path.read_text(encoding="utf-8")).get("features", []))
    except Exception:
        return None


def fmt(n) -> str:
    if isinstance(n, (int, float)):
        return f"{int(n):,}"
    return "—"


def browser() -> str | None:
    for cand in BROWSERS:
        found = shutil.which(cand) if not Path(cand).exists() else cand
        if found:
            return found
    return None


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    pm25 = rows(RESULTS / "pm25_station_measurements.csv")
    pm25_frame = frames(SILVER / "pm25_station_hour.parquet")
    stations = int(pm25_frame["location_id"].nunique()) if pm25_frame is not None else None

    traffy = rows(RESULTS / "traffy_points.csv")
    traffy_frame = frames(SILVER / "traffy_points.parquet")
    traffy_coords = int(traffy_frame[["lat", "lon"]].dropna().shape[0]) if traffy_frame is not None else None

    stops = rows(RESULTS / "public_transport_stops.csv")
    roads = rows(EXTRA / "road_info.csv")
    poi = rows(EXTRA / "poi.csv")
    weather = rows(EXTRA / "weather.csv")
    cam_hours = frames(GOLD / "camera_hour.parquet")

    weather_cams = weather_hours = None
    if weather:
        w = pd.read_csv(EXTRA / "weather.csv")
        weather_cams = int(w["camera_id"].nunique())
        weather_hours = int(w["hour"].nunique()) if "hour" in w.columns else None
    rain_share = None
    vehicles = None
    if cam_hours is not None:
        if "is_rain" in cam_hours.columns:
            rain_share = float(cam_hours["is_rain"].astype(bool).mean()) * 100
        if "vehicles" in cam_hours.columns:
            vehicles = int(cam_hours["vehicles"].sum())

    values = {
        "@@GENERATED@@": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "@@PM25@@": fmt(pm25),
        "@@PM25_ST@@": fmt(stations),
        "@@PM25_STATUS@@": status(RESULTS / "pm25_download_coverage.csv"),
        "@@WEATHER@@": fmt(weather),
        "@@WEATHER_CAM@@": fmt(weather_cams),
        "@@WEATHER_HOURS@@": fmt(weather_hours),
        "@@RAIN@@": f"{rain_share:.0f}%" if rain_share is not None else "—",
        "@@TRAFFY@@": fmt(traffy),
        "@@TRAFFY_COORD@@": fmt(traffy_coords),
        "@@ROADS@@": fmt(roads),
        "@@POI@@": fmt(poi),
        "@@OSM_STATUS@@": status(EXTRA / "status_osm.csv"),
        "@@STOPS@@": fmt(stops),
        "@@DISTRICTS@@": fmt(features(EXTRA / "districts.geojson")),
        "@@DISTRICT_STATUS@@": status(EXTRA / "status_district.csv"),
        "@@GOLD_ROWS@@": fmt(len(cam_hours) if cam_hours is not None else None),
        "@@VEHICLES@@": fmt(vehicles),
    }

    html = TEMPLATE
    for token, value in values.items():
        html = html.replace(token, value)

    OUT.mkdir(parents=True, exist_ok=True)
    page = OUT / "dataflow.html"
    page.write_text(html, encoding="utf-8")

    exe = browser()
    if not exe:
        print(f"✗ ไม่พบ Chrome/Edge — เขียน HTML แล้วที่ {page}")
        return 1

    shot = OUT / "dataflow.png"
    with tempfile.TemporaryDirectory() as profile:
        proc = subprocess.run(
            [
                exe,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                f"--user-data-dir={profile}",
                "--window-size=1680,960",
                "--virtual-time-budget=3000",
                f"--screenshot={shot}",
                page.as_uri(),
            ],
            capture_output=True,
            text=True,
        )
    if not shot.exists():
        print(f"✗ render ไม่สำเร็จ: {(proc.stderr or proc.stdout)[-500:]}")
        return 1

    for label, value in (
        ("PM2.5", f"{fmt(pm25)} แถว ({fmt(stations)} สถานี)"),
        ("อากาศ", f"{fmt(weather)} แถว ({fmt(weather_cams)} กล้อง)"),
        ("Traffy", f"{fmt(traffy)} จุด"),
        ("OSM", f"{fmt(roads)} ถนน · {fmt(poi)} POI"),
        ("GTFS", f"{fmt(stops)} ป้าย"),
        ("เขต", f"{fmt(features(EXTRA / 'districts.geojson'))} เขต"),
        ("gold", f"{fmt(len(cam_hours) if cam_hours is not None else None)} กล้อง-ชั่วโมง"),
    ):
        print(f"  ✓ {label:8s} {value}")

    print(f"\n✓ แผนภาพ -> {shot} ({shot.stat().st_size / 1024:.0f} KB)")
    return 0


TEMPLATE = """<!doctype html>
<html lang="th">
<head>
<meta charset="utf-8">
<title>bkk-cctv — end-to-end dataflow</title>
<style>
  :root { --ink:#0f172a; --muted:#475569; }
  * { box-sizing:border-box; }
  body { margin:0; padding:24px 28px; font-family:"Tahoma","Leelawadee UI","Segoe UI",sans-serif;
         background:#f8fafc; color:var(--ink); }
  code { font-family:Consolas,monospace; }
  h1 { font-size:25px; margin:0 0 4px; }
  .sub { color:var(--muted); font-size:12.5px; margin-bottom:18px; }
  .flow { display:flex; gap:12px; align-items:stretch; }
  .col { flex:1; display:flex; flex-direction:column; gap:8px; }
  .col h2 { font-size:13px; margin:0 0 2px; color:#334155; letter-spacing:.02em; }
  .box { background:#fff; border:1px solid #cbd5e1; border-left:4px solid #94a3b8;
         border-radius:8px; padding:8px 10px; font-size:12px; line-height:1.4; }
  .box b { display:block; font-size:12px; }
  .box code { font-size:11px; background:#f1f5f9; padding:0 3px; border-radius:3px; }
  .box .tag { display:inline-block; margin-top:3px; font-size:10px; color:#64748b; }
  .raw { border-left-color:#f59e0b; }
  .collect { border-left-color:#3b82f6; }
  .silver { border-left-color:#8b5cf6; }
  .gold { border-left-color:#10b981; }
  .dash { border-left-color:#ef4444; }
  .arrow { align-self:center; font-size:20px; color:#94a3b8; }
  .step { font-weight:700; color:#94a3b8; }
  .api { margin-top:16px; }
  .api h2 { font-size:13px; margin:0 0 8px; color:#334155; }
  .api-row { display:grid; grid-template-columns:repeat(4,1fr); gap:9px; }
  .card { background:#fff; border:1px solid #e2e8f0; border-top:3px solid #94a3b8;
          border-radius:8px; padding:8px 10px; font-size:11.5px; line-height:1.35; }
  .card b { display:block; font-size:11.5px; }
  .card .big { display:block; font-size:20px; font-weight:700; letter-spacing:-.02em; margin:1px 0; }
  .card .meta { color:#64748b; font-size:10.5px; }
  .ok { border-top-color:#10b981; }
  .warn { border-top-color:#f59e0b; }
  .info { border-top-color:#3b82f6; }
  .legend { margin-top:12px; display:flex; gap:16px; flex-wrap:wrap; font-size:11.5px; color:var(--muted); }
  .dot { display:inline-block; width:9px; height:9px; border-radius:2px; margin-right:5px; }
</style>
</head>
<body>
<h1>bkk-cctv — end-to-end dataflow</h1>
<div class="sub">กล้อง CCTV 100 ตัว · 25–31 ส.ค. 2026 · ทุกไฟล์ใน <code>docs/dataflow/</code>, <code>data/</code>, <code>additional_data/</code>, <code>api/results/</code> และ <code>cctv_images/</code> อยู่ใน <code>.gitignore</code> (ข้อมูลจริง, ไม่ commit)</div>

<div class="flow">

  <div class="col">
    <h2>1 · แหล่งข้อมูลดิบ</h2>
    <div class="box raw"><b>cctv_images/</b>~61k เฟรม จาก 100 กล้อง<span class="tag">gitignore · 5 นาที/เฟรม</span></div>
    <div class="box raw"><b>PM2.5</b>Air4Thai ผ่าน OpenAQ archive<span class="tag">api/collect_pm25.py</span></div>
    <div class="box raw"><b>อากาศย้อนหลัง</b>Open-Meteo archive<span class="tag">ฝน · อุณหภูมิ · ความชื้น</span></div>
    <div class="box raw"><b>Traffy Fondue</b>จุดแจ้งปัญหาในกรุงเทพฯ<span class="tag">share/teamchadchart/search</span></div>
    <div class="box raw"><b>OSM Overpass</b>ถนนใน 100 ม. · POI ใน 500 ม.<span class="tag">snapshot 31 ส.ค. 2026</span></div>
    <div class="box raw"><b>ArcGIS</b>ขอบเขต 50 เขต<span class="tag">+ api/population.csv</span></div>
    <div class="box raw"><b>GTFS Namtang</b>ป้ายรถเมล์/รถไฟ/เรือ<span class="tag">~40 MB zip</span></div>
    <div class="box raw"><b>camera_coordinates.csv</b>พิกัด + ชื่อกล้อง<span class="tag">ใช้เติมพิกัดที่ขาดใน gold</span></div>
  </div>

  <div class="arrow">→</div>

  <div class="col">
    <h2>2 · Collectors</h2>
    <div class="box collect"><b><span class="step">2.1</span> build_manifest.py</b>ไล่รายชื่อภาพ → <code>data/bronze/manifest.parquet</code></div>
    <div class="box collect"><b><span class="step">2.2</span> detect_vehicles.py</b>นับรถต่อเฟรม → <code>data/silver/detections/</code></div>
    <div class="box collect"><b><span class="step">2.3</span> รวมเป็น counts</b><code>data/silver/counts.parquet</code><br><span class="tag">camera_id · hour · vehicles_per_frame</span></div>
    <div class="box collect"><b><span class="step">2.4</span> fetch_weather.py</b><code>data/silver/weather_camera_hour.parquet</code><br><span class="tag">ดึงซ้ำได้ · cache bronze</span></div>
    <div class="box collect"><b><span class="step">2.5</span> api/collect_pm25.py</b><code>api/results/pm25_station_measurements.csv</code><br><span class="tag">@@PM25@@ แถว · @@PM25_ST@@ สถานี</span></div>
    <div class="box collect"><b><span class="step">2.6</span> api/collect_traffy.py</b><code>api/results/traffy_points.csv</code><br><span class="tag">@@TRAFFY@@ จุด</span></div>
    <div class="box collect"><b><span class="step">2.7</span> api/collect_additional_data.py</b><code>additional_data/</code><br><span class="tag">--only district/osm/weather · OSM ทีละ 5 กล้อง</span></div>
    <div class="box collect"><b><span class="step">2.8</span> api/collect_public_transport.py</b><code>api/results/public_transport_stops.csv</code><br><span class="tag">@@STOPS@@ ป้าย</span></div>
  </div>

  <div class="arrow">→</div>

  <div class="col">
    <h2>3 · Silver</h2>
    <div class="box silver"><b>api/build_silver_api.py</b>raw → Parquet (ไม่ลบต้นฉบับ)</div>
    <div class="box silver"><b>data/silver/api/</b>pm25_station_hour @@PM25@@ · traffy_points @@TRAFFY@@</div>
    <div class="box silver"><b>data/silver/api/</b>roads @@ROADS@@ · poi @@POI@@</div>
    <div class="box silver"><b>data/silver/api/</b>transit_stops @@STOPS@@ · districts @@DISTRICTS@@ เขต</div>
    <div class="box silver"><b>data/silver/counts.parquet</b>รถต่อกล้อง-ชั่วโมง<span class="tag">@@VEHICLES@@ คัน · @@GOLD_ROWS@@ กล้อง-ชั่วโมง</span></div>
    <div class="box silver"><b>data/silver/weather_camera_hour.parquet</b>อากาศต่อกล้อง-ชั่วโมง<span class="tag">@@WEATHER@@ แถว · ฝน @@RAIN@@</span></div>
  </div>

  <div class="arrow">→</div>

  <div class="col">
    <h2>4 · Gold</h2>
    <div class="box gold"><b>build_gold.py</b>DuckDB → <code>data/gold/*.parquet</code></div>
    <div class="box gold"><b>camera_hour</b>@@GOLD_ROWS@@ แถว · join อากาศ + พิกัด</div>
    <div class="box gold"><b>hour_profile · hour_series</b>สรุปรายชั่วโมงทั้งเมือง</div>
    <div class="box gold"><b>daily · camera_stats</b>สรุปรายวัน/รายกล้อง</div>
    <div class="box gold"><b>hotspot · qc_camera</b>จุดร้อน + กล้องข้อมูลขาด</div>
    <div class="box gold"><b>rain_effect</b>ฝนตกแล้วรถเปลี่ยนกี่ %</div>
  </div>

  <div class="arrow">→</div>

  <div class="col">
    <h2>5 · Dashboard</h2>
    <div class="box dash"><b>dashboard.py</b>Streamlit + pydeck</div>
    <div class="box dash"><b>dashboard_layers.py</b>11 ชั้นซ้อนแผนที่เดียว<span class="tag">เปิด/ปิดตามไฟล์ที่มี</span></div>
    <div class="box dash"><b>ชั้นข้อมูล</b>Traffic · Rain · Temperature · Rain effect · QC</div>
    <div class="box dash"><b>ชั้นข้อมูล</b>PM2.5 · Traffy · Districts · Roads · POI · Transport</div>
    <div class="box dash"><b>KPI 4 + กราฟ</b>รถ/ฝนรายชั่วโมง · PM2.5 · Traffy · ผลของฝน</div>
    <div class="box dash"><b>Control</b>time slider · เลือกวัน · เอาเฉพาะชั่วโมงฝนตก</div>
  </div>

</div>

<div class="api">
  <h2>ข้อมูลที่รัน API แล้วได้ (ตัวเลขจริงจากไฟล์ในเครื่อง · @@GENERATED@@)</h2>
  <div class="api-row">
    <div class="card ok"><b>PM2.5 — Air4Thai/OpenAQ</b><span class="big">@@PM25@@</span><span class="meta">แถว · @@PM25_ST@@ สถานี · count มีค่า NaN ใน CSV ดิบแต่ silver ตัดออก · status @@PM25_STATUS@@</span></div>
    <div class="card ok"><b>อากาศ — Open-Meteo archive</b><span class="big">@@WEATHER@@</span><span class="meta">แถว · @@WEATHER_CAM@@ กล้อง × @@WEATHER_HOURS@@ ชม. · ฝน @@RAIN@@ ของชั่วโมง</span></div>
    <div class="card ok"><b>Traffy Fondue</b><span class="big">@@TRAFFY@@</span><span class="meta">จุด · มีพิกัด @@TRAFFY_COORD@@ · type ว่าง (API ไม่คืน) → สรุปตาม state</span></div>
    <div class="card ok"><b>OSM — ถนน / POI</b><span class="big">@@ROADS@@ / @@POI@@</span><span class="meta">แถว · 20 query (ทีละ 5 กล้อง) · status @@OSM_STATUS@@</span></div>
    <div class="card ok"><b>GTFS — Namtang</b><span class="big">@@STOPS@@</span><span class="meta">ป้าย · 100 camera features · vintage 2026-12-04</span></div>
    <div class="card ok"><b>เขต — ArcGIS</b><span class="big">@@DISTRICTS@@</span><span class="meta">เขต · status @@DISTRICT_STATUS@@ · ใช้คู่ api/population.csv</span></div>
    <div class="card info"><b>gold camera_hour</b><span class="big">@@GOLD_ROWS@@</span><span class="meta">กล้อง-ชั่วโมง · @@VEHICLES@@ คัน · ฝน @@RAIN@@ · join อากาศแล้ว</span></div>
    <div class="card info"><b>คำสั่งที่ใช้สร้าง</b><code>python run_pipeline.py</code><span class="meta">manifest → detect → gold → weather → api → qc</span></div>
  </div>
</div>

<div class="legend">
  <span><span class="dot" style="background:#f59e0b"></span>raw (ไม่ commit)</span>
  <span><span class="dot" style="background:#3b82f6"></span>collectors</span>
  <span><span class="dot" style="background:#8b5cf6"></span>silver</span>
  <span><span class="dot" style="background:#10b981"></span>gold</span>
  <span><span class="dot" style="background:#ef4444"></span>dashboard</span>
  <span>ภาพนี้ generate จาก <code>scripts/build_dataflow.py</code> ทุกครั้งที่รันข้อมูลใหม่</span>
</div>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
