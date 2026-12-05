#!/usr/bin/env python3
"""Collect additional Bangkok CCTV data; run with Internet access.
No fabricated values. Empty fields are missing API tags/values.
All outputs are CSV except cached raw JSON and district boundaries.
"""
import csv, json, time, argparse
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

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--cameras",default="camera_coordinates.csv")
    p.add_argument("--out",default="additional_data")
    p.add_argument("--only",choices=["all","weather","osm","district"],default="all")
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
        for i,c in enumerate(cams,1):
            cid,lat,lon=c["camera_id"],float(c["latitude"]),float(c["longitude"])
            # Road candidates within 100 m, POI features within 500 m.
            # Historical snapshot at end of study period, not present-day features.
            q=f'''[out:json][timeout:90][date:"{OSM_DATE}"];
(
way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|service|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"](around:100,{lat},{lon});
nwr["amenity"~"^(school|college|university|hospital|marketplace)$"](around:500,{lat},{lon});
nwr["shop"~"^(mall|supermarket|department_store)$"](around:500,{lat},{lon});
nwr["railway"~"^(station|halt)$"](around:500,{lat},{lon});
nwr["public_transport"="station"](around:500,{lat},{lon});
node["highway"="traffic_signals"](around:500,{lat},{lon});
);
out geom;
'''
            try:
                d=fetch(cache/f"osm_{cid}_20260831.json",OSM,{"data":q},
                        lambda x:isinstance(x,dict) and isinstance(x.get("elements"),list) and not x.get("remark"),"POST")
                rr,pp=[],[]
                for el in d["elements"]:
                    tags=el.get("tags",{})
                    if el["type"]=="way" and tags.get("highway") not in (None,"traffic_signals"):
                        rr.append(dict(camera_id=cid,osm_id=el["id"],road_name=tags.get("name"),
                                       road_name_en=tags.get("name:en"),highway=tags.get("highway"),
                                       lanes=tags.get("lanes"),lanes_forward=tags.get("lanes:forward"),
                                       lanes_backward=tags.get("lanes:backward"),oneway=tags.get("oneway"),
                                       maxspeed=tags.get("maxspeed"),geometry_json=json.dumps(el.get("geometry")),
                                       tags_json=json.dumps(tags,ensure_ascii=False),snapshot_utc=OSM_DATE,source_url=OSM))
                    cats=[]
                    for key,allowed in [("amenity",{"school","college","university","hospital","marketplace"}),
                                        ("shop",{"mall","supermarket","department_store"}),
                                        ("railway",{"station","halt"}),
                                        ("public_transport",{"station"}),("highway",{"traffic_signals"})]:
                        if tags.get(key) in allowed: cats.append(key+"="+tags[key])
                    if cats:
                        # Node locations are exact. Non-node geometry is retained in raw JSON;
                        # leave lat/lon null rather than invent a centroid.
                        pp.append(dict(camera_id=cid,osm_type=el["type"],osm_id=el["id"],
                                       poi_category=";".join(cats),name=tags.get("name"),
                                       name_en=tags.get("name:en"),latitude=el.get("lat"),
                                       longitude=el.get("lon"),tags_json=json.dumps(tags,ensure_ascii=False),
                                       snapshot_utc=OSM_DATE,source_url=OSM))
                roads.extend(rr);pois.extend(pp)
                mark(cid,"road_info","ok",len(rr)); mark(cid,"poi","ok",len(pp))
            except Exception as e:
                mark(cid,"road_info","failed",error=str(e));mark(cid,"poi","failed",error=str(e))
            csvwrite(out/"road_info.csv",ROAD_FIELDS,roads)
            csvwrite(out/"poi.csv",POI_FIELDS,pois)
            print(f"OSM {i}/{len(cams)}: {status[-1]['status']}",flush=True)
            time.sleep(2)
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
