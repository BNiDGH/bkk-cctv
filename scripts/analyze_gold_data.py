#!/usr/bin/env python3
"""Analyze available CCTV gold/dashboard tables and write an offline HTML report.

Run after the gold layer exists:
    python scripts/analyze_gold_data.py

Default output: output/gold_dashboard_analysis.html
Optional destination:
    python scripts/analyze_gold_data.py --output output/traffic_review.html

This script reads local files only. It does not fetch data, rerun detection, alter
Parquet/CSV inputs, or stage/commit/push anything to GitHub.
"""

from __future__ import annotations

import argparse
import html
import json
import math
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path) -> pd.DataFrame | None:
    if not path.exists():
        return None
    try:
        if path.suffix.lower() == ".parquet":
            return pd.read_parquet(path)
        if path.suffix.lower() == ".csv":
            return pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    except Exception as exc:
        print(f"[warning] Could not read {path.relative_to(ROOT)}: {exc}")
    return None


def find_first(paths: list[Path]) -> tuple[pd.DataFrame | None, Path | None]:
    for path in paths:
        if path.exists():
            return load(path), path
    return None, None


def number(value, digits: int = 1) -> str:
    try:
        if pd.isna(value):
            return "n/a"
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "n/a"


def integer(value) -> str:
    try:
        if pd.isna(value):
            return "n/a"
        return f"{int(value):,}"
    except (TypeError, ValueError, OverflowError):
        return "n/a"


def safe(value) -> str:
    return html.escape(str(value))


