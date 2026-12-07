"""Download only official ECMWF tp byte ranges; create a small Indonesia rainfall grid."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen

from rainfall14 import GRID, COUNT, RainfallError, latest_cycle, utc, validate, windows

LOG = logging.getLogger("rainfall")
ROOT = "https://data.ecmwf.int/forecasts"


def field_url(run, step):
    stamp = run.strftime("%Y%m%d%H0000")
    return f"{ROOT}/{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{stamp}-{step}h-oper-fc"


def read_url(url, limit, byte_range=None):
    headers = {"User-Agent": "SPX-ForceMajeureWatch/1.0 (public ECMWF rainfall subset)"}
    if byte_range:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    with urlopen(Request(url, headers=headers), timeout=20) as response:
        if byte_range:
            expected = f"bytes {byte_range[0]}-{byte_range[1]}/"
            if response.status != 206 or not response.headers.get("Content-Range", "").startswith(expected):
                raise RainfallError("ECMWF did not return the requested single-field byte range.")
        raw = response.read(limit+1)
    if len(raw) > limit:
        raise RainfallError("Source response exceeds the single-field size limit.")
    return raw


def index_field(raw, run, step):
    rows = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    selected = [r for r in rows if r.get("param") == "tp" and r.get("levtype") == "sfc"
                and r.get("type") == "fc" and r.get("stream") == "oper"
                and r.get("date") == run.strftime("%Y%m%d")
                and str(r.get("time")).zfill(4) == run.strftime("%H%M")
                and str(r.get("step")) == str(step)]
    if len(selected) != 1:
        raise RainfallError("A unique rainfall field for this run and lead time is unavailable.")
    row = selected[0]; offset, length = row.get("_offset"), row.get("_length")
    if type(offset) is not int or type(length) is not int or offset < 0 or not 16 < length < 12_000_000:
        raise RainfallError("Invalid source byte range.")
    return offset, length


def decode_field(raw, run, step):
    import eccodes as ec
    import numpy as np
    if raw[:4] != b"GRIB" or raw[-4:] != b"7777":
        raise RainfallError("The rainfall response is not one complete GRIB field.")
    handle = ec.codes_new_from_message(raw)
    try:
        checks = {"shortName": "tp", "units": "m", "stepType": "accum", "startStep": 0,
                  "endStep": step, "dataDate": int(run.strftime("%Y%m%d")),
                  "dataTime": int(run.strftime("%H%M")), "gridType": "regular_ll",
                  "Ni": 1440, "Nj": 721, "iScansNegatively": 0,
                  "jScansPositively": 0, "jPointsAreConsecutive": 0,
                  "alternativeRowScanning": 0}
        for key, expected in checks.items():
            if ec.codes_get(handle, key) != expected:
                raise RainfallError(f"Unexpected rainfall field metadata: {key}.")
        for key, expected in {"latitudeOfFirstGridPointInDegrees": 90,
                              "iDirectionIncrementInDegrees": .25,
                              "jDirectionIncrementInDegrees": .25}.items():
            if abs(ec.codes_get(handle, key)-expected) > 1e-6:
                raise RainfallError("Unsupported rainfall grid alignment.")
        origin = float(ec.codes_get(handle, "longitudeOfFirstGridPointInDegrees"))
        if not 0 <= origin < 360 or abs(origin/.25-round(origin/.25)) > 1e-6:
            raise RainfallError("Unsupported longitude grid origin.")
        columns = grid_columns(origin)
        values = ec.codes_get_values(handle).reshape(721, 1440)
        values = values[334:407, :][:, columns].copy().reshape(-1)
        missing = ec.codes_get(handle, "missingValue")
        values[(~np.isfinite(values)) | (values == missing) | (abs(values) > 100)] = np.nan
        error = float(ec.codes_get(handle, "packingError"))
        if not 0 <= error < .01:
            raise RainfallError("Unsupported precipitation packing precision.")
        return values, error
    finally:
        ec.codes_release(handle)


def grid_columns(origin):
    return [(round((GRID["west"]-origin)/.25)+i) % 1440 for i in range(GRID["cols"])]


def fetch_field(run, step):
    base = field_url(run, step)
    offset, length = index_field(read_url(base+".index", 2_000_000), run, step)
    raw = read_url(base+".grib2", length, (offset, offset+length-1))
    if len(raw) != length:
        raise RainfallError("Truncated rainfall field.")
    values, error = decode_field(raw, run, step)
    LOG.info("Validated rainfall lead %sh (%s bytes)", step, len(raw))
    return values, error, {"step_hours": step, "url": base+".grib2", "sha256": hashlib.sha256(raw).hexdigest()}


def daily_values(before, after, tolerance):
    if len(before) != len(after):
        raise RainfallError("Cumulative grids have different shapes.")
    result = []
    for a, b in zip(before, after):
        if a is None or b is None or not math.isfinite(a) or not math.isfinite(b):
            result.append(None)
            continue
        delta = float(b-a)
        if delta < -tolerance:
            raise RainfallError("Cumulative rainfall decreases beyond GRIB packing precision; snapshot rejected.")
        result.append(round(max(0, delta)*1000, 1))  # metres -> mm per 24 hours
    return result


def build(run, now=None, reader=fetch_field):
    now = now or datetime.now(timezone.utc)
    steps = windows(run, now)
    fields = {0: ([0.0]*COUNT, 0, None)}  # accumulated precipitation since run start is zero at lead 0
    # Probe the furthest lead first; never publish a ten-day run as fourteen days.
    fields[steps[-1]] = reader(run, steps[-1])
    pending = [s for s in steps if s not in fields]
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(reader, run, step): step for step in pending}
        for future in as_completed(futures):
            fields[futures[future]] = future.result()
    periods = []
    for first, last in zip(steps, steps[1:]):
        a, ae, _ = fields[first]; b, be, _ = fields[last]
        periods.append({"start": (run+timedelta(hours=first)).isoformat(),
                        "end": (run+timedelta(hours=last)).isoformat(),
                        "mm": daily_values(a, b, ae+be+1e-9)})
    return validate({"schema": 1, "model": "ECMWF IFS control", "units": "mm/24h",
                     "source_url": "https://www.ecmwf.int/en/forecasts/datasets/open-data",
                     "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
                     "attribution": "ECMWF open data. Modified: Indonesia subset, 24-hour differences, metres to millimetres, rounded to 0.1 mm.",
                     "grid": GRID, "issued_at": run.isoformat(), "generated_at": now.isoformat(),
                     "periods": periods, "fields": [fields[s][2] for s in sorted(fields) if fields[s][2]]}, now)


def atomic(path, raw):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(raw); temp = file.name
    try:
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    now = datetime.now(timezone.utc); target = latest_cycle(now)
    path = args.folder/"rainfall_14d.json.gz"; status = args.folder/"rainfall_status.json"
    old = None
    try:
        old = validate(json.loads(gzip.decompress(path.read_bytes())), now)
    except (OSError, ValueError, TypeError):
        pass
    if old and utc(old["issued_at"]) >= target and not args.force:
        LOG.info("Current complete model run is already published; no download needed.")
        return 0
    errors = []
    for run in (target, target-timedelta(hours=12)):
        if old and (utc(old["issued_at"]) > run or
                    (utc(old["issued_at"]) == run and not args.force)):
            break
        try:
            data = build(run, now)
            data["generated_at"] = datetime.now(timezone.utc).isoformat()
            atomic(path, gzip.compress(json.dumps(data, separators=(",", ":"), allow_nan=False).encode(), mtime=0))
            atomic(status, json.dumps({"state": "ok", "checked_at": now.isoformat(),
                                      "issued_at": data["issued_at"]}, indent=2).encode())
            LOG.info("Published 14 daily grids; run %s; %s compressed bytes", run.isoformat(), path.stat().st_size)
            return 0
        except Exception as error:
            LOG.error("Run %s unavailable: %s", run.isoformat(), error)
            errors.append(str(error)[:220])
    atomic(status, json.dumps({"state": "failed", "checked_at": now.isoformat(),
                               "message": "Latest ECMWF refresh failed; previous forecast retained.",
                               "details": errors}, indent=2).encode())
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
