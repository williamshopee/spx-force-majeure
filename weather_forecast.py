"""On-demand General-map BMKG forecasts, separate from hazard/SLA ingestion."""
from __future__ import annotations

from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from threading import Lock
import gzip
import json
import math
import re
import time
from urllib.request import Request, urlopen

SOURCE = "https://data.bmkg.go.id/prakiraan-cuaca/"
API = "https://api.bmkg.go.id/publik/prakiraan-cuaca?adm4="
PAYLOAD_TAG = '<script id="weather-forecast" type="application/json">null</script>'
TTL = 6 * 3600
RETRY = 5 * 60
LIMIT = 12


class ForecastError(Exception):
    pass


def utc(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def coordinate(lat, lon):
    return (isinstance(lat, (int,float)) and not isinstance(lat,bool) and math.isfinite(lat) and -11.5<=lat<=6.5
            and isinstance(lon,(int,float)) and not isinstance(lon,bool) and math.isfinite(lon) and 94<=lon<=141.5)


def distance(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, [a[0],a[1],b[0],b[1]])
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 12742 * math.asin(math.sqrt(min(1,max(0,h))))


@lru_cache(maxsize=1)
def catalog():
    data = json.loads(gzip.decompress(Path(__file__).with_name("forecast_locations.json.gz").read_bytes()))
    rows = data["rows"]
    return rows, {r[0]:r for r in rows}


def request_codes(event, stations, rows=None):
    """Select server-owned village IDs; no arbitrary client URLs or codes."""
    if not isinstance(event,dict) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}",str(event.get("nonce",""))):
        raise ForecastError("Choose a facility or load a map area again.")
    rows = catalog()[0] if rows is None else rows
    kind = event.get("type")
    if kind == "forecast_facility":
        i = event.get("station_index")
        if type(i) is not int or not 0<=i<len(stations):
            raise ForecastError("Choose a facility from the map.")
        station = stations[i]
        if not coordinate(station[1],station[2]):
            raise ForecastError("This facility has no usable Indonesia coordinates.")
        nearest = min(rows,key=lambda r:distance(station[1:3],r[1:3]),default=None)
        km = distance(station[1:3],nearest[1:3]) if nearest else math.inf
        if km>25:
            raise ForecastError("No forecast village center was found within 25 km. Zoom in and choose an area on the map.")
        return [nearest[0]], {"facility":station[0], "station_index":i, "facility_lat":station[1],
                              "facility_lon":station[2],"lookup_distance_km":round(km,2)}
    if kind != "forecast_area":
        raise ForecastError("Unknown forecast request.")
    box = event.get("bounds")
    if (not isinstance(box,list) or len(box)!=4 or not coordinate(box[0],box[1]) or not coordinate(box[2],box[3])):
        raise ForecastError("Move the map inside Indonesia before loading forecasts.")
    south,west,north,east = box
    if not 0<north-south<=5 or not 0<east-west<=8:
        raise ForecastError("Zoom in to an island or local area, then choose Load this map area.")
    # One center per grid cell, at most twelve: explicit sampled point coverage.
    selected = {}
    for row in rows:
        _,lat,lon,*_ = row
        if south<=lat<=north and west<=lon<=east:
            y=min(2,int((lat-south)/(north-south)*3));x=min(3,int((lon-west)/(east-west)*4))
            center=(south+(y+.5)*(north-south)/3,west+(x+.5)*(east-west)/4)
            score=distance((lat,lon),center)
            if (y,x) not in selected or score<selected[y,x][0]:
                selected[y,x]=(score,row[0])
    codes = [selected[key][1] for key in sorted(selected)]
    if not codes:
        raise ForecastError("No forecast village centers are available in this map area.")
    return codes, {"bounds":box, "coverage":"Sampled village forecast points in this area"}


def number(value, low, high):
    if isinstance(value,bool):
        return None
    try:
        value=float(value)
        return value if math.isfinite(value) and low<=value<=high else None
    except (ValueError,TypeError):
        return None