def table(headers: list[str], rows: list[list], empty: str = "No data available.") -> str:
    if not rows:
        return f'<div class="empty">{safe(empty)}</div>'
    th = "".join(f"<th>{safe(label)}</th>" for label in headers)
    body = "".join("<tr>" + "".join(f"<td>{safe(value)}</td>" for value in row) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def hourly_data() -> tuple[pd.DataFrame | None, str | None]:
    """Prefer dashboard camera-hour data; aggregate raw detections if needed."""
    path = ROOT / "data/gold/camera_hour.parquet"
    frame = load(path)
    if frame is not None and {"camera_id", "hour"} <= set(frame.columns):
        frame = frame.copy()
        frame["hour"] = pd.to_datetime(frame["hour"], errors="coerce")
        if "frames" not in frame:
            frame["frames"] = 1
        frame["frames"] = pd.to_numeric(frame["frames"], errors="coerce").fillna(0)
        if "vehicles" in frame:
            frame["vehicles"] = pd.to_numeric(frame["vehicles"], errors="coerce").fillna(0)
        elif "vehicles_per_frame" in frame:
            frame["vehicles"] = pd.to_numeric(frame["vehicles_per_frame"], errors="coerce").fillna(0) * frame["frames"]
        else:
            return None, "data/gold/camera_hour.parquet (missing vehicles and vehicles_per_frame)"
        frame = frame.dropna(subset=["camera_id", "hour"])
        frame["camera_id"] = frame["camera_id"].astype(str).str.strip()
        if "is_rain" in frame:
            frame["rain"] = frame["is_rain"].astype("boolean").fillna(False).astype(bool)
        elif "precipitation_mm" in frame:
            frame["rain"] = pd.to_numeric(frame["precipitation_mm"], errors="coerce").ge(0.1)
        else:
            frame["rain"] = None
        if "location" not in frame:
            frame["location"] = ""
        return frame, str(path.relative_to(ROOT))

    counts_path = ROOT / "data/silver/counts.parquet"
    counts = load(counts_path)
    if counts is None or not {"camera_id", "ts", "n_vehicles"} <= set(counts.columns):
        return None, None
    counts = counts.copy()
    counts["hour"] = pd.to_datetime(counts["ts"], errors="coerce").dt.floor("h")
    counts["vehicles"] = pd.to_numeric(counts["n_vehicles"], errors="coerce").fillna(0)
    counts = counts.dropna(subset=["camera_id", "hour"])
    counts["frames"] = 1
    counts["camera_id"] = counts["camera_id"].astype(str).str.strip()
    aggregated = counts.groupby(["camera_id", "hour"], as_index=False).agg(
        frames=("frames", "sum"), vehicles=("vehicles", "sum")
    )
    aggregated["rain"] = None
    aggregated["location"] = ""
    return aggregated, str(counts_path.relative_to(ROOT)) + " (aggregated to camera-hour)"


def read_optional_inputs() -> tuple[dict[str, tuple[pd.DataFrame | None, Path | None]], list[list[str]]]:
    specs = {
        "Population": [ROOT / "api/population.csv"],
        "Camera coordinates": [ROOT / "api/camera_coordinates.csv"],
        "PM2.5": [ROOT / "data/silver/api/pm25_station_hour.parquet", ROOT / "api/results/pm25_station_measurements.csv"],
        "Traffy": [ROOT / "data/silver/api/traffy_points.parquet", ROOT / "api/results/traffy_points.csv"],
        "Roads": [ROOT / "data/silver/api/roads.parquet", ROOT / "additional_data/road_info.csv"],
        "Places (POI)": [ROOT / "data/silver/api/poi.parquet", ROOT / "additional_data/poi.csv"],
        "Transit stops": [ROOT / "data/silver/api/transit_stops.parquet", ROOT / "api/results/public_transport_stops.csv"],
    }
    sources: dict[str, tuple[pd.DataFrame | None, Path | None]] = {}
    inventory: list[list[str]] = []
    for name, paths in specs.items():
        data, path = find_first(paths)
        sources[name] = (data, path)
        inventory.append([name, str(path.relative_to(ROOT)) if path else "Not found", integer(len(data)) if data is not None else "-"])
    return sources, inventory


def optional_layer_summary(name: str, data: pd.DataFrame | None) -> list[list[str]]:
    if data is None:
        return [["Status", "Unavailable"]]
    rows = [["Rows loaded", integer(len(data))]]
    if name == "Population":
        if "district" in data:
            rows.append(["Districts", integer(data["district"].nunique())])
        if "year" in data:
            rows.append(["Years", ", ".join(sorted(data["year"].dropna().astype(str).unique()))])
        if "population" in data:
            vals = pd.to_numeric(data["population"], errors="coerce")
            rows.append(["Residents total", integer(vals.sum())])
    elif name == "Camera coordinates":
        if "camera_id" in data:
            rows.append(["Unique camera IDs", integer(data["camera_id"].astype(str).str.strip().nunique())])
    elif name == "PM2.5":
        val = next((c for c in ("pm25", "value") if c in data), None)
        if val:
            values = pd.to_numeric(data[val], errors="coerce")
            rows.extend([["Mean (ug/m3)", number(values.mean())], ["95th percentile", number(values.quantile(.95))], ["Maximum", number(values.max())]])
        station = next((c for c in ("station", "location_id") if c in data), None)
        if station:
            rows.append(["Stations", integer(data[station].nunique())])
    elif name == "Traffy":
        for col in ("type", "state", "district"):
            if col in data:
                rows.append([f"Distinct {col}", integer(data[col].nunique())])
    elif name in ("Roads", "Places (POI)"):
        for col in ("highway", "poi_category", "camera_id"):
            if col in data:
                rows.append([f"Distinct {col}", integer(data[col].nunique())])
    elif name == "Transit stops":
        if "transport_modes" in data:
            rows.append(["Mode labels", integer(data["transport_modes"].nunique())])
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Create an interactive HTML analysis from gold and dashboard data.")
    parser.add_argument("--output", type=Path, default=ROOT / "output/gold_dashboard_analysis.html")
    args = parser.parse_args()
    output = args.output if args.output.is_absolute() else ROOT / args.output

    hour_data_frame, traffic_source = hourly_data()
    sources, inventory = read_optional_inputs()
    hot = load(ROOT / "data/gold/hotspot.parquet")
    qc = load(ROOT / "data/gold/qc_camera.parquet")
    rain_effect = load(ROOT / "data/gold/rain_effect.parquet")
    daily = load(ROOT / "data/gold/daily.parquet")
    hour_profile = load(ROOT / "data/gold/hour_profile.parquet")
    hour_series = load(ROOT / "data/gold/hour_series.parquet")

    records: list[dict] = []
    traffic_kpis = None
    initial_summary = "Gold camera-hour data were not found. Run the project data pipeline on the machine with the image archive, then run this analysis helper again."
    if hour_data_frame is not None and not hour_data_frame.empty:
        frame = hour_data_frame.copy()
        frame["date"] = frame["hour"].dt.strftime("%Y-%m-%d")
        frame["hour_of_day"] = frame["hour"].dt.hour
        for row in frame.itertuples(index=False):
            val = getattr(row, "rain", None)
            if val is not None and pd.notna(val):
                rain = bool(val)
            else:
                rain = None
            records.append({
                "camera_id": str(row.camera_id),
                "location": str(getattr(row, "location", "") or ""),
                "date": str(row.date),
                "hour": int(row.hour_of_day),
                "frames": float(row.frames or 0),
                "vehicles": float(row.vehicles or 0),
                "rain": rain,
            })
        total_frames = frame["frames"].sum()
        total_vehicles = frame["vehicles"].sum()
        camera_count = frame["camera_id"].nunique()
        traffic_kpis = {
            "rows": len(frame), "cameras": int(camera_count), "frames": float(total_frames),
            "vehicles": float(total_vehicles), "rate": float(total_vehicles / total_frames) if total_frames else None,
            "start": frame["hour"].min().strftime("%Y-%m-%d %H:%M"),
            "end": frame["hour"].max().strftime("%Y-%m-%d %H:%M"),
            "dates": sorted(frame["date"].dropna().unique().tolist()),
            "rain_available": any(r["rain"] is not None for r in records),
        }
        initial_summary = (
            f"Loaded {len(frame):,} camera-hour observations from {safe(traffic_kpis['start'])} to {safe(traffic_kpis['end'])}. "
            f"The overall pooled rate is {number(traffic_kpis['rate'])} vehicle detections per sampled frame."
        )

    qc_rows = []
    qc_summary = "No qc_camera.parquet was found."
    if qc is not None and "status" in qc:
        qc_summary = ", ".join(f"{safe(k)}: {integer(v)}" for k, v in qc["status"].fillna("missing").value_counts().items())
        qc_cols = [c for c in ("camera_id", "status", "coverage_pct", "missing_hours", "sampled_pct") if c in qc]
        worst = qc.sort_values("coverage_pct", ascending=True, na_position="first").head(12)
        qc_rows = [[r.get(c, "") for c in qc_cols] for r in worst.to_dict("records")]
    qc_headers = [c.replace("_", " ").title() for c in (qc_cols if qc_rows else [])]

    hot_rows = []
    if hot is not None:
        columns = [c for c in ("traffic_rank", "camera_id", "vehicles_per_frame", "frames", "peak_hour", "z_score", "share_pct") if c in hot]
        for row in hot.sort_values("traffic_rank" if "traffic_rank" in hot else hot.columns[0]).head(15).to_dict("records"):
            hot_rows.append([number(row.get(c), 2) if c in {"vehicles_per_frame", "z_score", "share_pct"} else integer(row.get(c)) if c in {"traffic_rank", "frames", "peak_hour"} else row.get(c, "") for c in columns])
    hot_headers = [c.replace("_", " ").title() for c in (columns if hot_rows else [])]

    daily_rows: list[list] = []
    if daily is not None:
        dcols = [c for c in ("day", "cameras_reporting", "frames", "vehicles", "vehicles_per_frame") if c in daily]
        for row in daily.sort_values("day").to_dict("records"):
            daily_rows.append([number(row.get(c), 2) if c == "vehicles_per_frame" else row.get(c, "") if c == "day" else integer(row.get(c)) for c in dcols])
    daily_headers = [c.replace("_", " ").title() for c in (dcols if daily_rows else [])]

    profile_rows: list[list] = []
    if hour_profile is not None:
        prof = hour_profile.copy()
        if "avg_vehicles" in prof and "frames" in prof and "hour_of_day" in prof:
            prof["frames"] = pd.to_numeric(prof["frames"], errors="coerce").fillna(0)
            prof["avg_vehicles"] = pd.to_numeric(prof["avg_vehicles"], errors="coerce")
            prof["weighted_detections"] = prof["avg_vehicles"] * prof["frames"]
            grouped = prof.groupby("hour_of_day", as_index=False).agg(
                frames=("frames", "sum"), weighted_detections=("weighted_detections", "sum")
            )
            grouped["weighted_rate"] = grouped["weighted_detections"].div(grouped["frames"].replace(0, math.nan))
            profile_rows = [[f"{int(r.hour_of_day):02d}:00", integer(r.frames), number(r.weighted_rate, 2)] for r in grouped.itertuples()]
    elif hour_series is not None and "hour" in hour_series:
        hs = hour_series.copy()
        hs["hour"] = pd.to_datetime(hs["hour"], errors="coerce")
        if "vehicles_per_frame" in hs:
            hs["hour_of_day"] = hs["hour"].dt.hour
            grouped = hs.groupby("hour_of_day", as_index=False).agg(rate=("vehicles_per_frame", "mean"), frames=("frames", "sum") if "frames" in hs else ("vehicles_per_frame", "count"))
            profile_rows = [[f"{int(r.hour_of_day):02d}:00", integer(r.frames), number(r.rate, 2)] for r in grouped.itertuples()]

    rain_row = None
    if rain_effect is not None and "camera_id" in rain_effect:
        all_data = rain_effect[rain_effect["camera_id"].astype(str).str.upper().eq("ALL")]
        if not all_data.empty:
            rain_row = all_data.iloc[0].to_dict()

    if rain_row:
        rain_summary = (
            f"Dry periods: {number(rain_row.get('dry_vpf'))} detections/frame; "
            f"rain periods: {number(rain_row.get('rain_vpf'))}; "
            f"difference: {number(rain_row.get('delta_pct'))}%."
        )
    elif traffic_kpis and traffic_kpis["rain_available"]:
        rain_summary = "Rain labels are available in camera-hour data. Use the rain-only filter to compare the selected period."
    else:
        rain_summary = "No joined weather/rain data are available in the loaded gold table."

    optional_cards = []
    for name, (data, path) in sources.items():
        stats = optional_layer_summary(name, data)
        detail = "<br>".join(f"<b>{safe(k)}:</b> {safe(v)}" for k, v in stats)
        src = str(path.relative_to(ROOT)) if path else "No local source file"
        optional_cards.append(f'<article class="mini"><h3>{safe(name)}</h3><div class="small">{safe(src)}</div><p>{detail}</p></article>')

    dates = [] if traffic_kpis is None else traffic_kpis["dates"]
    min_date = dates[0] if dates else ""
    max_date = dates[-1] if dates else ""
    dataset_json = json.dumps(records, ensure_ascii=False, separators=(",", ":"))
    dataset_json = dataset_json.replace("<", "\\u003c").replace("&", "\\u0026")
    generated = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%d %B %Y, %H:%M ICT")

    if traffic_kpis:
        kpis_html = f'''<div class="kpis"><div class="kpi"><strong id="kpi-detections">-</strong><span>detections in selected sample</span></div>
<div class="kpi"><strong id="kpi-frames">-</strong><span>sampled frames</span></div><div class="kpi"><strong id="kpi-rate">-</strong><span>detections per frame</span></div>
<div class="kpi"><strong id="kpi-cameras">-</strong><span>cameras reporting</span></div></div>'''
        filter_html = f'''<div class="filters"><label>From <input id="date-from" type="date" value="{safe(min_date)}"></label>
<label>To <input id="date-to" type="date" value="{safe(max_date)}"></label><label>Hour range <select id="hour-from">{''.join(f'<option value="{h}"'+(' selected' if h==0 else '')+f'>{h:02d}:00</option>' for h in range(24))}</select>
to <select id="hour-to">{''.join(f'<option value="{h}"'+(' selected' if h==23 else '')+f'>{h:02d}:59</option>' for h in range(24))}</select></label>
<label class="check"><input id="rain-only" type="checkbox" {'disabled' if not traffic_kpis['rain_available'] else ''}> Rain hours only</label>
<button id="reset">Reset filters</button></div>'''
    else:
        kpis_html = '<div class="empty">Gold camera-hour data are not available in this checkout. After the project pipeline builds data/gold/camera_hour.parquet, rerun this script to populate interactive traffic analysis.</div>'
        filter_html = '<div class="empty">Date/hour filters become available when camera-hour or counts data are present.</div>'

    html_doc = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bangkok CCTV Gold Data Analysis</title><style>
:root{{--ink:#18324a;--muted:#667b8d;--teal:#087e8b;--blue:#276b8e;--pale:#eaf3f5;--line:#dbe4ea;--bg:#f3f6f8;--white:#fff;--gold:#e0a32e}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 "Segoe UI",Arial,sans-serif}}header{{padding:38px max(20px,calc((100vw - 1180px)/2));background:linear-gradient(120deg,#17324d,#087e8b);color:white}}header h1{{font-size:clamp(28px,4vw,42px);line-height:1.1;margin:8px 0}}header p{{color:#e1eff2;margin:0}}.eyebrow{{font-size:12px;letter-spacing:.14em;text-transform:uppercase;font-weight:700}}main{{max-width:1180px;margin:22px auto;padding:0 18px}}section{{background:var(--white);border:1px solid var(--line);border-radius:14px;padding:22px;margin:16px 0;box-shadow:0 4px 18px #18324a0a}}h2{{font-size:21px;margin:0 0 11px}}h3{{font-size:15px;color:var(--teal);margin:16px 0 7px}}p{{margin:8px 0 12px}}.muted,.small{{color:var(--muted);font-size:13px}}.small{{font-size:11px;overflow-wrap:anywhere}}.notice{{background:#fff9eb;border-left:5px solid var(--gold);padding:14px 16px;border-radius:8px;margin:15px 0}}.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:11px;margin:16px 0}}.kpi{{background:#f5f9fa;border:1px solid var(--line);border-radius:12px;padding:15px}}.kpi strong{{display:block;font-size:25px;color:var(--teal)}}.kpi span{{color:var(--muted);font-size:12px}}.filters{{display:flex;flex-wrap:wrap;gap:12px;align-items:end;background:#f5f8fa;padding:13px;border-radius:10px}}label{{font-size:12px;font-weight:700;color:var(--muted);display:grid;gap:5px}}input,select,button{{font:inherit;border:1px solid #becbd4;border-radius:7px;background:#fff;padding:7px 9px;color:var(--ink)}}label.check{{display:flex;align-items:center;padding:9px 2px}}label.check input{{margin:0 5px 0 0}}button{{background:var(--ink);color:#fff;cursor:pointer}}.table-wrap{{overflow:auto}}table{{width:100%;border-collapse:collapse;font-size:13px}}th{{text-align:left;background:var(--ink);color:#fff;padding:9px;white-space:nowrap}}td{{padding:8px 9px;border-bottom:1px solid var(--line)}}tbody tr:nth-child(even){{background:#f7f9fa}}.empty{{border:1px dashed var(--line);padding:14px;border-radius:9px;color:var(--muted);background:#fafcfd}}.bars{{display:grid;gap:8px;margin:10px 0 15px}}.bar{{display:grid;grid-template-columns:minmax(80px,145px) 1fr minmax(60px,90px);gap:9px;align-items:center;font-size:12px}}.track{{height:11px;background:#edf2f5;border-radius:20px;overflow:hidden}}.fill{{height:100%;display:block;background:linear-gradient(90deg,#35a49e,#276b8e);border-radius:20px}}.val{{text-align:right;font-variant-numeric:tabular-nums}}.twocol{{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:16px}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px}}.mini{{background:#f7f9fa;border:1px solid var(--line);border-radius:10px;padding:13px}}.mini h3{{margin:0 0 4px}}.mini p{{font-size:12px;margin-bottom:0}}footer{{text-align:center;padding:20px;color:var(--muted);font-size:12px}}@media(max-width:600px){{main{{padding:0 10px}}section{{padding:16px}}header{{padding:28px 17px}}.bar{{grid-template-columns:80px 1fr 64px;gap:6px}}}}
@media print{{body{{background:#fff}}main{{max-width:none;margin:0;padding:0 8mm}}section{{box-shadow:none;break-inside:avoid}}header{{padding:15mm 8mm;print-color-adjust:exact}}}}
</style></head><body><header><div class="eyebrow">Bangkok CCTV · gold and dashboard data</div><h1>Traffic data analysis</h1><p>Generated {safe(generated)} · {safe(traffic_source or 'No traffic table found')}</p></header><main>
<div class="notice"><b>Interpretation:</b> vehicle values are detections visible in sampled images. They are not vehicles passing per hour. Rates below use total detections divided by sampled frames; comparisons between different camera views need care.</div>
<section><h2>Analysis controls</h2><p class="muted">Filter by local date and hour. The summary, hourly profile, and camera ranking recalculate in this page.</p>{filter_html}{kpis_html}<p id="filtered-caption" class="muted"></p></section>
<section><h2>Hourly profile</h2><p class="muted">Pooled detections per frame by hour of day, with sampled-frame volume and cameras reporting shown alongside.</p><div id="hour-chart"></div><div id="hour-table"></div></section>
<section><h2>Camera ranking in selected period</h2><p class="muted">Ranked by pooled detections / sampled frames. Low sample counts and different fields of view can make cross-camera comparisons unstable.</p><div id="camera-chart"></div><div id="camera-table"></div></section>
<section><h2>Gold-layer results</h2><div class="twocol"><div><h3>Precomputed hotspot table</h3><p class="muted">Full gold-table period; this table does not respond to the filters above.</p>{table(hot_headers, hot_rows, 'No hotspot.parquet found.')}</div><div><h3>Daily summary</h3><p class="muted">Daily gold aggregates for context. They reflect the complete gold period.</p>{table(daily_headers, daily_rows, 'No daily.parquet found.')}</div></div>
<h3>Hour-of-day profile from gold</h3>{table(["Hour", "Sampled frames", "Weighted detections / frame"], profile_rows, 'No hour_profile.parquet or hour_series.parquet found.')}</section>
<section><h2>Data coverage and weather</h2><div class="twocol"><div><h3>Camera QC status</h3><p>{safe(qc_summary)}</p>{table(qc_headers, qc_rows, 'No qc_camera.parquet found.')}</div><div><h3>Rain effect</h3><p>{safe(rain_summary)}</p><p class="muted">Rain comparisons are observational; check missing camera-hours and sampling balance. Weather is modeled and does not establish a causal effect.</p></div></div></section>
<section><h2>Dashboard source tables available</h2><div class="table-wrap"><table><thead><tr><th>Layer/data</th><th>Source file</th><th>Rows</th></tr></thead><tbody>{''.join('<tr>'+''.join(f'<td>{safe(v)}</td>' for v in row)+'</tr>' for row in inventory)}</tbody></table></div><h3>Summaries for loaded dashboard layers</h3><div class="cards">{''.join(optional_cards)}</div></section>
<section><h2>Research questions this run can address</h2><ul><li>Which hours have higher snapshot detections per sampled frame, after filtering?</li><li>Which cameras have higher pooled snapshot rates in the selected period, and how many frames support each estimate?</li><li>How complete is camera-hour coverage according to qc_camera?</li><li>Do the precomputed rain-effect summaries show an observed difference between dry and rainy camera-hours?</li></ul><p class="muted">The report cannot establish vehicles passing per hour or explain differences caused by camera angle, image quality, placement, or detector error.</p></section>
<footer>Local analysis helper · no network requests · generated {safe(generated)}</footer></main>
<script id="camera-hour-data" type="application/json">{dataset_json}</script>
<script>
const DATA=JSON.parse(document.getElementById('camera-hour-data').textContent||'[]');
const $=id=>document.getElementById(id); const fmt=n=>Number(n||0).toLocaleString(undefined,{{maximumFractionDigits:1}});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
function renderBars(target,items,suffix){{if(!items.length){{target.innerHTML='<div class="empty">No observations in this selection.</div>';return;}}const max=Math.max(...items.map(x=>x.value),0);target.innerHTML='<div class="bars">'+items.map(x=>'<div class="bar"><span>'+esc(x.label)+'</span><span class="track"><span class="fill" style="width:'+((max?Math.max(2,x.value/max*100):0).toFixed(1))+'%"></span></span><span class="val">'+fmt(x.value)+suffix+'</span></div>').join('')+'</div>';}}
function renderTable(target,headers,rows){{if(!rows.length){{target.innerHTML='<div class="empty">No observations in this selection.</div>';return;}}target.innerHTML='<div class="table-wrap"><table><thead><tr>'+headers.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+esc(v)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';}}
function update(){{let from=$('date-from')?.value||'',to=$('date-to')?.value||'';let h0=Number($('hour-from')?.value||0),h1=Number($('hour-to')?.value||23);let rain=$('rain-only')?.checked||false;let rows=DATA.filter(r=>(!from||r.date>=from)&&(!to||r.date<=to)&&r.hour>=h0&&r.hour<=h1&&(!rain||r.rain===true));
let vehicles=rows.reduce((s,r)=>s+r.vehicles,0),frames=rows.reduce((s,r)=>s+r.frames,0),cams=new Set(rows.map(r=>r.camera_id));
if($('kpi-detections')){{$('kpi-detections').textContent=fmt(vehicles);$('kpi-frames').textContent=fmt(frames);$('kpi-rate').textContent=frames?fmt(vehicles/frames):'n/a';$('kpi-cameras').textContent=fmt(cams.size);$('filtered-caption').textContent=rows.length.toLocaleString()+' camera-hour rows · '+cams.size.toLocaleString()+' cameras · '+(from||'all dates')+' to '+(to||'all dates')+' · '+String(h0).padStart(2,'0')+':00–'+String(h1).padStart(2,'0')+':59'+(rain?' · rainy hours only':'');}}
let byHour=new Map();for(const r of rows){{let x=byHour.get(r.hour)||{{f:0,v:0,c:new Set()}};x.f+=r.frames;x.v+=r.vehicles;x.c.add(r.camera_id);byHour.set(r.hour,x);}}let hours=[...Array(24)].map((_,h)=>{{let x=byHour.get(h)||{{f:0,v:0,c:new Set()}};return {{h,f:x.f,v:x.v,c:x.c.size,rate:x.f?x.v/x.f:0}};}});
renderBars($('hour-chart'),hours.filter(x=>x.f>0).map(x=>({{label:String(x.h).padStart(2,'0')+':00',value:x.rate}})),' / frame');renderTable($('hour-table'),['Hour','Cameras reporting','Frames','Detections','Detections / frame'],hours.filter(x=>x.f>0).map(x=>[String(x.h).padStart(2,'0')+':00',fmt(x.c),fmt(x.f),fmt(x.v),fmt(x.rate)]));
let byCam=new Map();for(const r of rows){{let x=byCam.get(r.camera_id)||{{f:0,v:0,h:0,loc:r.location}};x.f+=r.frames;x.v+=r.vehicles;x.h++;byCam.set(r.camera_id,x);}}let cameras=[...byCam].map(([id,x])=>({{id,f:x.f,v:x.v,h:x.h,loc:x.loc,rate:x.f?x.v/x.f:0}})).sort((a,b)=>b.rate-a.rate);renderBars($('camera-chart'),cameras.slice(0,10).map(x=>({{label:x.id,value:x.rate}})),' / frame');renderTable($('camera-table'),['Rank','Camera','Location','Detections / frame','Detections','Frames','Hours'],cameras.slice(0,20).map((x,i)=>[i+1,x.id,x.loc,fmt(x.rate),fmt(x.v),fmt(x.f),fmt(x.h)]));}}
for(const id of ['date-from','date-to','hour-from','hour-to','rain-only'])$(id)?.addEventListener('input',update);$('reset')?.addEventListener('click',()=>{{if($('date-from'))$('date-from').value={json.dumps(min_date)};if($('date-to'))$('date-to').value={json.dumps(max_date)};if($('hour-from'))$('hour-from').value='0';if($('hour-to'))$('hour-to').value='23';if($('rain-only'))$('rain-only').checked=false;update();}});update();
</script></body></html>'''

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html_doc, encoding="utf-8")
    print(f"HTML analysis written: {output}")
    print(f"Traffic source: {traffic_source or 'not found'}")
    print(f"Loaded optional dashboard tables: {sum(1 for data, _ in sources.values() if data is not None)}/{len(sources)}")


if __name__ == "__main__":
    main()
