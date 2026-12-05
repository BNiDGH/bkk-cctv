#!/usr/bin/env python3
"""Collect additional Bangkok CCTV data; run with Internet access.
No fabricated values. Empty fields are missing API tags/values.
All outputs are CSV except cached raw JSON and district boundaries.
"""
import csv, json, math, time, argparse
from pathlib import Path
from datetime import datetime, timezone
import requests

WEATHER = "https://archive-api.open-meteo.com/v1/archive"
OSM = "https://overpass-api.de/api/interpreter"
BOUNDARY = "https://services-ap1.arcgis.com/Vj9ZE9MksIWwjR1o/ArcGIS/rest/services/Bangkok_District_Boundaries_and_Data/FeatureServer/0/query"
START, END = "2026-08-25", "2026-08-31"
OSM_DATE = "2026-08-31T16:59:59Z"
VARS = {"temperature_2m":"temp_c","relative_humidity_2m":"humidity_pct",
        "precipitation":"precipitation_mm","rain":"rain_mm",
        "wind_speed_10m":"wind_kmh","weather_code":"weather_code"}
WEATHER_FIELDS = ["camera_id","hour","latitude","longitude","grid_latitude","grid_longitude",
                  *VARS.values(),"timezone","source_url"]
ROAD_FIELDS = ["camera_id","osm_id","road_name","road_name_en","highway","lanes","lanes_forward",
               "lanes_backward","oneway","maxspeed","geometry_json","tags_json","snapshot_utc","source_url"]
POI_FIELDS = ["camera_id","osm_type","osm_id","poi_category","name","name_en","latitude",
              "longitude","tags_json","snapshot_utc","source_url"]
