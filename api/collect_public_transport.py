"""DSDE: public transport (Namtang GTFS) collection only.
Requires pandas, numpy, requests. Raw downloads and coverage are retained.
"""
import argparse, io, zipfile, pathlib, hashlib, json
import pandas as pd
import numpy as np
import requests

ROOT=pathlib.Path(__file__).resolve().parent
OUT=ROOT/'results'; OUT.mkdir(exist_ok=True)
RAW=OUT/'raw'; RAW.mkdir(exist_ok=True)
GTFS_OFFICIAL='https://namtang-api.otp.go.th/download/namtang-gtfs.zip'
GTFS_MIRROR='https://files.mobilitydatabase.org/mdb-1831/mdb-1831-202612040037/mdb-1831-202612040037.zip'
HIST_PAGE='https://www.transit.land/data/feeds/f-th~namtang/versions/f86a9ea41077246b8b69d60f51f508f3c448b0fb'
HIST_SHA1='f86a9ea41077246b8b69d60f51f508f3c448b0fb'
CAM=pd.read_csv(ROOT/'camera_coordinates.csv',dtype={'camera_id':str})

def save(df,name):
    df.to_csv(OUT/name,index=False,encoding='utf-8-sig')

def distance(lat,lon,lats,lons):
    a,b,c,d=np.radians(lat),np.radians(lon),np.radians(lats),np.radians(lons)
    z=np.sin((c-a)/2)**2+np.cos(a)*np.cos(c)*np.sin((d-b)/2)**2
    return 6371000*2*np.arcsin(np.sqrt(np.clip(z,0,1)))

def download_gtfs():
    for url in (GTFS_MIRROR,GTFS_OFFICIAL):
        try:
            r=requests.get(url,timeout=(15,180)); r.raise_for_status()
            if not zipfile.is_zipfile(io.BytesIO(r.content)): raise ValueError('Not a ZIP')
            file=RAW/'namtang_download.zip'; file.write_bytes(r.content)
            return file,url
        except Exception as e: print('GTFS download failed:',url,e)
    raise RuntimeError('GTFS not downloaded. Download manually and run with --gtfs path.zip')

def transit(path=None):
    if path:
        path=pathlib.Path(path); source='user_supplied_archive'
    else: path,source=download_gtfs()
    digest=hashlib.sha1(path.read_bytes()).hexdigest()
    historical=digest==HIST_SHA1
    vintage='2026-08-26' if historical else ('2026-12-04' if source==GTFS_MIRROR else 'unverified_snapshot')
    print('GTFS vintage:',vintage,'sha1:',digest)
    if not historical: print('WARNING: Not verified as the August 26 archive. Use only as later/unknown-vintage spatial context.')
    with zipfile.ZipFile(path) as z:
        names={pathlib.PurePosixPath(n).name:n for n in z.namelist() if not n.endswith('/')}
        def read(n,cols=None):
            return pd.read_csv(z.open(names[n]),dtype=str,usecols=cols,encoding='utf-8-sig',keep_default_na=False)
        stops=read('stops.txt'); routes=read('routes.txt'); trips=read('trips.txt',['trip_id','route_id'])
        # Avoid loading the large stop_times table all at once.
        pairs=set()
        for ch in pd.read_csv(z.open(names['stop_times.txt']),dtype=str,usecols=['trip_id','stop_id'],chunksize=300000,keep_default_na=False):
            m=ch.merge(trips,on='trip_id',how='inner')[['stop_id','route_id']].drop_duplicates()
            pairs.update(m.itertuples(index=False,name=None))
    sr=pd.DataFrame(list(pairs),columns=['stop_id','route_id']).merge(routes[['route_id','route_type']],on='route_id',how='left')
    def mode(x):
        try: n=int(x)
        except (TypeError,ValueError): return 'unknown'
        if n in (3,11) or 700<=n<=899: return 'bus'
        if n in (0,1,2,12) or 100<=n<=199 or 400<=n<=499 or 900<=n<=999: return 'rail'
        if n==4 or 1000<=n<=1199: return 'ferry'
        return 'other'
    sr['mode']=sr['route_type'].map(mode)
    stops['stop_lat']=pd.to_numeric(stops['stop_lat'],errors='coerce'); stops['stop_lon']=pd.to_numeric(stops['stop_lon'],errors='coerce')
    # Bounding box around all actual CCTV cameras plus ~5 km margin. Not a legal Bangkok boundary.
    geo=stops[stops.stop_lat.between(CAM.latitude.min()-.05,CAM.latitude.max()+.05)&stops.stop_lon.between(CAM.longitude.min()-.05,CAM.longitude.max()+.05)].copy()
    sr=sr[sr.stop_id.isin(geo.stop_id)].copy()
    modes=sr.groupby('stop_id')['mode'].agg(lambda s:'|'.join(sorted(set(s))))
    geo['transport_modes']=geo.stop_id.map(modes).fillna('unknown')
    geo['feed_snapshot']=vintage; geo['source_url']=GTFS_OFFICIAL; geo['feed_sha1']=digest
    sr['feed_snapshot']=vintage
    save(geo,'public_transport_stops.csv'); save(sr.sort_values(['stop_id','route_id']),'public_transport_stop_routes.csv')
    save(routes[routes.route_id.isin(sr.route_id)],'public_transport_routes.csv')
    # Optional features. Count distinct stop IDs (platforms may share a station name).
    rows=[]; bus=geo.transport_modes.str.split('|').map(lambda x:'bus' in x); rail=geo.transport_modes.str.split('|').map(lambda x:'rail' in x)
    for c in CAM.itertuples(index=False):
        d=distance(c.latitude,c.longitude,geo.stop_lat.to_numpy(),geo.stop_lon.to_numpy())
        near=geo.loc[d<=500,'stop_id']; b=d[bus.to_numpy()]; r=d[rail.to_numpy()]
        rows.append({'camera_id':c.camera_id,'nearest_bus_stop_m':round(float(b.min()),1) if len(b) else None,'bus_stop_ids_500m':int((b<=500).sum()) if len(b) else None,'nearest_rail_stop_m':round(float(r.min()),1) if len(r) else None,'rail_stop_ids_1000m':int((r<=1000).sum()) if len(r) else None,'nearby_route_count_500m':sr[sr.stop_id.isin(near)].route_id.nunique(),'feed_snapshot':vintage})
    save(pd.DataFrame(rows),'camera_transit_features.csv')
    (OUT/'gtfs_provenance.json').write_text(json.dumps({'download_source':source,'producer':GTFS_OFFICIAL,'historical_archive_page':HIST_PAGE,'sha1':digest,'snapshot':vintage,'historical_sha1_match':historical,'stop_rows':len(geo),'camera_rows':len(rows)},indent=2),encoding='utf-8')
    print('Transit stops:',len(geo),'camera features:',len(rows))


def main():
    parser=argparse.ArgumentParser(description='Download or convert Namtang GTFS to public transport CSVs.')
    parser.add_argument('--gtfs', help='Optional local GTFS ZIP (prefer the 2026-08-26 archive).')
    args=parser.parse_args()
    transit(args.gtfs)

if __name__=='__main__':
    main()
