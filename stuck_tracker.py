"""Private, read-only SOC tracker connection. Never writes tracker data to disk."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import re
from threading import Lock
from urllib.parse import quote

HEADERS = ["SOC", "# absolute", "% of inbound", "%_stuck_still_alive",
           "Stuck Aging < 16 Days", "Most Last Status", "% of Last Status"]
THRESHOLD_HEADERS = ["SOC", "Stuck Aging < 16 Days", "Region", "# absolute",
                     "%_stuck_still_alive", "Most Last Status", "% of Last Status", "% of inbound"]
REFRESH_SECONDS = 20 * 60 * 60
RETRY_SECONDS = 5 * 60
PAYLOAD_TAG = '<script id="stuck-tracker" type="application/json">null</script>'


def refresh_due(snapshot, now=None):
    """Healthy reads last 20 hours; failed checks can recover after five minutes."""
    if not snapshot or snapshot.get("status") == "unconfigured":
        return False
    try:
        checked = datetime.fromisoformat(snapshot["checked_at"].replace("Z", "+00:00"))
        if checked.tzinfo is None:
            return True
        failed = snapshot.get("status") != "ok" or (snapshot.get("threshold") or {}).get("status") in {"cached", "error"}
        interval = RETRY_SECONDS if failed else REFRESH_SECONDS
        return ((now or datetime.now(timezone.utc)) - checked).total_seconds() >= interval
    except (KeyError, ValueError, TypeError, AttributeError):
        return True


class TrackerError(Exception):
    """An expected connection/layout error with a safe, user-facing message."""


class SnapshotStore:
    """Process-memory last-good data, isolated by source and credential identity."""
    def __init__(self):
        self.lock = Lock()
        self.snapshots = {}

    def refresh(self, key, settings, service_info, stations, reader=None, *, force=True, now=None):
        with self.lock:
            previous = self.snapshots.get(key)
            if not force and previous and not refresh_due(previous, now):
                return previous
            snapshot = fetch_snapshot(settings, service_info, stations,
                                      previous=previous, reader=reader or read_sheet, now=now)
            # Failed attempts retain last-good rows while recording a short retry delay.
            self.snapshots[key] = snapshot
            return snapshot


def normalize_name(value):
    # Whitespace and case only. No fuzzy matching, removed prefixes or aliases.
    return " ".join(str(value or "").split()).casefold()


def number(value, percent=False):
    text = str(value if value is not None else "").strip()
    if not text or text.startswith("#"):
        return None
    if percent and not text.endswith("%"):
        return None  # API is requested as FORMATTED_VALUE; don't guess ratios.
    if not percent and text.endswith("%"):
        return None
    try:
        result = float(text.rstrip("%").replace(",", ""))
    except ValueError:
        return None
    if not math.isfinite(result) or result < 0 or (not percent and not result.is_integer()):
        return None
    # Inbound share may exceed 100%; preserve the source rather than clamping it.
    return result if percent else int(result)


def parse_rows(values, stations):
    header = next((i for i, row in enumerate(values[:20])
                   if [str(v or "").strip() for v in row[:7]] == HEADERS), None)
    if header is None:
        raise TrackerError("Tracker columns changed. Expected the SOC summary in columns A:G.")
    names = defaultdict(list)
    for i, station in enumerate(stations):
        if station[3] == 2:
            names[normalize_name(station[0])].append(i)
    candidates = []
    for row in values[header + 1:]:
        row = list(row[:7]) + [""] * max(0, 7 - len(row))
        key = normalize_name(row[0])
        if not key or key in {"nationwide", "total", "grand total"}:
            continue
        # A name-only row is not a zero-volume SOC report.
        if not any(str(v or "").strip() for v in row[1:]):
            continue
        candidates.append((key, row))
    if not candidates:
        raise TrackerError("Tracker has no populated SOC summary rows. Previous data is retained if available.")
    counts = Counter(key for key, _ in candidates)
    result, unmatched, ambiguous, invalid = {}, 0, set(), 0
    ranking = []
    non_soc_names = {normalize_name(s[0]) for s in stations if s[3] != 2}
    for key, row in candidates:
        if counts[key] > 1 or len(names.get(key, [])) > 1:
            ambiguous.add(key)
            continue
        absolute_count = number(row[1])
        if absolute_count is not None and (key in names or key not in non_soc_names):
            ranking.append({"name": " ".join(str(row[0]).split()), "absolute": absolute_count,
                            "station_index": names[key][0] if key in names else None})
        if key not in names:
            unmatched += 1
            continue
        absolute, inbound, alive, aging, status, share = row[1:7]
        metrics = {
            "absolute": number(absolute), "inbound_pct": number(inbound, True),
            "alive_pct": number(alive, True), "aging_lt16": number(aging),
            "last_status": None if str(status).startswith("#") else str(status or "").strip() or None,
            "last_status_pct": number(share, True),
        }
        if all(value is None for value in metrics.values()):
            invalid += 1
            continue
        result[str(names[key][0])] = metrics
    ranking.sort(key=lambda item: (-item["absolute"], normalize_name(item["name"])))
    return {"rows": result, "top_stuck": ranking[:10], "ranked_socs": len(ranking),
            "matched": len(result), "unmatched": unmatched,
            "ambiguous": len(ambiguous), "invalid": invalid, "source_rows": len(candidates)}


def parse_threshold_rows(values, stations):
    """Membership in the sheet's I:P table is authoritative; do not refilter it.

    Q contains facility-lead contacts and is intentionally not requested or embedded.
    """
    table = [list(row[8:16]) for row in values]
    header = next((i for i, row in enumerate(table[:20])
                   if [str(v or "").strip() for v in row] == THRESHOLD_HEADERS), None)
    if header is None:
        raise TrackerError("Threshold-list columns changed. Expected the prefiltered SOC table in I:P.")
    names = defaultdict(list)
    for i, station in enumerate(stations):
        if station[3] == 2:
            names[normalize_name(station[0])].append(i)
    candidates = []
    for row in table[header + 1:]:
        row += [""] * (8 - len(row))
        key = normalize_name(row[0])
        if key.startswith("#"):
            raise TrackerError("The threshold list contains a sheet formula error. Previous list retained if available.")
        if key and key not in {"nationwide", "total", "grand total"}:
            candidates.append((key, row))
    duplicates = Counter(key for key, _ in candidates)
    rows, unmatched, ambiguous = {}, 0, set()
    for key, row in candidates:
        if duplicates[key] > 1 or len(names.get(key, [])) > 1:
            ambiguous.add(key)
            continue
        if key not in names:
            unmatched += 1
            continue
        name, aging, region, absolute, alive, status, share, inbound = row
        rows[str(names[key][0])] = {
            "absolute": number(absolute), "aging_lt16": number(aging),
            "inbound_pct": number(inbound, True), "alive_pct": number(alive, True),
            "last_status": None if str(status).startswith("#") else str(status or "").strip() or None,
            "last_status_pct": number(share, True), "region": str(region or "").strip() or None,
        }
    return {"rows": rows, "matched": len(rows), "unmatched": unmatched,
            "ambiguous": len(ambiguous), "source_rows": len(candidates)}


def read_sheet(settings, service_info, *, ranges=None):
    """Read bounded summaries; optional ranges omit unrelated/contact columns."""
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession
    from google.auth.exceptions import RefreshError, TransportError
    from requests.exceptions import RequestException

    sheet_id = str(settings.get("spreadsheet_id", ""))
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", sheet_id):
        raise TrackerError("Set the tracker spreadsheet_id in Streamlit Secrets.")
    try:
        gid = int(settings["worksheet_gid"])
    except (KeyError, ValueError, TypeError):
        raise TrackerError("Set worksheet_gid in Streamlit Secrets.") from None
    if ranges is not None:
        if not 1 <= len(ranges) <= 3:
            raise TrackerError("Invalid summary ranges.")
        for item in ranges:
            match = re.fullmatch(r"([A-Z]{1,2})([1-9][0-9]{0,2}):([A-Z]{1,2})([1-9][0-9]{0,2})", item)
            if not match:
                raise TrackerError("Invalid bounded summary range.")
            a, start, b, end = match.groups()
            col = lambda label: sum((ord(c)-64)*26**i for i,c in enumerate(reversed(label)))
            if int(end)<int(start) or col(b)<col(a) or (int(end)-int(start)+1)*(col(b)-col(a)+1)>50000:
                raise TrackerError("Summary range exceeds the read limit.")
    info = dict(service_info)
    info["token_uri"] = "https://oauth2.googleapis.com/token"
    try:
        try:
            credentials = Credentials.from_service_account_info(
                info, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
        except (ValueError, KeyError, TypeError):
            raise TrackerError("The saved service-account configuration is invalid. Check Streamlit Secrets without sharing the private key.") from None
        with AuthorizedSession(credentials, refresh_timeout=20) as session:
            base = "https://sheets.googleapis.com/v4/spreadsheets/" + sheet_id

            def get(url, params):
                response = session.get(url, params=params, timeout=20)
                if response.status_code in (401, 403):
                        raise TrackerError("Google denied access. Enable Sheets API and share the source workbook with the service account as Viewer.")
                if response.status_code == 404:
                    raise TrackerError("Tracker not found or not shared with the service account.")
                if response.status_code != 200:
                    raise TrackerError("Google Sheets could not be checked. The connection will retry automatically.")
                return response.json()

            metadata = get(base, {"fields": "sheets(properties(sheetId,title))"})
            title = next((s["properties"]["title"] for s in metadata.get("sheets", [])
                          if s["properties"]["sheetId"] == gid), None)
            if title is None:
                raise TrackerError("The configured tracker tab was not found.")
            prefix = "'" + title.replace("'", "''") + "'!"
            if ranges is not None:
                data = get(base + "/values:batchGet", {"ranges": [prefix+r for r in ranges],
                           "valueRenderOption": "FORMATTED_VALUE"})
                blocks = data.get("valueRanges", [])
                if len(blocks) != len(ranges):
                    raise TrackerError("Google Sheets returned an incomplete summary response.")
                values = [block.get("values", []) for block in blocks]
                for item, rows in zip(ranges, values):
                    first_row = int(re.search(r"^[A-Z]+([0-9]+)", item)[1])
                    last_row = int(re.search(r":[A-Z]+([0-9]+)$", item)[1])
                    row_limit = last_row - first_row + 1
                    # Long tables need a blank buffer before the boundary; fixed
                    # short ranges (e.g. three forecast rows) may be fully populated.
                    if row_limit >= 100 and len(rows) >= row_limit:
                        raise TrackerError("Planning summary reached its row limit. Review the source range before refreshing.")
                return values, title
            cell_range = prefix + "A1:P1000"
            data = get(base + "/values/" + quote(cell_range, safe=""),
                       {"valueRenderOption": "FORMATTED_VALUE"})
            values = data.get("values", [])
            if len(values) >= 1000:
                raise TrackerError("Tracker summary reached the read limit. Review the source range before refreshing.")
            return values, title
    except TrackerError:
        raise
    except RefreshError as error:
        if getattr(error, "retryable", False):
            raise TrackerError("Google authentication is temporarily unavailable. The app will retry automatically.") from None
        raise TrackerError("Google rejected service-account authentication. Check that the configured key and account are active.") from None
    except (TransportError, RequestException, TimeoutError, ConnectionError):
        raise TrackerError("A temporary network error prevented the Google Sheets check. The app will retry automatically.") from None
    except Exception:
        # Never print auth exceptions, tokens, private keys or raw API responses.
        raise TrackerError("The Google Sheets connection could not finish. The app will retry automatically; use Account → Refresh data to retry now.") from None


def fetch_snapshot(settings, service_info, stations, previous=None, reader=read_sheet, now=None):
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    try:
        values, title = reader(settings, service_info)
        parsed = parse_rows(values, stations)
        try:
            threshold = {**parse_threshold_rows(values, stations), "status": "ok",
                         "checked_at": stamp, "fetched_at": stamp,
                         "message": "Uses the sheet's prefiltered SOC list; no additional threshold is applied."}
        except TrackerError as error:
            old_threshold = dict((previous or {}).get("threshold") or {})
            threshold = {**old_threshold, "rows": old_threshold.get("rows", {}),
                         "status": "cached" if old_threshold.get("fetched_at") else "error",
                         "checked_at": stamp, "message": str(error)}
        return {**parsed, "status": "ok", "checked_at": stamp, "fetched_at": stamp,
                "threshold": threshold,
                "sheet_title": title, "source_url": "https://docs.google.com/spreadsheets/d/" +
                settings["spreadsheet_id"] + "/edit#gid=" + str(settings["worksheet_gid"]),
                "message": "Google Sheets checked successfully."}
    except TrackerError as error:
        old = dict(previous or {})
        if old.get("threshold"):
            old["threshold"] = {**old["threshold"], "status": "cached" if old["threshold"].get("fetched_at") else "error",
                                "checked_at": stamp, "message": str(error)}
        return {**old, "rows": old.get("rows", {}), "status": "cached" if old.get("fetched_at") else "error",
                "checked_at": stamp, "message": str(error)}


def embed_snapshot(html, snapshot, view):
    # General account only. Static builds and the SOC account keep null.
    if view != "general" or snapshot is None:
        return html
    payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    payload = payload.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return html.replace(PAYLOAD_TAG, PAYLOAD_TAG.replace("null</script>", payload + "</script>"), 1)
