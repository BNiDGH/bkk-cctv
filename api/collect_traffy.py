#!/usr/bin/env python3
"""ดึงจุดแจ้งปัญหาจาก Traffy Fondue (public API) แล้วเก็บเป็น CSV ให้ dashboard

    python api/collect_traffy.py                                  # 25-31 ส.ค. 2026 (ช่วงเดียวกับกล้อง)
    python api/collect_traffy.py --start 2026-08-01 --end 2026-08-31 --pages 20
    python api/collect_traffy.py --type flood --limit 1000        # กรองเฉพาะปัญหาน้ำท่วม

API : https://publicapi.traffy.in.th/share/teamchadchart/search
      - ไม่ต้องใช้ key · คืน JSON {total, results[]} ~1,000 แถว/ครั้ง -> แบ่งหน้าด้วย offset
      - ฟิลด์ coords = ["lon", "lat"] (หรือ geometry Point) -> แยกเป็น longitude, latitude
ผลลัพธ์
      api/results/traffy_points.csv  (ticket_id, type, state, timestamp, coords,
                                      longitude, latitude, address, district, source_url)
      api/results/status_traffy.csv   (ต่อหน้า: offset, rows, status, error)
      api/results/raw/traffy_*.json   (cache — รันซ้ำไม่ยิง API ซ้ำ)

หมายเหตุ: ถ้าได้ 0 แถว ให้เปิด status_traffy.csv ดูว่าหน้าไหนว่าง/ล้มเหลว
         ชื่อฟิลด์ขึ้นกับที่ API คืนมา — สคริปต์อ่านแบบเผื่อหลายชื่อ (ticket_id/id, latitude/lat)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "results"
RAW = OUT / "raw"
API = "https://publicapi.traffy.in.th/share/teamchadchart/search"
FIELDS = [
    "ticket_id", "type", "state", "timestamp", "coords",
    "longitude", "latitude", "address", "district", "source_url",
]


def as_float(value) -> float | None:
    try:
        return float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def point_of(props: dict, feature: dict) -> tuple[float | None, float | None]:
    """คืน (lon, lat) จาก coords "lon,lat" หรือ geometry Point"""
    lon = lat = None
    coords = props.get("coords")
    if isinstance(coords, str) and "," in coords:
        x, y = (coords.split(",") + ["", ""])[:2]
        lon, lat = as_float(x), as_float(y)
    elif isinstance(coords, (list, tuple)) and len(coords) >= 2:
        lon, lat = as_float(coords[0]), as_float(coords[1])

    geom = feature.get("geometry") or {}
    if geom.get("type") == "Point":
        xy = geom.get("coordinates") or []
        if len(xy) >= 2:
            lon, lat = as_float(xy[0]), as_float(xy[1])
    return lon, lat


def page(params: dict, cache: Path, key: str):
    path = cache / f"traffy_{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt in range(3):
        try:
            resp = requests.get(
                API, params=params, timeout=90,
                headers={"User-Agent": "DSDE-CCTV-academic/1.0"},
            )
            resp.raise_for_status()
            data = resp.json()
            cache.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
        except (requests.RequestException, ValueError) as exc:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="ดึงจุดแจ้งปัญหา Traffy Fondue")
    ap.add_argument("--start", default="2026-08-25")
    ap.add_argument("--end", default="2026-08-31")
    ap.add_argument("--type", default=None, help="กรองประเภท เช่น flood (ค่าเริ่มต้น: ทุกประเภท)")
    ap.add_argument("--limit", type=int, default=1000, help="แถวต่อหน้า (API ให้ได้ ~1,000)")
    ap.add_argument("--pages", type=int, default=10, help="จำนวนหน้าสูงสุด")
    ap.add_argument("--out", type=Path, default=OUT / "traffy_points.csv")
    ap.add_argument("--cache", type=Path, default=RAW)
    args = ap.parse_args()

    rows: list[dict] = []
    logs: list[dict] = []
    print(f"[i] {args.start} -> {args.end} · type={args.type or 'all'} · limit={args.limit}")

    for page_no in range(args.pages):
        offset = page_no * args.limit
        params = {
            "limit": args.limit,
            "offset": offset,
            "start": args.start,
            "end": args.end,
        }
        if args.type:
            params["type"] = args.type
        key = f"{args.start}_{args.end}_{args.type or 'all'}_{offset}"

        try:
            data = page(params, args.cache, key)
        except Exception as exc:
            logs.append({"offset": offset, "rows": 0, "status": "failed", "error": str(exc)})
            print(f"  [!] offset {offset}: {exc}")
            break

        # API ใหม่คืน {total, results[]}; ฟังก์ชันเดิมคืน geojson {features[]}
        features = (data.get("results") or data.get("features") or []) if isinstance(data, dict) else data
        got = 0
        for feature in features or []:
            if not isinstance(feature, dict):
                continue
            props = feature.get("properties") or feature
            lon, lat = point_of(props, feature)
            rows.append(
                {
                    "ticket_id": props.get("ticket_id") or props.get("id"),
                    "type": props.get("type"),
                    "state": props.get("state"),
                    "timestamp": props.get("timestamp"),
                    "coords": props.get("coords"),
                    "longitude": lon,
                    "latitude": lat,
                    "address": props.get("address"),
                    "district": props.get("district"),
                    "source_url": API,
                }
            )
            got += 1

        logs.append({"offset": offset, "rows": got, "status": "ok" if got else "empty", "error": ""})
        print(f"  page {page_no + 1}: {got} จุด", flush=True)
        if not got:
            break
        total = data.get("total") if isinstance(data, dict) else None
        if total is not None and offset + got >= int(total):
            break
        time.sleep(0.3)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.cache.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(logs).to_csv(OUT / "status_traffy.csv", index=False, encoding="utf-8-sig")

    if not rows:
        print("[x] ไม่ได้ข้อมูล — เปิด api/results/status_traffy.csv ดูหน้า/สาเหตุ")
        return 1

    result = pd.DataFrame(rows, columns=FIELDS)
    result.to_csv(args.out, index=False, encoding="utf-8-sig")
    with_xy = result.dropna(subset=["latitude", "longitude"])
    print(f"\n[ok] {args.out}  ({len(result):,} จุด, มีพิกัด {len(with_xy):,})")
    print(f"     ชนิด: {result['type'].nunique()} · สถานะ: {result['state'].nunique()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
