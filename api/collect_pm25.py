"""DSDE: download historical PM2.5 readings from Air4Thai via OpenAQ.
Period: 25–31 August 2026, Asia/Bangkok. Internet required.
Install: pip install pandas requests
Run: python collect_pm25.py
Place pm25_station_catalog.csv next to this script.
Outputs: results/pm25_station_measurements.csv and pm25_download_coverage.csv.
"""
import pathlib
import concurrent.futures
import pandas as pd
import requests

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / 'results'
OUT.mkdir(exist_ok=True)
RAW = OUT / 'raw'
RAW.mkdir(exist_ok=True)
START = pd.Timestamp('2026-08-25', tz='Asia/Bangkok')
END = pd.Timestamp('2026-09-01', tz='Asia/Bangkok')
STATIONS = pd.read_csv(ROOT / 'pm25_station_catalog.csv', dtype={'location_id': str})

def save(df, name):
    df.to_csv(OUT / name, index=False, encoding='utf-8-sig')

def fetch_pm(task):
    sid,day=task; y,m,ymd=day.strftime('%Y'),day.strftime('%m'),day.strftime('%Y%m%d')
    url=f'https://openaq-data-archive.s3.amazonaws.com/records/csv.gz/locationid={sid}/year={y}/month={m}/location-{sid}-{ymd}.csv.gz'
    fp=RAW/f'location-{sid}-{ymd}.csv.gz'; log={'location_id':sid,'archive_date':str(day.date()),'source_url':url,'status':'','rows_in_period':0}
    try:
        if not fp.exists():
            r=requests.get(url,timeout=(12,45)); log['http_status']=r.status_code
            if r.status_code in (403,404): log['status']='unavailable_or_denied'; return None,log
            r.raise_for_status()
            if not r.content.startswith(b'\x1f\x8b'):
                raise ValueError('Response is not a gzip archive')
            fp.write_bytes(r.content)
        df=pd.read_csv(fp,compression='gzip',dtype={'location_id':str})
        if 'parameter' not in df or 'datetime' not in df: raise ValueError('Unexpected archive columns')
        df=df[df.parameter.astype(str).str.lower().eq('pm25')].copy()
        ts=pd.to_datetime(df.datetime,utc=True,errors='coerce').dt.tz_convert('Asia/Bangkok')
        df=df[(ts>=START)&(ts<END)].copy(); df['ts_local']=ts.loc[df.index].astype(str)
        df['source_url']=url; df['provider']='Air4Thai via OpenAQ'; log['status']='ok'; log['rows_in_period']=len(df)
        return df,log
    except Exception as e: log['status']='error'; log['error']=str(e); return None,log

def pm25():
    # Include adjacent UTC date for the local time boundary. No API key needed for public archive.
    tasks=[(s,d) for s in STATIONS.location_id for d in pd.date_range('2026-08-24','2026-08-31')]
    frames=[]; logs=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for df,log in ex.map(fetch_pm,tasks):
            logs.append(log)
            if df is not None and len(df): frames.append(df)
    save(pd.DataFrame(logs),'pm25_download_coverage.csv')
    if not frames: raise RuntimeError('No station readings downloaded; see pm25_download_coverage.csv')
    result=pd.concat(frames,ignore_index=True).drop_duplicates()
    save(result,'pm25_station_measurements.csv')
    # Keep each sensor distinct. Archive data may include different averaging periods;
    # do not automatically combine sensors or assume every record is an hourly mean.
    print('PM2.5 rows:',len(result),'locations:',result.location_id.nunique())
    print('Station data are raw readings; inspect sensor metadata, units and averaging intervals before hourly joins.')


if __name__ == '__main__':
    pm25()