STATUS_FIELDS = ["camera_id","dataset","status","rows","error"]
def csvwrite(path,fields,rows):
    with open(path,"w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)

def fetch(path, url, params, validator, method="GET"):
    if path.exists():
        data=json.loads(path.read_text(encoding="utf-8"))
        if validator(data): return data
    for attempt in range(3):
        try:
            r = requests.request(method,url,params=params if method=="GET" else None,
                                 data=params if method=="POST" else None, timeout=120,
                                 headers={"User-Agent":"DSDE-CCTV-academic-data-collection/1.0"})
            r.raise_for_status(); data=r.json()
            if not validator(data): raise ValueError(str(data)[:500])
            path.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
            return data
        except (requests.RequestException, ValueError) as e:
            if attempt==2: raise
            time.sleep(5*(attempt+1))

# mirror สาธารณะอื่นตอบหน้า HTML (rate limit) — ใช้ official เป็นหลักแล้ว retry ด้วย backoff
MIRRORS=["https://overpass-api.de/api/interpreter"]
def overpass(query,path):
    """ยิง Overpass ทีเดียวหลายกล้อง (ลดจำนวน request) + retry เมื่อ 429/502"""
    if path.exists():
        d=json.loads(path.read_text(encoding="utf-8"))
        if isinstance(d,dict) and isinstance(d.get("elements"),list) and not d.get("remark"): return d
    error=""
    for attempt in range(3):
        for url in MIRRORS:
            try:
                r=requests.post(url,data={"data":query},timeout=300,
                                headers={"User-Agent":"DSDE-CCTV-academic-data-collection/1.0"})
                if r.status_code in (429,502,503,504):
                    error=f"{url} HTTP {r.status_code}"; time.sleep(15*(attempt+1)); continue
                r.raise_for_status(); d=r.json()
                if not isinstance(d,dict) or not isinstance(d.get("elements"),list) or d.get("remark"):
                    error=f"{url} ไม่ได้คืน JSON ของ Overpass"; continue
                path.write_text(json.dumps(d,ensure_ascii=False),encoding="utf-8")
                return d
            except (requests.RequestException,ValueError) as e:
                error=f"{url}: {e}"; time.sleep(15*(attempt+1))
    raise RuntimeError(error or "Overpass ล้มเหลว")

def main():
    p=argparse.ArgumentParser()
    # default อยู่ข้างสคริปต์ (ไม่ขึ้นกับ cwd) — รันจาก root หรือ api/ ก็ได้
    p.add_argument("--cameras",default=str(Path(__file__).resolve().parent/"camera_coordinates.csv"))
    p.add_argument("--out",default="additional_data")
    p.add_argument("--only",choices=["all","weather","osm","district"],default="all")
    p.add_argument("--batch-size",type=int,default=5,
                   help="จำนวนกล้องต่อ 1 Overpass query (ยิ่งมาก ยิ่งเลี่ยง 502 ได้ดี)")
    args=p.parse_args()
    out=Path(args.out); out.mkdir(parents=True,exist_ok=True)
    cache=out/"raw"; cache.mkdir(exist_ok=True)
    with open(args.cameras,encoding="utf-8-sig") as f:
        cams=list(csv.DictReader(f))
    assert len({c["camera_id"] for c in cams})==len(cams),"Duplicate camera_id"
    status=[]
    def mark(cid,ds,state,n=0,error=""):
        status.append(dict(camera_id=cid,dataset=ds,status=state,rows=n,error=error))
        csvwrite(out/("status_"+args.only+".csv"),STATUS_FIELDS,status)
    weather,roads,pois=[],[],[]
    if args.only in ("all","weather"):
        # Single-coordinate API calls preserve camera mapping and allow caching/resume.
        for i,c in enumerate(cams,1):
            cid,lat,lon=c["camera_id"],c["latitude"],c["longitude"]
            try:
                params=dict(latitude=lat,longitude=lon,start_date=START,end_date=END,
                            hourly=",".join(VARS),timezone="Asia/Bangkok")
                d=fetch(cache/f"weather_{cid}_{START}_{END}.json",WEATHER,params,
                        lambda x:isinstance(x,dict) and len(x.get("hourly",{}).get("time",[]))==168
                        and all(len(x["hourly"].get(v,[]))==168 for v in VARS))
                h=d["hourly"]
                rows=[dict(camera_id=cid,hour=t.replace("T"," "),latitude=lat,longitude=lon,
                           grid_latitude=d.get("latitude"),grid_longitude=d.get("longitude"),
                           timezone="Asia/Bangkok",source_url=WEATHER,
                           **{k:h[v][j] for v,k in VARS.items()}) for j,t in enumerate(h["time"])]
                weather.extend(rows)
                missing=sum(any(r[v] is None for v in VARS.values()) for r in rows)
                mark(cid,"weather","partial" if missing else "ok",len(rows),
                     f"{missing} hours have missing variables" if missing else "")
            except Exception as e: mark(cid,"weather","failed",error=str(e))
            csvwrite(out/"weather.csv",WEATHER_FIELDS,weather)
            print(f"Weather {i}/{len(cams)}: {status[-1]['status']}",flush=True)
            time.sleep(0.5)
    if args.only in ("all","osm"):
        # รวมหลายกล้องใน query เดียว: Overpass ยอมรับ union ของ around ได้
        # และลด request จาก 100 เหลือ ~20 (ตัวที่ทำให้เจอ 502 จาก rate limit)
        def gap_m(a,b,c,d):
            p=math.pi/180
            h=math.sin((c-a)*p/2)**2+math.cos(a*p)*math.cos(c*p)*math.sin((d-b)*p/2)**2
            return 12742000*math.asin(min(1.0,math.sqrt(h)))
        def points_of(el):
            if el["type"]=="node": return [(el.get("lat"),el.get("lon"))]
            if el["type"]=="way": return [(g["lat"],g["lon"]) for g in el.get("geometry") or []]
            pts=[]
            for m in el.get("members") or []:
                if m.get("lat") is not None: pts.append((m["lat"],m["lon"]))
                pts.extend((g["lat"],g["lon"]) for g in m.get("geometry") or [])
            return pts
        def nearest(points,around):
            best=None
            for cid,lat,lon in around:
                d=min((gap_m(float(lat),float(lon),a,b) for a,b in points),default=float("inf"))
                if best is None or d<best[1]: best=(cid,d)
            return best
        def query(part):
            q=[f'[out:json][timeout:180][date:"{OSM_DATE}"];','(']
            for c in part:
                q.append(f'way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|service|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"](around:100,{c["latitude"]},{c["longitude"]});')
                for key,vals in (("amenity","school|college|university|hospital|marketplace"),
                                 ("shop","mall|supermarket|department_store"),
                                 ("railway","station|halt"),("public_transport","station")):
                    q.append(f'nwr["{key}"~"^({vals})$"](around:500,{c["latitude"]},{c["longitude"]});')
                q.append(f'node["highway"="traffic_signals"](around:500,{c["latitude"]},{c["longitude"]});')
            q+=[');','out geom;']
            return "\n".join(q)
        chunk=max(1,args.batch_size); batches=(len(cams)+chunk-1)//chunk
        for b in range(0,len(cams),chunk):
            part=cams[b:b+chunk]; ids=[c["camera_id"] for c in part]
            around=[(c["camera_id"],c["latitude"],c["longitude"]) for c in part]
            path=cache/f"osm_batch_{ids[0]}_{ids[-1]}_{len(part)}.json"
            hit=path.exists()
            print(f"OSM {b//chunk+1}/{batches}: {ids[0]}–{ids[-1]} "
                  f"({'cache' if hit else 'query'})...",flush=True)
            try:
                d=overpass(query(part),path)
            except Exception as e:
                for cid in ids: mark(cid,"road_info","failed",error=str(e)); mark(cid,"poi","failed",error=str(e))
                print(f"OSM {b//chunk+1}/{batches} ({ids[0]}–{ids[-1]}): failed — {e}",flush=True)
                time.sleep(5); continue
            rr={cid:[] for cid in ids}; pp={cid:[] for cid in ids}
            for el in d["elements"]:
                pts=[p for p in points_of(el) if p[0] is not None and p[1] is not None]
                hit=nearest(pts,around) if pts else None
                if hit is None: continue
                cid,gap=hit; tags=el.get("tags",{})
                # มอบฟีเจอร์ให้กล้องที่ใกล้ที่สุด (กันซ้ำเมื่อกล้องอยู่ใกล้กัน)
                if el["type"]=="way" and tags.get("highway") not in (None,"traffic_signals") and gap<=120:
                    rr[cid].append(dict(camera_id=cid,osm_id=el["id"],road_name=tags.get("name"),
                                        road_name_en=tags.get("name:en"),highway=tags.get("highway"),
                                        lanes=tags.get("lanes"),lanes_forward=tags.get("lanes:forward"),
                                        lanes_backward=tags.get("lanes:backward"),oneway=tags.get("oneway"),
                                        maxspeed=tags.get("maxspeed"),geometry_json=json.dumps(el.get("geometry")),
                                        tags_json=json.dumps(tags,ensure_ascii=False),snapshot_utc=OSM_DATE,source_url=OSM))
                    continue
                cats=[key+"="+tags[key] for key,allowed in
                      (("amenity",{"school","college","university","hospital","marketplace"}),
                       ("shop",{"mall","supermarket","department_store"}),
                       ("railway",{"station","halt"}),("public_transport",{"station"}),
                       ("highway",{"traffic_signals"})) if tags.get(key) in allowed]
                if cats and gap<=600:
                    # Node locations are exact. Non-node geometry is retained in raw JSON;
                    # leave lat/lon null rather than invent a centroid.
                    pp[cid].append(dict(camera_id=cid,osm_type=el["type"],osm_id=el["id"],
                                        poi_category=";".join(cats),name=tags.get("name"),
                                        name_en=tags.get("name:en"),latitude=el.get("lat"),
                                        longitude=el.get("lon"),tags_json=json.dumps(tags,ensure_ascii=False),
                                        snapshot_utc=OSM_DATE,source_url=OSM))
            for cid in ids:
                roads.extend(rr[cid]); pois.extend(pp[cid])
                mark(cid,"road_info","ok",len(rr[cid])); mark(cid,"poi","ok",len(pp[cid]))
            csvwrite(out/"road_info.csv",ROAD_FIELDS,roads)
            csvwrite(out/"poi.csv",POI_FIELDS,pois)
            print(f"OSM {b//chunk+1}/{batches}: {ids[0]}–{ids[-1]} → "
                  f"{sum(len(v) for v in rr.values())} ถนน · {sum(len(v) for v in pp.values())} POI",flush=True)
            time.sleep(3)
    if args.only in ("all","district"):
        try:
            d=fetch(cache/"district_boundaries.json",BOUNDARY,
                    dict(where="1=1",outFields="Adm2Name",returnGeometry="true",outSR=4326,f="geojson"),
                    lambda x:isinstance(x,dict) and x.get("type")=="FeatureCollection" and len(x.get("features",[]))==50)
            (out/"districts.geojson").write_text(json.dumps(d,ensure_ascii=False),encoding="utf-8")
            # Geometry JSON in CSV makes the data accessible without a GeoJSON reader.
            csvwrite(out/"districts.csv",["district_source_name","geometry_json","source_url"],
                     [dict(district_source_name=x["properties"]["Adm2Name"],
                           geometry_json=json.dumps(x["geometry"]),source_url=BOUNDARY) for x in d["features"]])
            mark("ALL","districts","ok",50)
        except Exception as e: mark("ALL","districts","failed",error=str(e))
    print("Done. Check status CSV for failed/partial requests. Missing data is not zero.")
if __name__=="__main__": main()
