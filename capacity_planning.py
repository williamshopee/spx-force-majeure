"""Private SOC-only planning summaries; never persists source values to disk."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from threading import Lock
import json
import math
import re

from stuck_tracker import TrackerError, normalize_name, read_sheet, refresh_due

SPREADSHEET_ID = "1hydnmo3QtRmVMS4PQ0Ov0OqoEkifdxkY1KWIc9_oWPE"
SOURCES = {
    "campaign": {"worksheet_gid": 1932833251, "ranges": ("B1:B300", "U1:AB300")},
    "capacity": {"worksheet_gid": 1108045739, "ranges": ("A1:M300", "CM9:EE11")},
}
PAYLOAD_TAG = '<script id="capacity-planning" type="application/json">null</script>'
MONTHS = {name: i+1 for i,name in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def metric(value, *, integer=False):
    raw = str(value if value is not None else "").strip().replace(",", "")
    try:
        number = float(raw)
    except ValueError:
        return None
    if not math.isfinite(number) or number < 0 or (integer and not number.is_integer()):
        return None
    return int(number) if number.is_integer() else number


def month(value):
    match = re.fullmatch(r"([A-Za-z]{3})[- ](\d{2}|\d{4})", str(value or "").strip())
    if not match or match[1].title() not in MONTHS:
        return None
    year = int(match[2]) + (2000 if len(match[2]) == 2 else 0)
    return f"{year:04}-{MONTHS[match[1].title()]:02}"


def text(value):
    value = " ".join(str(value or "").split())
    return value if value and not value.startswith("#") else None


def cell(row, i):
    return row[i] if i < len(row) else None


def source_url(kind, row=None, action=False):
    url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit#gid={SOURCES[kind]['worksheet_gid']}"
    return url + (f"&range={'AB' if action and kind=='campaign' else 'A'}{row}" if row else "")


def mapped_rows(rows, stations):
    names = defaultdict(list)
    for i, station in enumerate(stations):
        if station[3] == 2:
            names[normalize_name(station[0])].append(i)
    counts = Counter(normalize_name(row["name"]) for row in rows)
    unique, ambiguous, unmatched = [], 0, 0
    for row in rows:
        key = normalize_name(row["name"])
        if counts[key] > 1:
            ambiguous += 1
            continue
        ids = names.get(key, [])
        row["station_index"] = ids[0] if len(ids) == 1 else None
        row["map_status"] = "mapped" if len(ids) == 1 else "ambiguous" if ids else "unmatched"
        ambiguous += len(ids) > 1
        unmatched += not ids
        unique.append(row)
    return {"rows": unique, "matched": sum(r["station_index"] is not None for r in unique),
            "unmatched": unmatched, "ambiguous": ambiguous}


def parse_campaign(blocks, title, stations):
    names, values = blocks
    expected = ["Staging Gap (Parcels)", "Staging Gap - Backlog (Days)", "Sorting Gap (Parcels)",
                "Max Backlog (Parcels)", "Simulation Judgment", "Tactical Plan"]
    header = next((i for i,r in enumerate(values[:15]) if [text(v) for v in r[2:8]] == expected), None)
    if header is None or normalize_name(cell(names[header] if header<len(names) else [],0)) != "facility name":
        raise TrackerError("Campaign columns changed. Expected Facility Name and the U:AB campaign summary.")
    rows = []
    for i in range(header+1, len(names)):
        name = text(cell(names[i],0))
        if not name or normalize_name(name) in {"total", "nationwide", "grand total"}:
            continue
        r = values[i] if i < len(values) else []
        judgment = text(cell(r,6))
        backlog = metric(cell(r,5), integer=True)
        rows.append({"name":name, "source_row":i+1, "backlog":backlog,
                     "projection":metric(cell(r,0),integer=True), "staging_gap":metric(cell(r,2),integer=True),
                     "staging_days":metric(cell(r,3)), "sorting_gap":metric(cell(r,4),integer=True),
                     "judgment":judgment, "plan":text(cell(r,7)),
                     "flagged": (judgment is not None and normalize_name(judgment)!="no issue") or (backlog is not None and backlog>0),
                     "row_url":source_url("campaign",i+1), "action_url":source_url("campaign",i+1,True)})
    parsed = mapped_rows(rows,stations)
    flagged = [r for r in parsed["rows"] if r["flagged"]]
    campaign_name = re.match(r"(\d{1,2}\.\d{1,2})\s+Max Daily Projection", str(cell(values[header],0) or ""),flags=re.I)
    return {**parsed, "campaign": campaign_name[1] if campaign_name else re.sub(r"^Tracker\s*", "",title,flags=re.I),
            "flagged_count":len(flagged), "known_backlog":sum(r["backlog"] or 0 for r in flagged),
            "missing_backlog":sum(r["backlog"] is None for r in flagged),
            "missing_judgment":sum(r["judgment"] is None for r in parsed["rows"])}


def parse_capacity(blocks, title, stations):
    values, forecast = blocks
    expected = ["SOC Name", "First Overcapacity", "Gap at First Overcapacity (SQM)", "Dock Ratio"]
    header = next((i for i,r in enumerate(values[:20]) if [text(v) for v in r[:4]]==expected),None)
    if header is None or len(forecast)<3:
        raise TrackerError("Capacity columns changed. Expected the SOC summary and campaign-day projection horizon.")
    available = metric(cell(values[8],6)) if len(values)>8 else None
    months = [month(v) for v in forecast[2]]
    if not months or any(m is None for m in months) or months != sorted(set(months)):
        raise TrackerError("Capacity projection month headers are invalid. Previous data retained if available.")
    demands = [metric(cell(forecast[0],i)) for i in range(len(months))]
    first = next((i for i,d in enumerate(demands) if available is not None and d is not None and d>available),None)
    incomplete = available is None or any(d is None for d in (demands[:first+1] if first is not None else demands))
    rows = []
    for i in range(header+1,len(values)):
        r=values[i];name=text(cell(r,0))
        if not name or normalize_name(name) in {"total","nationwide","grand total"}:
            continue
        date = month(cell(r,1)); safe=normalize_name(cell(r,1))=="safe"
        rows.append({"name":name,"source_row":i+1,"overload_month":date,
                     "state":"issue" if date else "safe" if safe else "unknown",
                     "gap":metric(cell(r,2)),"dock_ratio":metric(cell(r,3)),
                     "space":metric(cell(r,6)),"model":text(cell(r,5)),"group":text(cell(r,12)),
                     "row_url":source_url("capacity",i+1),"action_url":source_url("capacity",i+1)})
    return {**mapped_rows(rows,stations),"available_space":available,
            "nationwide_overload":months[first] if first is not None and not incomplete else None,
            "nationwide_gap":demands[first]-available if first is not None and not incomplete else None,
            "forecast_complete":not incomplete,"horizon_start":months[0],"horizon_end":months[-1]}


def fetch_planning(kind, service_info, stations, previous=None, reader=read_sheet, now=None):
    stamp=(now or datetime.now(timezone.utc)).isoformat()
    try:
        source=SOURCES[kind]
        blocks,title=reader({"spreadsheet_id":SPREADSHEET_ID,"worksheet_gid":source["worksheet_gid"]},
                            service_info,ranges=source["ranges"])
        parsed=(parse_campaign if kind=="campaign" else parse_capacity)(blocks,title,stations)
        return {**parsed,"status":"ok","checked_at":stamp,"fetched_at":stamp,
                "source_url":source_url(kind),"sheet_title":title,"message":"Google Sheets checked successfully."}
    except TrackerError as error:
        old=dict(previous or {})
        return {**old,"rows":old.get("rows",[]),"status":"cached" if old.get("fetched_at") else "error",
                "checked_at":stamp,"source_url":source_url(kind),"message":str(error)}


class PlanningStore:
    def __init__(self):
        self.lock=Lock();self.snapshots={}

    def get(self,kind,key,service_info,stations,force=False,reader=read_sheet,now=None):
        with self.lock:
            identity=(kind,key);previous=self.snapshots.get(identity)
            if previous and not force and not refresh_due(previous,now):
                return previous
            snapshot=fetch_planning(kind,service_info,stations,previous,reader,now)
            self.snapshots[identity]=snapshot
            return snapshot


def embed_planning(html,snapshot,view):
    if view!="soc" or snapshot is None:
        return html
    payload=json.dumps(snapshot,ensure_ascii=False,separators=(",",":"),allow_nan=False).replace("<","\\u003c").replace("\u2028","\\u2028").replace("\u2029","\\u2029")
    return html.replace(PAYLOAD_TAG,PAYLOAD_TAG.replace("null</script>",payload+"</script>"),1)
