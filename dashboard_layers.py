"""Bangkok CCTV — dashboard หลายชั้น (Traffic · Weather · PM2.5 · API data)

เปิด/ปิดชั้นข้อมูลบนแผนที่เดียวกันได้จาก sidebar

ชั้นข้อมูลหลัก (gold layer)
  1. Traffic       ความหนาแน่นรถต่อเฟรม   (data/gold/camera_hour.parquet)
  2. Rain          ปริมาณฝนเป็น heatmap   (คอลัมน์จาก fetch_weather.py)
  3. Temperature   อุณหภูมิเฉลี่ยต่อกล้อง  (คอลัมน์จาก fetch_weather.py)
  4. Rain effect   ฝนตกแล้วรถเปลี่ยนกี่ % (data/gold/rain_effect.parquet)
  5. QC            กล้องที่ข้อมูลขาด       (data/gold/qc_camera.parquet)

ชั้นข้อมูลจาก api/ (ข้อมูลเสริมที่เก็บด้วยสคริปต์ใน api/)
  6. PM2.5         ฝุ่นรายสถานี Air4Thai   (api/results/pm25_station_measurements.csv)
  7. Districts     ขอบเขตเขต + ประชากร 50 เขต (additional_data/districts.geojson + api/population.csv)
  8. Roads         ถนน OSM รอบกล้อง 100 ม. (additional_data/road_info.csv)
  9. POI           สถานที่สำคัญ OSM 500 ม. (additional_data/poi.csv)
 10. Transport     ป้ายรถเมล์/รถไฟ GTFS     (api/results/public_transport_stops.csv)
 11. Traffy        จุดแจ้งปัญหา Traffy       (api/results/traffy_points.csv)

รัน:  streamlit run dashboard_layers.py

ต้องมี camera_hour.parquet ก่อน (build_gold.py) — ชั้นอื่นถ้ายังไม่มีไฟล์จะถูกปิดไว้
พร้อมคำสั่งที่ต้องรันกำกับ (ไม่ทำให้แอปพัง)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pydeck as pdk
import streamlit as st

try:
    import altair as alt
except ModuleNotFoundError:  # streamlit ปกติติด altair มาด้วย — กันเหนียวไว้
    alt = None

GOLD = Path("data/gold")
API = Path("api")
RESULTS = API / "results"
EXTRA = Path(os.environ.get("ADDL_DIR", "additional_data"))
SILVER = Path("data/silver")
API_SILVER = SILVER / "api"  # ผลจาก api/build_silver_api.py
BANGKOK = {"lat": 13.7563, "lon": 100.5018, "zoom": 10.7}
STATUS_COLOR = {"critical": [215, 38, 38, 255], "warn": [234, 160, 30, 255]}

# PM2.5: ไฟล์ผลจาก api/collect_pm25.py (OpenAQ archive) — หาเจอก่อนในลำดับนี้
PM25_CANDIDATES = tuple(
    path
    for path in (
        Path(os.environ["PM25_CSV"]) if os.environ.get("PM25_CSV") else None,
        API_SILVER / "pm25_station_hour.parquet",
        RESULTS / "pm25_station_measurements.csv",
        EXTRA / "pm25_station_measurements.csv",
    )
    if path is not None
)
PM25_CATALOG = API / "pm25_station_catalog.csv"
PM25_STEPS = (15.0, 37.0, 75.0)  # μg/m³ → เขียว / เหลือง / ส้ม / แดง

# Traffy Fondue: ไฟล์ผลจาก api/collect_traffy.py
TRAFFY_CANDIDATES = tuple(
    path
    for path in (
        Path(os.environ["TRAFFY_CSV"]) if os.environ.get("TRAFFY_CSV") else None,
        API_SILVER / "traffy_points.parquet",
        RESULTS / "traffy_points.csv",
        EXTRA / "traffy_points.csv",
    )
    if path is not None
)

POI_COLOR = {
    "amenity": [168, 85, 247, 200],
    "shop": [236, 72, 153, 200],
    "railway": [37, 99, 235, 200],
    "public_transport": [6, 182, 212, 200],
    "highway": [234, 179, 8, 200],
}
MODE_COLOR = {
    "bus": [234, 88, 12, 200],
    "rail": [37, 99, 235, 200],
    "ferry": [6, 182, 212, 200],
}

# ขอบเขตเขตจาก ArcGIS ใช้ชื่ออังกฤษ แต่ population.csv ใช้ชื่อไทย -> แปลงก่อนจับคู่
DISTRICT_TH = {
    "Bang Bon": "บางบอน", "Bang Kapi": "บางกะปิ", "Bang Khae": "บางแค",
    "Bang Khen": "บางเขน", "Bang Kho Laem": "บางคอแหลม",
    "Bang Khun Thian": "บางขุนเทียน", "Bang Na": "บางนา",
    "Bang Phlat": "บางพลัด", "Bang Rak": "บางรัก", "Bang Sue": "บางซื่อ",
    "Bangkok Noi": "บางกอกน้อย", "Bangkok Yai": "บางกอกใหญ่",
    "Bueng Kum": "บึงกุ่ม", "Chatuchak": "จตุจักร", "Chom Thong": "จอมทอง",
    "Din Daeng": "ดินแดง", "Don Mueang": "ดอนเมือง", "Dusit": "ดุสิต",
    "Huai Khwang": "ห้วยขวาง", "Khan Na Yao": "คันนายาว",
    "Khlong Sam Wa": "คลองสามวา", "Khlong San": "คลองสาน",
    "Khlong Toei": "คลองเตย", "Lak Si": "หลักสี่",
    "Lat Krabang": "ลาดกระบัง", "Lat Phrao": "ลาดพร้าว",
    "Min Buri": "มีนบุรี", "Nong Chok": "หนองจอก",
    "Nong Khaem": "หนองแขม", "Pathum Wan": "ปทุมวัน",
    "Phasi Charoen": "ภาษีเจริญ", "Phaya Thai": "พญาไท",
    "Phra Khanong": "พระโขนง", "Phra Nakhon": "พระนคร",
    "Pom Prap Sattru Phai": "ป้อมปราบศัตรูพ่าย", "Prawet": "ประเวศ",
    "Rat Burana": "ราษฎร์บูรณะ", "Ratchathewi": "ราชเทวี",
    "Sai Mai": "สายไหม", "Samphanthawong": "สัมพันธวงศ์",
    "Saphan Sung": "สะพานสูง", "Sathon": "สาทร",
    "Suan Luang": "สวนหลวง", "Taling Chan": "ตลิ่งชัน",
    "Thawi Watthana": "ทวีวัฒนา", "Thon Buri": "ธนบุรี",
    "Thung Khru": "ทุ่งครุ", "Vadhana": "วัฒนา",
    "Wang Thonglang": "วังทองหลาง", "Yan Nawa": "ยานนาวา",
}

st.set_page_config(page_title="Bangkok CCTV — Layers", page_icon="🧭", layout="wide")


def ramp(t: float, c1: tuple[int, int, int], c2: tuple[int, int, int], alpha: int = 200) -> list[int]:
    t = max(0.0, min(1.0, float(t)))
    return [int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)] + [alpha]


def loc_suffix(row: pd.Series) -> str:
    loc = row.get("location")
    return f" · {loc}" if isinstance(loc, str) and loc else ""


def pm25_level(v: float) -> list[int]:
    if v <= PM25_STEPS[0]:
        return [22, 163, 74, 175]
    if v <= PM25_STEPS[1]:
        return [234, 179, 8, 185]
    if v <= PM25_STEPS[2]:
        return [234, 88, 12, 195]
    return [220, 38, 38, 205]


def traffy_color(state: str) -> list[int]:
    """สีตามสถานะของเรื่องร้องเรียน: เขียว = เสร็จสิ้น · เหลือง = กำลังทำ · แดง = ยังไม่เริ่ม"""
    text = str(state).lower()
    if any(k in text for k in ("เสร็จ", "resolved", "done", "complete")):
        return [22, 163, 74, 190]
    if any(k in text for k in ("กำลัง", "progress", "accept", "รับ", "ดำเนิน")):
        return [234, 179, 8, 190]
    return [225, 29, 72, 190]


# ---------------------------------------------------------------- loaders
@st.cache_data(show_spinner=False)
def read_parquet(path: str, _mtime: float) -> pd.DataFrame | None:
    try:
        return pd.read_parquet(path)
    except Exception:
        return None


def gold(name: str) -> pd.DataFrame | None:
    path = GOLD / f"{name}.parquet"
    if not path.exists():
        return None
    return read_parquet(str(path), path.stat().st_mtime)


def read_any(path: str) -> pd.DataFrame | None:
    """อ่านได้ทั้ง .parquet (silver) และ .csv (raw จาก collector)"""
    try:
        if path.endswith(".parquet"):
            return pd.read_parquet(path)
        return pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    except Exception:
        return None


@st.cache_data(show_spinner=False)
def read_frame(path: str, _mtime: float) -> pd.DataFrame | None:
    return read_any(path)


def frame_at(*paths: Path) -> tuple[pd.DataFrame | None, Path | None]:
    """คืน (ตาราง, path ที่ใช้จริง) — ใช้ทำตาราง “ข้อมูลจาก api/ ที่โหลดได้”"""
    path = next((p for p in paths if p.exists()), None)
    if path is None:
        return None, None
    return read_frame(str(path), path.stat().st_mtime), path


def geo_rings(geometry: dict) -> list[list[list[float]]]:
    """GeoJSON geometry -> [[ [lon, lat], ... ], ...] (Polygon/MultiPolygon เท่านั้น)"""
    kind = geometry.get("type")
    if kind == "Polygon":
        rings = geometry.get("coordinates") or []
    elif kind == "MultiPolygon":
        rings = [ring for poly in geometry.get("coordinates") or [] for ring in poly]
    else:
        return []
    out = []
    for ring in rings:
        poly = [[float(pt[0]), float(pt[1])] for pt in ring if len(pt) >= 2]
        if len(poly) >= 3:
            out.append(poly)
    return out


@st.cache_data(show_spinner=False)
def load_districts(path: str, _mtime: float) -> pd.DataFrame | None:
    """ขอบเขตเขตจาก districts.geojson หรือ districts.csv -> (district, polygon)"""
    rows: list[dict] = []
    if path.endswith((".geojson", ".json")):
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
        for feat in obj.get("features", []):
            props = feat.get("properties") or {}
            name = props.get("Adm2Name") or props.get("district") or props.get("name")
            for poly in geo_rings(feat.get("geometry") or {}):
                rows.append({"district": name, "polygon": poly})
    else:
        df = read_any(path)
        if df is None or "geometry_json" not in df.columns:
            return None
        name_col = "district_source_name" if "district_source_name" in df.columns else None
        for i, raw in enumerate(df["geometry_json"]):
            try:
                geom = json.loads(raw)
            except Exception:
                continue
            name = df[name_col].iloc[i] if name_col else f"เขต {i + 1}"
            for poly in geo_rings(geom):
                rows.append({"district": name, "polygon": poly})
    return pd.DataFrame(rows) if rows else None


@st.cache_data(show_spinner=False)
def load_roads(path: str, _mtime: float) -> pd.DataFrame | None:
    """ถนนจาก road_info.csv / roads.parquet (geometry_json = [{lat, lon}, ...])"""
    df = read_any(path)
    if df is None or "geometry_json" not in df.columns:
        return None
    rows: list[dict] = []
    for i, raw in enumerate(df["geometry_json"]):
        try:
            pts = json.loads(raw)
        except Exception:
            continue
        line = [[float(p["lon"]), float(p["lat"])] for p in pts if "lat" in p and "lon" in p]
        if len(line) >= 2:
            rows.append(
                {
                    "road": df["road_name"].iloc[i] if "road_name" in df else "",
                    "highway": df["highway"].iloc[i] if "highway" in df else "",
                    "path": line,
                }
            )
    return pd.DataFrame(rows) if rows else None


@st.cache_data(show_spinner=False)
def load_pm25(path: str, _mtime: float) -> pd.DataFrame | None:
    """measurements ของ Air4Thai ทาง OpenAQ -> (location_id, station, hour, pm25, lat, lon)"""
    df = read_any(path)
    if df is None:
        return None
    lower = {str(c).strip().lower(): c for c in df.columns}
    if {"pm25", "hour"} <= set(lower):  # silver: data/silver/api/pm25_station_hour.parquet
        tidy = pd.DataFrame(
            {
                "location_id": df[lower["location_id"]].astype(str) if "location_id" in lower else "",
                "station": df[lower["station"]] if "station" in lower else "",
                "hour": pd.to_datetime(df[lower["hour"]], errors="coerce"),
                "pm25": pd.to_numeric(df[lower["pm25"]], errors="coerce"),
                "lat": pd.to_numeric(df[lower["lat"]], errors="coerce") if "lat" in lower else float("nan"),
                "lon": pd.to_numeric(df[lower["lon"]], errors="coerce") if "lon" in lower else float("nan"),
            }
        )
        return tidy.dropna(subset=["pm25", "hour"])

    value_col = lower.get("value")
    time_col = lower.get("ts_local") or lower.get("datetime")
    if value_col is None or time_col is None:
        return None

    out = pd.DataFrame(
        {
            "pm25": pd.to_numeric(df[value_col], errors="coerce"),
            "location_id": df[lower["location_id"]].astype(str) if "location_id" in lower else "",
            "hour": pd.to_datetime(df[time_col], errors="coerce", utc=True)
            .dt.tz_convert("Asia/Bangkok")
            .dt.floor("h")
            .dt.tz_localize(None),
        }
    )

    name_col = lower.get("station_name") or lower.get("location")
    out["station"] = df[name_col].astype(str) if name_col else out["location_id"]
    if PM25_CATALOG.exists() and "location_id" in lower:
        cat = pd.read_csv(PM25_CATALOG, dtype={"location_id": str}, encoding="utf-8-sig")
        if {"location_id", "station_name"} <= set(cat.columns):
            names = dict(zip(cat["location_id"].astype(str), cat["station_name"]))
            out["station"] = out["location_id"].map(names).fillna(out["station"])

    lat_col = next((lower[c] for c in ("latitude", "lat") if c in lower), None)
    lon_col = next((lower[c] for c in ("longitude", "lon", "lng") if c in lower), None)
    if lat_col and lon_col:
        out["lat"] = pd.to_numeric(df[lat_col], errors="coerce")
        out["lon"] = pd.to_numeric(df[lon_col], errors="coerce")
    elif "coordinates" in lower:
        xy = df[lower["coordinates"]].astype(str).str.extract(
            r'"latitude"\s*:\s*(-?[\d.]+).*?"longitude"\s*:\s*(-?[\d.]+)'
        )
        out["lat"] = pd.to_numeric(xy[0], errors="coerce")
        out["lon"] = pd.to_numeric(xy[1], errors="coerce")
    else:
        out["lat"] = float("nan")
        out["lon"] = float("nan")

    out = out.dropna(subset=["pm25", "hour"])
    # แยก sensor หลายตัวของสถานีเดียวกัน: เฉลี่ยต่อชั่วโมง
    return out.groupby(["location_id", "station", "hour"], as_index=False).agg(
        pm25=("pm25", "mean"), lat=("lat", "mean"), lon=("lon", "mean")
    )


@st.cache_data(show_spinner=False)
def load_extra_weather(path: str, _mtime: float) -> pd.DataFrame | None:
    """สำรอง: additional_data/weather.csv จาก api/collect_additional_data.py"""
    df = read_any(path)
    if df is None:
        return None
    lower = {str(c).strip().lower(): c for c in df.columns}
    if not {"camera_id", "hour"} <= set(lower):
        return None
    out = pd.DataFrame(
        {
            "camera_id": df[lower["camera_id"]].astype(str),
            "hour": pd.to_datetime(df[lower["hour"]], errors="coerce").dt.floor("h"),
        }
    )
    for col in ("temp_c", "precipitation_mm", "rain_mm", "humidity_pct", "wind_kmh"):
        if col in lower:
            out[col] = pd.to_numeric(df[lower[col]], errors="coerce")
    out = out.dropna(subset=["hour"]).drop_duplicates(["camera_id", "hour"])
    if "precipitation_mm" in out.columns:
        out["is_rain"] = out["precipitation_mm"].fillna(0) >= 0.1
    return out


@st.cache_data(show_spinner=False)
def load_stops(path: str, _mtime: float) -> pd.DataFrame | None:
    """ป้าย GTFS จาก api/collect_public_transport.py -> (stop, modes, lat, lon)"""
    df = read_any(path)
    if df is None or not {"stop_lat", "stop_lon"} <= set(df.columns):
        return None
    out = pd.DataFrame(
        {
            "lat": pd.to_numeric(df["stop_lat"], errors="coerce"),
            "lon": pd.to_numeric(df["stop_lon"], errors="coerce"),
            "modes": df["transport_modes"] if "transport_modes" in df else "unknown",
            "stop": df["stop_name"] if "stop_name" in df else "",
        }
    )
    return out.dropna(subset=["lat", "lon"])


@st.cache_data(show_spinner=False)
def load_traffy(path: str, _mtime: float) -> pd.DataFrame | None:
    """จุดแจ้งปัญหาจาก api/collect_traffy.py -> (type, state, ts, lat, lon)"""
    df = read_any(path)
    if df is None:
        return None
    lower = {str(c).strip().lower(): c for c in df.columns}
    if {"ts", "lat", "lon"} <= set(lower):  # silver: data/silver/api/traffy_points.parquet
        return pd.DataFrame(
            {
                "lat": pd.to_numeric(df[lower["lat"]], errors="coerce"),
                "lon": pd.to_numeric(df[lower["lon"]], errors="coerce"),
                "type": df[lower["type"]] if "type" in lower else "",
                "state": df[lower["state"]] if "state" in lower else "",
                "ts": pd.to_datetime(df[lower["ts"]], errors="coerce"),
            }
        ).dropna(subset=["lat", "lon"])

    lat_col = next((lower[c] for c in ("latitude", "lat") if c in lower), None)
    lon_col = next((lower[c] for c in ("longitude", "lon", "lng") if c in lower), None)
    if lat_col is None or lon_col is None:
        return None

    out = pd.DataFrame(
        {
            "lat": pd.to_numeric(df[lat_col], errors="coerce"),
            "lon": pd.to_numeric(df[lon_col], errors="coerce"),
            "type": df[lower["type"]] if "type" in lower else "",
            "state": df[lower["state"]] if "state" in lower else "",
        }
    )
    if "timestamp" in lower:
        ts = pd.to_datetime(df[lower["timestamp"]], errors="coerce")
        try:
            if getattr(ts.dt, "tz", None) is not None:
                ts = ts.dt.tz_convert("Asia/Bangkok").dt.tz_localize(None)
        except (AttributeError, TypeError):
            pass
        out["ts"] = ts
    else:
        out["ts"] = pd.NaT
    return out.dropna(subset=["lat", "lon"])


def first_existing(*paths: Path) -> Path | None:
    return next((p for p in paths if p.exists()), None)


# ------------------------------------------------------------------ data
ch = gold("camera_hour")
if ch is None:
    st.error(
        "ยังไม่พบ `data/gold/camera_hour.parquet`\n\n"
        "รันก่อน: `python build_gold.py --counts data/silver/counts.parquet --out data/gold`"
    )
    st.stop()

if "lat" not in ch.columns or ch["lat"].isna().all():
    st.warning("gold layer ยังไม่มีพิกัดกล้อง — วาง `cctv_info.csv` ไว้ข้างสคริปต์ แล้วรัน build_gold.py ใหม่")

ch["hour"] = pd.to_datetime(ch["hour"])
ch["hour_of_day"] = ch["hour"].dt.hour
ch["date"] = ch["hour"].dt.date
ch["camera_id"] = ch["camera_id"].astype(str)

coords = None
coords_path = None
if "lat" in ch.columns and "lon" in ch.columns:
    coords, coords_path = frame_at(API / "camera_coordinates.csv")
    if coords is not None and {"camera_id", "latitude", "longitude"} <= set(coords.columns):
        # เติมพิกัดที่ขาดจาก api/camera_coordinates.csv (ไม่ทับค่าที่มีอยู่)
        fix = coords.rename(columns={"latitude": "lat_api", "longitude": "lon_api"})
        fix["camera_id"] = fix["camera_id"].astype(str)
        ch = ch.merge(fix[["camera_id", "lat_api", "lon_api"]], on="camera_id", how="left")
        ch["lat"] = pd.to_numeric(ch["lat"], errors="coerce").fillna(ch["lat_api"])
        ch["lon"] = pd.to_numeric(ch["lon"], errors="coerce").fillna(ch["lon_api"])
        ch = ch.drop(columns=["lat_api", "lon_api"])

# อากาศ: ใช้คอลัมน์ที่ join ไว้ใน gold ก่อน ถ้ายังไม่มีค่อยใช้ additional_data/weather.csv
has_weather = (
    {"precipitation_mm", "temp_c", "is_rain"} <= set(ch.columns)
    and ch["precipitation_mm"].notna().any()
)
weather_path = first_existing(
    SILVER / "weather_camera_hour.parquet", EXTRA / "weather.csv", RESULTS / "weather.csv"
)
extra_weather = None
if not has_weather:
    extra_weather = (
        load_extra_weather(str(weather_path), weather_path.stat().st_mtime)
        if weather_path
        else None
    )
    if extra_weather is not None:
        weather_cols = [
            c
            for c in ("temp_c", "precipitation_mm", "rain_mm", "humidity_pct",
                      "wind_kmh", "weather_code", "visibility_m", "is_rain", "weather_th")
            if c in ch.columns
        ]
        ch = ch.drop(columns=weather_cols).merge(
            extra_weather, on=["camera_id", "hour"], how="left"
        )
        has_weather = {"precipitation_mm", "temp_c", "is_rain"} <= set(ch.columns) and bool(
            ch["precipitation_mm"].notna().any()
        )
        if has_weather:
            st.info("ชั้นอากาศใช้ `additional_data/weather.csv` (ยังไม่ได้ join เข้า gold)")

if has_weather:
    ch["is_rain"] = ch["is_rain"].astype("boolean").fillna(False).astype(bool)

rain_effect = gold("rain_effect")
qc = gold("qc_camera")
cams = ch.dropna(subset=["lat", "lon"]).drop_duplicates("camera_id")[
    [c for c in ("camera_id", "lat", "lon", "location") if c in ch.columns]
]

pm25_path = first_existing(*PM25_CANDIDATES)
pm25 = load_pm25(str(pm25_path), pm25_path.stat().st_mtime) if pm25_path else None

population, population_path = frame_at(API / "population.csv")
district_path = first_existing(
    API_SILVER / "districts.geojson", EXTRA / "districts.geojson",
    EXTRA / "districts.csv", RESULTS / "districts.geojson",
)
districts = (
    load_districts(str(district_path), district_path.stat().st_mtime) if district_path else None
)
if districts is not None and population is not None and "district" in population.columns:
    pop = dict(
        zip(
            population["district"].astype(str).str.strip(),
            pd.to_numeric(population["population"], errors="coerce"),
        )
    )
    districts["district_name"] = districts["district"].astype(str).str.strip()
    districts["district_th"] = districts["district_name"].map(DISTRICT_TH)
    districts["population"] = districts["district_th"].map(pop).fillna(
        districts["district_name"].map(pop)
    )
    if districts["population"].notna().any():
        pmin, pmax = districts["population"].min(), districts["population"].max()
        districts["color"] = districts["population"].apply(
            lambda v: ramp(
                (v - pmin) / (pmax - pmin) if pd.notna(v) and pmax > pmin else 0.0,
                (222, 235, 247),
                (37, 52, 148),
                alpha=95,
            )
        )
    else:
        districts["color"] = pd.Series(
            [(173, 181, 189, 70)] * len(districts), index=districts.index, dtype=object
        )

roads_path = first_existing(
    API_SILVER / "roads.parquet", EXTRA / "road_info.csv", RESULTS / "road_info.csv"
)
roads = load_roads(str(roads_path), roads_path.stat().st_mtime) if roads_path else None

poi, poi_path = frame_at(API_SILVER / "poi.parquet", EXTRA / "poi.csv", RESULTS / "poi.csv")
if poi is not None:
    if not {"latitude", "longitude"} <= set(poi.columns):
        poi = None
    else:
        poi = poi.dropna(subset=["latitude", "longitude"]).copy()
        if poi.empty:
            poi = None

stops_path = first_existing(
    API_SILVER / "transit_stops.parquet",
    RESULTS / "public_transport_stops.csv", EXTRA / "public_transport_stops.csv",
)
stops = load_stops(str(stops_path), stops_path.stat().st_mtime) if stops_path else None

traffy_path = first_existing(*TRAFFY_CANDIDATES)
traffy = load_traffy(str(traffy_path), traffy_path.stat().st_mtime) if traffy_path else None


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("ชั้นข้อมูลหลัก (gold)")
    show_traffic = st.checkbox("🚗 Traffic — ความหนาแน่นรถ", True, key="layer_traffic")
    show_rain = st.checkbox(
        "🌧 Weather — ฝน (heatmap)", has_weather,
        key="layer_rain", disabled=not has_weather,
    )
    show_temp = st.checkbox(
        "🌡 Weather — อุณหภูมิ", False,
        key="layer_temp", disabled=not has_weather,
    )
    show_effect = st.checkbox(
        "📊 Rain effect — ฝนตกแล้วรถเปลี่ยน %", False,
        key="layer_effect", disabled=rain_effect is None,
    )
    show_qc = st.checkbox(
        "🧪 QC — กล้องข้อมูลขาด", False,
        key="layer_qc", disabled=qc is None,
    )

    st.header("ข้อมูลจาก api/")
    show_pm25 = st.checkbox(
        "🌫 PM2.5 — ฝุ่น (μg/m³)", False,
        key="layer_pm25", disabled=pm25 is None,
    )
    show_traffy = st.checkbox(
        "📣 Traffy — จุดแจ้งปัญหา", False,
        key="layer_traffy", disabled=traffy is None,
    )
    show_districts = st.checkbox(
        "🗺 Districts — เขต + ประชากร", False,
        key="layer_districts", disabled=districts is None,
    )
    show_roads = st.checkbox(
        "🛣 Roads — ถนน OSM", False,
        key="layer_roads", disabled=roads is None,
    )
    show_poi = st.checkbox(
        "📍 POI — สถานที่ OSM", False,
        key="layer_poi", disabled=poi is None,
    )
    show_transit = st.checkbox(
        "🚌 Transport — ป้าย GTFS", False,
        key="layer_transit", disabled=stops is None,
    )

    missing = []
    if not has_weather:
        missing.append("อากาศ → `python fetch_weather.py`")
    if pm25 is None:
        missing.append("PM2.5 → `python api/collect_pm25.py`")
    if districts is None:
        missing.append("เขต → `python api/collect_additional_data.py --only district`")
    if roads is None or poi is None:
        missing.append("ถนน/POI → `python api/collect_additional_data.py --only osm`")
    if stops is None:
        missing.append("GTFS → `python api/collect_public_transport.py`")
    if traffy is None:
        missing.append("Traffy → `python api/collect_traffy.py`")
    if missing:
        st.caption("ยังไม่มีข้อมูล:\n\n- " + "\n- ".join(missing))

    st.divider()
    st.header("ตัวกรอง")
    hour_range = st.slider("ช่วงชั่วโมงของวัน", 0, 23, (0, 23), help="เลื่อนดูรถติดช่วงเช้า/เย็น")
    all_dates = sorted(ch["date"].unique())
    picked_dates = st.multiselect("วันที่", all_dates, default=all_dates[-7:])
    rain_only = st.checkbox(
        "เอาเฉพาะชั่วโมงที่ฝนตก", False, disabled=not has_weather,
    )
    st.divider()
    zoom = st.slider("ซูม", 9.0, 13.0, BANGKOK["zoom"], step=0.1)
    pitch = st.slider("เอียงแผนที่", 0, 60, 30, step=5)
    map_style = st.radio("แผนที่ฐาน", ["light", "dark"], horizontal=True)
    st.caption("gold: build_gold.py · อากาศ: fetch_weather.py · API: api/*.py")

# ---------------------------------------------------------------- filter
mask = ch["hour_of_day"].between(*hour_range) & ch["date"].isin(picked_dates or all_dates)
if rain_only and has_weather:
    mask &= ch["is_rain"]
df = ch.loc[mask]

if df.empty:
    st.info("ไม่มีข้อมูลในช่วงที่เลือก ลองขยายช่วงชั่วโมงหรือเพิ่มวันที่")
    st.stop()

agg_spec = {
    "frames": ("frames", "sum"),
    "vehicles": ("vehicles", "sum"),
    "vpf": ("vehicles_per_frame", "mean"),
    "lat": ("lat", "first"),
    "lon": ("lon", "first"),
}
if "location" in df.columns:
    agg_spec["location"] = ("location", "first")
if has_weather:
    agg_spec["rain"] = ("precipitation_mm", "mean")
    agg_spec["temp"] = ("temp_c", "mean")
    agg_spec["rain_share"] = ("is_rain", "mean")
if "humidity_pct" in df.columns:
    agg_spec["humidity"] = ("humidity_pct", "mean")

agg = df.groupby("camera_id", as_index=False).agg(**agg_spec)
agg = agg.sort_values("vpf", ascending=False).reset_index(drop=True)
agg["rank"] = range(1, len(agg) + 1)

# PM2.5 ของช่วงที่เลือก (สถานีอาจไม่ครอบวันที่เดียวกับกล้อง -> pm = None)
pm = None
if pm25 is not None:
    pm = pm25[
        pm25["hour"].dt.hour.between(*hour_range)
        & pm25["hour"].dt.date.isin(picked_dates or all_dates)
    ].copy()
    if pm.empty:
        pm = None

# Traffy ของช่วงวันที่เลือก (ถ้าไม่มี timestamp -> แสดงทุกจุด)
tr_pts = None
if traffy is not None:
    tr_pts = traffy
    if traffy["ts"].notna().any():
        tr_pts = traffy[
            traffy["ts"].dt.hour.between(*hour_range)
            & traffy["ts"].dt.date.isin(picked_dates or all_dates)
        ].copy()
    if tr_pts.empty:
        tr_pts = None

# ---------------------------------------------------------------- KPI
c1, c2, c3, c4 = st.columns(4)
c1.metric("รถทั้งหมด (คัน)", f"{int(df['vehicles'].sum()):,}")
c2.metric("กล้องที่มีข้อมูล", f"{agg['camera_id'].nunique():,}")
c3.metric("ชั่วโมงที่บันทึก", f"{int(df['hour'].nunique()):,}")

city_dry = city_rain = None
if has_weather:
    rain_mask = df["is_rain"].astype(bool)
    city_dry = df.loc[~rain_mask, "vehicles_per_frame"].mean()
    city_rain = df.loc[rain_mask, "vehicles_per_frame"].mean()
    share = 100 * rain_mask.mean()
    c4.metric("ชั่วโมงที่ฝนตก", f"{share:.0f}%", help="สัดส่วนกล้อง-ชั่วโมงที่ฝนตก (>= 0.1 มม./ชม.)")
else:
    hourly_peak = df.groupby("hour_of_day")["vehicles"].sum()
    peak = int(hourly_peak.idxmax()) if len(hourly_peak) else 0
    c4.metric("ชั่วโมงที่หนาแน่นสุด", f"{peak:02d}:00")

st.title("🧭 Bangkok CCTV — Layered Dashboard")
subtitle = (
    f"{len(df):,} กล้อง-ชั่วโมง · {len(picked_dates) or len(all_dates)} วัน · "
    f"ชั่วโมง {hour_range[0]:02d}:00–{hour_range[1]:02d}:59 · {len(agg):,} กล้อง"
)
if has_weather and city_dry:
    change = (city_rain / city_dry - 1) * 100
    subtitle += f" · ฝนตกแล้วรถ {'เพิ่ม' if change >= 0 else 'ลด'} {abs(change):.1f}%"
st.caption(subtitle)

# ---------------------------------------------------------------- layers
layers: list[pdk.Layer] = []

if show_districts and districts is not None:
    dist_rows = districts.dropna(subset=["polygon"]).copy()

    def dist_tip(row: pd.Series) -> str:
        en, th = row.get("district"), row.get("district_th")
        label = th if isinstance(th, str) else (en if isinstance(en, str) else "")
        extra = f" · {en}" if isinstance(th, str) and isinstance(en, str) and en != th else ""
        text = f"<b>{label}</b>{extra}"
        if pd.notna(row.get("population")):
            text += f"<br/>ประชากร {int(row['population']):,} คน"
        return text

    dist_rows["tip"] = dist_rows.apply(dist_tip, axis=1)
    if "population" in districts.columns and districts["population"].notna().any():
        st.caption(
            "🗺 จับคู่ประชากรได้ "
            f"{districts.dropna(subset=['population'])['district'].nunique()}"
            f"/{districts['district'].nunique()} เขต (แปลงชื่ออังกฤษ -> ไทย)"
        )
    else:
        st.caption(
            "🗺 จับคู่ชื่อเขตกับ `api/population.csv` ไม่ได้ — แสดงขอบเขตสีเดียว"
        )
    layers.append(
        pdk.Layer(
            "PolygonLayer",
            dist_rows,
            get_polygon="polygon",
            get_fill_color="color",
            get_line_color=[90, 100, 120, 160],
            line_width_min_pixels=1,
            stroked=True,
            filled=True,
            pickable=True,
            auto_highlight=True,
        )
    )

if show_roads and roads is not None:
    roads_shown = roads.copy()
    roads_shown["tip"] = roads_shown.apply(
        lambda r: f"<b>{r['road'] or '(ไม่มีชื่อ)'}</b><br/>{r['highway']}", axis=1
    )
    layers.append(
        pdk.Layer(
            "PathLayer",
            roads_shown,
            get_path="path",
            get_color=[70, 80, 95, 150],
            width_min_pixels=1.5,
            width_max_pixels=4,
            pickable=True,
        )
    )

if show_transit and stops is not None:
    stops_shown = stops.copy()
    stops_shown["color"] = [
        MODE_COLOR.get(str(m).split("|")[0] if m else "unknown", [107, 114, 128, 190])
        for m in stops_shown["modes"]
    ]
    stops_shown["tip"] = stops_shown.apply(
        lambda r: f"<b>{r['stop'] or 'ป้าย'}</b><br/>โหมด: {r['modes']}", axis=1
    )
    layers.append(
        pdk.Layer(
            "ScatterplotLayer",
            stops_shown,
            get_position=["lon", "lat"],
            get_radius=120,
            get_fill_color="color",
            radius_min_pixels=2,
            radius_max_pixels=10,
            pickable=True,
            opacity=0.85,
        )
    )

if show_traffy and tr_pts is not None:
    complaints = tr_pts.dropna(subset=["lat", "lon"]).copy()
    if not complaints.empty:
        complaints["color"] = complaints["state"].apply(traffy_color)
        complaints["when"] = complaints["ts"].apply(
            lambda ts: f"{ts:%d/%m %H:%M}" if pd.notna(ts) else ""
        )
        complaints["tip"] = complaints.apply(
            lambda r: f"<b>{r['type'] or 'แจ้งปัญหา'}</b><br/>"
                      f"{r['state'] or ''}"
                      + (f"<br/>{r['when']}" if r["when"] else ""),
            axis=1,
        )
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                complaints,
                get_position=["lon", "lat"],
                get_radius=110,
                get_fill_color="color",
                radius_min_pixels=2,
                radius_max_pixels=8,
                pickable=True,
                opacity=0.85,
            )
        )

if show_traffy and tr_pts is None:
    st.caption(
        "ไม่มีจุด Traffy ในช่วงวันที่ที่เลือก — เปลี่ยนวันที่ หรือรัน `python api/collect_traffy.py`"
    )

if show_poi and poi is not None:
    poi_shown = poi.copy()
    poi_shown["cat"] = (
        poi_shown["poi_category"].astype(str).str.split("=").str[0].str.split(";").str[0]
    )
    poi_shown["color"] = poi_shown["cat"].map(POI_COLOR).apply(
        lambda c: c if isinstance(c, list) else [120, 120, 120, 180]
    )
    poi_shown["tip"] = poi_shown.apply(
        lambda r: f"<b>{r.get('name') or r['cat']}</b><br/>"
                  f"{r['poi_category']}<br/>{r.get('name_en') or ''}",
        axis=1,
    )
    layers.append(
        pdk.Layer(
            "ScatterplotLayer",
            poi_shown,
            get_position=["longitude", "latitude"],
            get_radius=180,
            get_fill_color="color",
            radius_min_pixels=3,
            radius_max_pixels=14,
            pickable=True,
            opacity=0.75,
        )
    )

if show_pm25 and pm is not None:
    stations = (
        pm.dropna(subset=["lat", "lon"])
        .groupby("location_id", as_index=False)
        .agg(
            station=("station", "first"),
            pm25=("pm25", "mean"),
            peak=("pm25", "max"),
            hours=("hour", "nunique"),
            lat=("lat", "first"),
            lon=("lon", "first"),
        )
    )
    if not stations.empty:
        stations["color"] = stations["pm25"].apply(pm25_level)
        stations["radius"] = 700 + 700 * (
            stations["pm25"] / max(float(stations["pm25"].max()), 1.0)
        )
        stations["tip"] = stations.apply(
            lambda r: f"<b>{r['station']}</b><br/>"
                      f"PM2.5 {r['pm25']:.1f} μg/m³ (สูงสุด {r['peak']:.1f})<br/>"
                      f"{int(r['hours'])} ชม.",
            axis=1,
        )
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                stations,
                get_position=["lon", "lat"],
                get_radius="radius",
                get_fill_color="color",
                radius_min_pixels=8,
                radius_max_pixels=42,
                pickable=True,
                opacity=0.5,
                stroked=True,
                get_line_color=[255, 255, 255, 200],
                line_width_min_pixels=1,
            )
        )
    else:
        st.caption("สถานี PM2.5 ไม่มีพิกัด lat/lon — แสดงได้แค่กราฟ/ตารางด้านล่าง")

if show_pm25 and pm is None and pm25 is not None:
    st.caption(
        "PM2.5 ไม่มีข้อมูลในช่วงวันที่ที่เลือก — ไฟล์ measurements ครอบ "
        f"{pm25['hour'].min():%d/%m}–{pm25['hour'].max():%d/%m} (เลือกวันที่ให้ตรงกับข้อมูลอากาศ)"
    )

if show_rain and has_weather:
    pts = df.dropna(subset=["lat", "lon"])[["lon", "lat", "precipitation_mm"]].copy()
    pts = pts[pts["precipitation_mm"].fillna(0) > 0]
    if not pts.empty:
        layers.append(
            pdk.Layer(
                "HeatmapLayer",
                pts,
                get_position=["lon", "lat"],
                get_weight="precipitation_mm",
                radius_pixels=60,
                intensity=1.2,
                threshold=0.05,
                color_range=[
                    [225, 240, 255], [160, 200, 250], [90, 150, 240],
                    [40, 90, 200], [20, 40, 120],
                ],
                opacity=0.7,
                pickable=False,
            )
        )

if show_temp and has_weather:
    tp = agg.dropna(subset=["lat", "lon"]).copy()
    tp["color"] = tp["temp"].apply(
        lambda t: ramp((t - 22.0) / (38.0 - 22.0), (37, 99, 235), (220, 38, 38), 175)
    )
    tp["tip"] = tp.apply(
        lambda r: f"<b>{r['camera_id']}</b>{loc_suffix(r)}<br/>"
                  f"อุณหภูมิ {r['temp']:.1f}°C · ความชื้น {r.get('humidity', float('nan')):.0f}%",
        axis=1,
    )
    layers.append(
        pdk.Layer(
            "ScatterplotLayer",
            tp,
            get_position=["lon", "lat"],
            get_radius=700,
            get_fill_color="color",
            pickable=True,
            opacity=0.55,
        )
    )

if show_traffic and not agg.empty:
    vmax = float(agg["vpf"].max() or 1)
    tr = agg.dropna(subset=["lat", "lon"]).copy()
    if not tr.empty:
        tr["radius"] = 220 + 1000 * (tr["vpf"] / vmax)
        tr["color"] = tr["vpf"].apply(lambda v: ramp(v / vmax, (46, 134, 222), (228, 87, 46)))
        tr["tip"] = tr.apply(
            lambda r: f"<b>{r['camera_id']}</b>{loc_suffix(r)}<br/>"
                      f"รถ/เฟรม {r['vpf']:.1f} · รวม {int(r['vehicles']):,} คัน · อันดับ {r['rank']}",
            axis=1,
        )
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                tr,
                get_position=["lon", "lat"],
                get_radius="radius",
                get_fill_color="color",
                radius_min_pixels=4,
                radius_max_pixels=48,
                pickable=True,
                opacity=0.75,
                stroked=True,
                get_line_color=[255, 255, 255, 110],
            )
        )

if show_effect and rain_effect is not None:
    eff = rain_effect[rain_effect["camera_id"].astype(str) != "ALL"].copy()
    eff["camera_id"] = eff["camera_id"].astype(str)
    eff["delta"] = pd.to_numeric(eff["delta_pct"], errors="coerce")
    eff = eff.dropna(subset=["delta"]).merge(
        cams[["camera_id", "lat", "lon"]], on="camera_id", how="left"
    ).dropna(subset=["lat", "lon"])
    if not eff.empty:
        dmax = max(1.0, float(eff["delta"].abs().max()))
        eff["elev"] = eff["delta"].abs() / dmax * 4000
        eff["color"] = eff["delta"].apply(
            lambda d: [220, 38, 38, 190] if d >= 0 else [22, 163, 74, 190]
        )
        eff["tip"] = eff.apply(
            lambda r: f"<b>{r['camera_id']}</b><br/>"
                      f"ฝนตกแล้วรถ {'เพิ่ม' if r['delta'] >= 0 else 'ลด'} "
                      f"{abs(r['delta']):.1f}%<br/>"
                      f"แห้ง {r['dry_vpf']:.1f} → ฝน {r['rain_vpf']:.1f} คัน/เฟรม<br/>"
                      f"ชั่วโมงฝน {int(r['rain_hours'])}/{int(r['total_hours'])}",
            axis=1,
        )
        layers.append(
            pdk.Layer(
                "ColumnLayer",
                eff,
                get_position=["lon", "lat"],
                get_elevation="elev",
                elevation_scale=1,
                radius=200,
                get_fill_color="color",
                pickable=True,
                auto_highlight=True,
            )
        )

if show_qc and qc is not None:
    qc = qc.assign(camera_id=qc["camera_id"].astype(str))
    bad = qc[qc["status"].isin(STATUS_COLOR)].merge(
        cams[["camera_id", "lat", "lon"]], on="camera_id", how="left"
    ).dropna(subset=["lat", "lon"])
    if not bad.empty:
        bad["color"] = bad["status"].map(STATUS_COLOR)
        bad["tip"] = bad.apply(
            lambda r: f"<b>{r['camera_id']}</b> · {r['status']}<br/>"
                      f"coverage {r['coverage_pct']:.0f}% · ขาด {int(r['missing_hours'])} ชม.",
            axis=1,
        )
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                bad,
                get_position=["lon", "lat"],
                get_radius=650,
                get_fill_color=[0, 0, 0, 0],
                get_line_color="color",
                line_width_min_pixels=3,
                stroked=True,
                filled=False,
                pickable=True,
            )
        )

if not layers:
    st.info("เลือกชั้นข้อมูลอย่างน้อย 1 ชั้นจาก sidebar")
else:
    st.pydeck_chart(
        pdk.Deck(
            layers=layers,
            initial_view_state=pdk.ViewState(
                latitude=BANGKOK["lat"], longitude=BANGKOK["lon"],
                zoom=zoom, pitch=pitch,
            ),
            tooltip={"html": "{tip}"},
            map_style=map_style,
        ),
        width="stretch",
    )
    legend = []
    if show_districts:
        legend.append("พื้นที่เขต: สีเข้ม = ประชากรมาก")
    if show_roads:
        legend.append("เส้นเทา: ถนน OSM (100 ม. รอบกล้อง)")
    if show_transit:
        legend.append("จุดเล็ก: ป้าย GTFS (ส้ม = bus · น้ำเงิน = rail · ฟ้า = ferry)")
    if show_traffy:
        legend.append("จุด Traffy: เขียว = เสร็จสิ้น · เหลือง = กำลังทำ · แดง = ยังไม่เริ่ม")
    if show_poi:
        legend.append("จุด: POI (ม่วง = amenity · ชมพู = shop · ฟ้า = transport)")
    if show_pm25:
        legend.append("จุด PM2.5: เขียว ≤15 · เหลือง 16–37 · ส้ม 38–75 · แดง >75 μg/m³")
    if show_rain:
        legend.append("heatmap ฟ้า: ปริมาณฝน (มม./ชม.)")
    if show_temp:
        legend.append("วงกลมใหญ่: น้ำเงิน = เย็น → แดง = ร้อน")
    if show_traffic:
        legend.append("วงกลม: น้ำเงิน = รถน้อย → แดง = รถหนาแน่น")
    if show_effect:
        legend.append("แท่ง 3D: แดง = ฝนตกแล้วรถเพิ่ม · เขียว = ลด")
    if show_qc:
        legend.append("วงแหวน: ส้ม = warn · แดง = critical (ข้อมูลขาด)")
    if legend:
        st.caption(" · ".join(legend))

# ---------------------------------------------------------------- charts
st.divider()
g1, g2 = st.columns(2)

hour_spec = {"vpf": ("vehicles_per_frame", "mean"), "vehicles": ("vehicles", "sum")}
if has_weather:
    hour_spec["rain"] = ("precipitation_mm", "mean")
    hour_spec["temp"] = ("temp_c", "mean")
hourly = df.groupby("hour", as_index=False).agg(**hour_spec).sort_values("hour")

with g1:
    st.subheader("รถ vs ฝน ตามเวลา")
    if has_weather and alt is not None and len(hourly) > 1:
        base = alt.Chart(hourly)
        rain_bars = base.mark_bar(opacity=0.35, color="#4c78a8").encode(
            x=alt.X("hour:T", title=None),
            y=alt.Y("rain:Q", title="ฝน (มม./ชม.)"),
        )
        vpf_line = base.mark_line(color="#e4572e", strokeWidth=2.2).encode(
            x="hour:T",
            y=alt.Y("vpf:Q", title="คัน/เฟรม"),
        )
        st.altair_chart(
            (rain_bars + vpf_line).resolve_scale(y="independent").properties(height=300),
            width="stretch",
        )
        st.caption("แท่ง = ฝนเฉลี่ยรายชั่วโมง (ทุกกล้อง) · เส้น = ความหนาแน่นรถเฉลี่ย")
    else:
        st.line_chart(hourly.set_index("hour")[["vpf"]], height=300, color="#e4572e")
        st.caption("ยังไม่มีข้อมูลอากาศ — แสดงเฉพาะความหนาแน่นรถ (รัน fetch_weather.py เพื่อเพิ่มชั้นฝน)")

with g2:
    if has_weather:
        st.subheader("ความชื้น/อุณหภูมิ ตามเวลา")
        if alt is not None and len(hourly) > 1:
            base = alt.Chart(hourly)
            temp_line = base.mark_line(color="#f59e0b", strokeWidth=2).encode(
                x=alt.X("hour:T", title=None),
                y=alt.Y("temp:Q", title="อุณหภูมิ (°C)"),
            )
            if "humidity_pct" in df.columns:
                hum = df.groupby("hour", as_index=False)["humidity_pct"].mean()
                hum_line = alt.Chart(hum).mark_line(
                    color="#2563eb", strokeWidth=1.6, strokeDash=[5, 4]
                ).encode(x="hour:T", y=alt.Y("humidity_pct:Q", title="ความชื้น (%)"))
                chart = (temp_line + hum_line).resolve_scale(y="independent")
            else:
                chart = temp_line
            st.altair_chart(chart.properties(height=300), width="stretch")
        else:
            st.line_chart(hourly.set_index("hour")[["temp"]], height=300, color="#f59e0b")
        st.caption("เส้นทึบ = อุณหภูมิ · เส้นประ = ความชื้นสัมพัทธ์")
    else:
        st.subheader("โปรไฟล์รายชั่วโมง (24 ชม.)")
        prof = df.groupby("hour_of_day", as_index=False)["vehicles"].sum()
        prof = prof.set_index("hour_of_day").reindex(range(24)).fillna(0)
        prof.index.name = "ชั่วโมง"
        st.bar_chart(prof, height=300, color="#2e86ab")
        st.caption("รวมทุกวันที่เลือก — ใช้หาช่วง rush hour")

if pm is not None and len(pm):
    st.divider()
    st.subheader("🌫 PM2.5 รายชั่วโมง (เฉลี่ยทุกสถานี)")
    city_pm = (
        pm.groupby("hour", as_index=False)
        .agg(pm25=("pm25", "mean"), stations=("station", "nunique"))
        .sort_values("hour")
    )
    if alt is not None and len(city_pm) > 1:
        line = alt.Chart(city_pm).mark_line(color="#7c3aed", strokeWidth=2.2).encode(
            x=alt.X("hour:T", title=None),
            y=alt.Y("pm25:Q", title="PM2.5 (μg/m³)"),
        )
        rules = alt.Chart(
            pd.DataFrame({"y": PM25_STEPS[:2], "label": ["15", "37"]})
        ).mark_rule(strokeDash=[4, 4], color="#9ca3af").encode(y="y:Q")
        st.altair_chart((line + rules).properties(height=260), width="stretch")
    else:
        st.line_chart(city_pm.set_index("hour")[["pm25"]], height=260, color="#7c3aed")
    st.caption(
        f"{int(city_pm['stations'].max())} สถานี · เส้นประ = 15 และ 37 μg/m³ "
        "(เกณฑ์ค่าเฉลี่ยรายวันของไทย) · ค่าเป็น μg/m³ ตามหน่วยในไฟล์ measurements"
    )

if traffy is not None:
    st.divider()
    st.subheader("📣 Traffy — จำนวนจุดแจ้งปัญหา แยกตามประเภท/สถานะ")
    base = tr_pts if tr_pts is not None else traffy
    if tr_pts is None and traffy["ts"].notna().any():
        st.caption("ไม่มีจุด Traffy ในช่วงวันที่ที่เลือก — ตัวเลขด้านล่างเป็นภาพรวมทั้งไฟล์")

    # API ปัจจุบันไม่คืนฟิลด์ type แล้ว -> ใช้สถานะแทนเพื่อไม่ให้กราฟว่าง
    has_type = base["type"].notna().any()
    if has_type:
        by_type = base["type"].fillna("(ไม่ระบุ)").value_counts()
    else:
        by_type = base["state"].fillna("(ไม่ระบุ)").value_counts()
    by_state = base["state"].fillna("(ไม่ระบุ)").value_counts()
    span = ""
    if base["ts"].notna().any():
        span = f" · {base['ts'].min():%d/%m %H:%M} – {base['ts'].max():%d/%m %H:%M}"
    st.caption(f"รวม {len(base):,} จุด{span}")

    def count_chart(counts: pd.Series, color: str):
        frame = counts.rename_axis("label").reset_index(name="n")
        return (
            alt.Chart(frame)
            .mark_bar(color=color)
            .encode(
                x=alt.X("n:Q", title="จำนวนจุด"),
                y=alt.Y("label:N", sort="-x", title=None, axis=alt.Axis(labelLimit=220)),
                tooltip=[alt.Tooltip("label:N", title="กลุ่ม"), alt.Tooltip("n:Q", title="จุด")],
            )
            .properties(height=max(180, 24 * max(len(counts), 1)))
        )

    t1, t2 = st.columns(2)
    with t1:
        label = "ตามประเภท" if has_type else "ตามสถานะ (API ไม่คืน type)"
        st.markdown(f"**{label}** ({by_type.size} กลุ่ม)")
        if alt is not None:
            st.altair_chart(count_chart(by_type, "#e11d48"), width="stretch")
        else:
            st.bar_chart(by_type, horizontal=True, color="#e11d48")
    with t2:
        st.markdown(f"**ตามสถานะ** ({by_state.size} สถานะ)")
        if alt is not None:
            st.altair_chart(count_chart(by_state, "#f59e0b"), width="stretch")
        else:
            st.bar_chart(by_state, horizontal=True, color="#f59e0b")

    ranked = by_type.rename("จำนวนจุด").reset_index().rename(
        columns={"index": "ประเภท" if has_type else "สถานะ"}
    )
    st.dataframe(ranked, hide_index=True, width="stretch", height=min(320, 30 * len(ranked) + 40))
    st.caption(
        "นับเฉพาะจุดที่โหลดได้ (มี lat/lon) · สถานะตามฟิลด์ `state` ของ Traffy Fondue"
        + (" · API ไม่คืน `type` จึงสรุปตามสถานะแทน" if not has_type else "")
    )

# ---------------------------------------------------------------- tables
if has_weather and rain_effect is not None and show_effect:
    st.divider()
    st.subheader("ผลของฝนต่อความหนาแน่นรถ (ทั้งช่วงข้อมูล)")
    eff = rain_effect.copy()
    eff["abs_delta"] = pd.to_numeric(eff["delta_pct"], errors="coerce").abs()
    top = eff.sort_values("abs_delta", ascending=False).head(10).drop(columns="abs_delta")
    top = top.rename(columns={
        "camera_id": "กล้อง", "rain_hours": "ชั่วโมงฝน",
        "total_hours": "ชั่วโมงทั้งหมด", "dry_vpf": "คัน/เฟรม (แห้ง)",
        "rain_vpf": "คัน/เฟรม (ฝน)", "delta_pct": "เปลี่ยน (%)",
    })
    st.dataframe(top, hide_index=True, width="stretch", height=380)
    st.caption("ALL = ภาพรวมทั้งเมือง · ค่าบวก = ฝนตกแล้วรถหนาแน่นขึ้น")

if qc is not None and show_qc:
    st.divider()
    st.subheader("คุณภาพข้อมูลกล้อง (QC)")
    counts = qc["status"].value_counts().to_dict()
    st.caption(" · ".join(f"{k}={v}" for k, v in counts.items()))
    bad = qc[qc["status"].isin(STATUS_COLOR)].sort_values("coverage_pct")
    st.dataframe(
        bad[["camera_id", "location", "status", "coverage_pct", "missing_hours", "sampled_pct"]]
        if "location" in qc.columns
        else bad[["camera_id", "status", "coverage_pct", "missing_hours"]],
        hide_index=True,
        width="stretch",
        height=min(400, 26 * len(bad) + 40),
    )

st.divider()
st.subheader(f"Top {min(25, len(agg))} กล้องที่หนาแน่นสุด")
show = agg.head(25)[
    [c for c in ("rank", "camera_id", "location", "vpf", "vehicles", "rain", "temp") if c in agg.columns]
].copy()
show = show.rename(columns={
    "rank": "อันดับ", "camera_id": "กล้อง", "location": "สถานที่",
    "vpf": "คัน/เฟรม", "vehicles": "รวม (คัน)",
    "rain": "ฝน (มม./ชม.)", "temp": "อุณหภูมิ (°C)",
})
st.dataframe(
    show,
    hide_index=True,
    width="stretch",
    height=460,
    column_config={
        "คัน/เฟรม": st.column_config.ProgressColumn(
            "คัน/เฟรม", min_value=0, max_value=float(show["คัน/เฟรม"].max() or 1), format="%.1f"
        ),
        "รวม (คัน)": st.column_config.NumberColumn(format="%d"),
    },
)

# ---------------------------------------------------------------- API summary
st.divider()
st.subheader("ข้อมูลจาก api/ ที่โหลดได้")
def show_path(path: Path | None, fallback: str) -> str:
    return str(path).replace("\\", "/") if path else fallback


sources = [
    (show_path(coords_path, "api/camera_coordinates.csv"), coords, "พิกัดกล้อง (เติมค่าที่ขาดใน gold)"),
    (show_path(population_path, "api/population.csv"), population, "ประชากร 50 เขต ปี 2025"),
    ("api/pm25_station_catalog.csv", None, "รายชื่อสถานี PM2.5"),
    (show_path(pm25_path, "pm25_station_measurements.csv"), pm25, "ฝุ่นรายสถานี-ชั่วโมง"),
    (show_path(district_path, "districts.geojson"), districts, "ขอบเขตเขต (polygon)"),
    (show_path(roads_path, "road_info.csv"), roads, "ถนน OSM รอบกล้อง"),
    (show_path(poi_path, "poi.csv"), poi, "สถานที่ OSM รอบกล้อง"),
    (show_path(stops_path, "public_transport_stops.csv"), stops, "ป้าย GTFS + โหมด"),
    (show_path(traffy_path, "traffy_points.csv"), traffy, "จุดแจ้งปัญหา Traffy Fondue"),
    (show_path(weather_path, "weather.csv"), extra_weather, "อากาศจาก API (สำรอง gold)"),
]
rows = []
for label, data, note in sources:
    if data is None:
        rows.append({"ไฟล์": label, "แถว": "–", "ใช้ทำอะไร": note, "สถานะ": "ไม่มีไฟล์"})
    else:
        rows.append({"ไฟล์": label, "แถว": f"{len(data):,}", "ใช้ทำอะไร": note, "สถานะ": "✓"})
st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
st.caption(
    "ชั้นข้อมูล: camera_hour (gold) · อากาศ: Open-Meteo (fetch_weather.py) · PM2.5: Air4Thai/OpenAQ "
    "(api/collect_pm25.py) · เขต/ถนน/POI: ArcGIS + OSM (api/collect_additional_data.py) · "
    "ป้าย: Namtang GTFS (api/collect_public_transport.py) · "
    "Traffy: publicapi.traffy.in.th (api/collect_traffy.py)"
)
