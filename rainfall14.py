"""Public ECMWF IFS rainfall snapshot. No facility data or credentials leave the app."""
from __future__ import annotations

import gzip
import json
import math
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

SOURCE = "https://www.ecmwf.int/en/forecasts/datasets/open-data"
TAG = '<script id="rainfall-outlook" type="application/json">null</script>'
GRID = {"north": 6.5, "west": 94.0, "step": 0.25, "rows": 73, "cols": 191}
COUNT = GRID["rows"] * GRID["cols"]
HERE = Path(__file__).resolve().parent


class RainfallError(ValueError):
    pass


def utc(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        return stamp.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def latest_cycle(now=None):
    """00/12 UTC long runs, allowing nine hours for full publication."""
    ready = (now or datetime.now(timezone.utc)) - timedelta(hours=9)
    return ready.replace(hour=12 if ready.hour >= 12 else 0, minute=0, second=0, microsecond=0)


def windows(run, now=None):
    """Fourteen 00-to-00 UTC periods; never invent a pre-run accumulation."""
    now = now or datetime.now(timezone.utc)
    first = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if first < run:
        first = (run + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    steps = [int(((first + timedelta(days=i)) - run).total_seconds()/3600) for i in range(15)]
    if steps[0] < 0 or steps[-1] > 360:
        raise RainfallError("This run cannot supply fourteen daily periods at the requested dates.")
    return steps


def validate(data, now=None):
    now = now or datetime.now(timezone.utc)
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("grid") != GRID:
        raise RainfallError("Unsupported rainfall grid.")
    issued = utc(data.get("issued_at")); generated = utc(data.get("generated_at"))
    if (not issued or not generated or issued > now + timedelta(minutes=15)
            or issued.hour not in (0, 12) or issued.minute or issued.second
            or generated < issued or generated > now + timedelta(minutes=15)
            or data.get("model") != "ECMWF IFS control" or data.get("units") != "mm/24h"):
        raise RainfallError("Invalid rainfall source, units or issue time.")
    periods = data.get("periods")
    if not isinstance(periods, list) or len(periods) != 14:
        raise RainfallError("A complete fourteen-period snapshot is required.")
    previous = None
    for period in periods:
        if not isinstance(period, dict):
            raise RainfallError("Invalid daily rainfall period.")
        start, end = utc(period.get("start")), utc(period.get("end"))
        values = period.get("mm")
        if (not start or not end or end-start != timedelta(days=1)
                or start.hour or start.minute or start.second or start < issued
                or end > issued + timedelta(hours=360) or (previous and start != previous)
                or not isinstance(values, list) or len(values) != COUNT):
            raise RainfallError("Invalid daily rainfall period or grid length.")
        for value in values:
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                      or not math.isfinite(value) or not 0 <= value <= 10000):
                raise RainfallError("Invalid rainfall value.")
        if sum(v is None for v in values) > COUNT * .05:
            raise RainfallError("Rainfall coverage is incomplete.")
        previous = end
    return data


@lru_cache(maxsize=3)
def _load(path, modified, size):
    with gzip.open(path, "rb") as file:
        raw = file.read(8_000_001)
    if len(raw) > 8_000_000:
        raise RainfallError("Rainfall snapshot is too large.")
    return validate(json.loads(raw))


def payload(view, folder=HERE, now=None):
    if view != "general":
        return None
    now = now or datetime.now(timezone.utc)
    try:
        path = Path(folder) / "rainfall_14d.json.gz"
        stat = path.stat()
        data = _load(str(path), stat.st_mtime_ns, stat.st_size)
        issued = utc(data["issued_at"])
        health = {}
        try:
            health = json.loads((Path(folder)/"rainfall_status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        overdue = (now-issued).total_seconds() > 30*3600
        failed = health.get("state") == "failed"
        usable = sum(utc(p["end"]) > now for p in data["periods"])
        message = ("Previous forecast retained; the latest scheduled check failed. " if failed else "")
        if overdue:
            message += "Forecast update is overdue. "
        if not usable:
            message += "All forecast periods have expired. "
        return {**data, "status": "cached" if failed or overdue else "ok", "message": message,
                "last_checked_at": health.get("checked_at"), "source_url": SOURCE,
                "license": "CC BY 4.0", "available_periods": usable}
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "unavailable", "periods": [], "source_url": SOURCE,
                "message": "The 14-day rainfall snapshot is not available. BMKG forecasts remain available below."}


def embed_rainfall(html, view, folder=HERE, now=None):
    data = json.dumps(payload(view, folder, now), ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return html.replace(TAG, TAG.replace("null</script>", data+"</script>"), 1)