def parse_forecast(payload, code, *, now=None):
    now=now or datetime.now(timezone.utc)
    try:
        location=payload["lokasi"]
        if location.get("adm4")!=code:
            raise ValueError
        lat,lon=float(location["lat"]),float(location["lon"])
        if not coordinate(lat,lon):
            raise ValueError
        zone=location.get("timezone")
        if zone not in ("Asia/Jakarta","Asia/Makassar","Asia/Jayapura"):
            raise ValueError
        days=payload["data"][0]["cuaca"]
        if not isinstance(days,list):
            raise ValueError
        if payload["data"][0].get("lokasi",{}).get("adm4")!=code:
            raise ValueError
    except (KeyError,ValueError,TypeError,IndexError):
        raise ForecastError("BMKG returned a different location or an unsupported forecast layout.") from None
    periods={};issued=[]
    for day in days:
        if not isinstance(day,list):
            raise ForecastError("BMKG forecast periods could not be read.")
        for item in day:
            if not isinstance(item,dict):
                continue
            valid=utc(item.get("utc_datetime"));analysis=utc(item.get("analysis_date"))
            desc=item.get("weather_desc")
            if not valid or not analysis or analysis>now+timedelta(minutes=15) or analysis>valid or not isinstance(desc,str) or not desc.strip():
                continue
            if not now<=valid<=now+timedelta(hours=75):
                continue
            key=valid.isoformat()
            period={"valid_at":key,"condition":desc[:120],"temperature_c":number(item.get("t"),-20,60),
                    "humidity_pct":number(item.get("hu"),0,100),"wind_kmh":number(item.get("ws"),0,400)}
            if key in periods and periods[key]!=period:
                raise ForecastError("BMKG returned conflicting periods. Please try again later.")
            periods[key]=period;issued.append(analysis)
    if not periods:
        raise ForecastError("BMKG has no future forecast periods for this village. Please try again later.")
    # tp is intentionally omitted: its unit/accumulation interval is not defined
    # by the linked public API documentation. Conditions are used as reported.
    return {"code":code,"lat":lat,"lon":lon,"village":str(location.get("desa") or code)[:120],
            "district":str(location.get("kecamatan") or "")[:120],"city":str(location.get("kotkab") or "")[:120],
            "province":str(location.get("provinsi") or "")[:120],"timezone":zone,
            "issued_at":min(issued).isoformat(),"periods":[periods[key] for key in sorted(periods)],
            "source_url":API+code}


def read_forecast(code):
    if not re.fullmatch(r"\d{2}\.\d{2}\.\d{2}\.\d{4}",code):
        raise ForecastError("Invalid BMKG village code.")
    try:
        request=Request(API+code,headers={"User-Agent":"SPX-ForceMajeureWatch/1.0 (+https://data.bmkg.go.id/prakiraan-cuaca/)"})
        with urlopen(request,timeout=5) as response:
            raw=response.read(2_000_001)
        if len(raw)>2_000_000:
            raise ForecastError("BMKG forecast response was too large.")
        return json.loads(raw)
    except ForecastError:
        raise
    except Exception:
        raise ForecastError("BMKG could not be reached for this village. A previous forecast is retained when available.") from None


class ForecastStore:
    def __init__(self, reader=read_forecast, clock=time.monotonic, sleeper=time.sleep):
        self.lock=Lock();self.entries=OrderedDict();self.requests=deque();self.reader=reader;self.clock=clock;self.sleep=sleeper

    def get_many(self,codes,*,now=None):
        now=now or datetime.now(timezone.utc);deadline=self.clock()+25
        with self.lock:
            for code in list(dict.fromkeys(codes))[:LIMIT]:
                if code not in catalog()[1]:
                    continue
                old=self.entries.get(code,{})
                checked=utc(old.get("checked_at"));periods=old.get("periods",[])
                future=any((utc(p.get("valid_at")) or now)<now+timedelta(hours=75) and (utc(p.get("valid_at")) or now)>now for p in periods)
                interval=TTL if old.get("status")=="ok" and future else RETRY
                if checked and (now-checked).total_seconds()<interval:
                    self.entries.move_to_end(code);continue
                stamp=now.isoformat()
                tick=self.clock()
                while self.requests and tick-self.requests[0]>=60:
                    self.requests.popleft()
                if len(self.requests)>=LIMIT or tick>=deadline:
                    self.entries[code]={**old,"code":code,"status":"cached" if periods else "error",
                        "message":"The shared forecast request allowance is busy. Try again in one minute."}
                    continue
                if self.requests:
                    delay=max(0,1.1-(tick-self.requests[-1]))
                    if tick+delay>=deadline:
                        continue
                    self.sleep(delay)
                self.requests.append(self.clock())
                try:
                    result=parse_forecast(self.reader(code),code,now=now)
                    self.entries[code]={**result,"status":"ok","fetched_at":stamp,"checked_at":stamp}
                except ForecastError as error:
                    self.entries[code]={**old,"code":code,"status":"cached" if periods else "error",
                        "checked_at":stamp,"message":str(error)}
                self.entries.move_to_end(code)
            while len(self.entries)>512:
                self.entries.popitem(last=False)
            return [dict(self.entries.get(code,{"code":code,"status":"error","message":"This location was deferred. Try loading it again."})) for code in codes[:LIMIT]]


def embed_forecasts(html, snapshot, view):
    if view!="general":
        return html
    data=json.dumps(snapshot or {"rows":[],"message":"Choose a facility or load a local map area."},ensure_ascii=False,allow_nan=False,separators=(",",":")).replace("<","\\u003c").replace("\u2028","\\u2028").replace("\u2029","\\u2029")
    return html.replace(PAYLOAD_TAG,PAYLOAD_TAG.replace("null</script>",data+"</script>"),1)


def forecast_due(snapshot, now=None):
    now=now or datetime.now(timezone.utc)
    for row in (snapshot or {}).get("rows",[]):
        checked=utc(row.get("checked_at"))
        future=any((utc(p.get("valid_at")) or now)>now for p in row.get("periods",[]))
        interval=TTL if row.get("status")=="ok" and future else (60 if not checked else RETRY)
        if not checked or (now-checked).total_seconds()>=interval:
            return True
    return False
