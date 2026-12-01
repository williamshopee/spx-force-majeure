"""SOC campaign responses. Credentials and response contents stay server-side."""
from __future__ import annotations

import csv
import io
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from urllib.parse import quote
from uuid import UUID

BOOK = "1kc8jQsVd2eVzBHfzDQpW4KeHq2AEDQPsaYE2oy4AWsU"
GID = 834903915
URL = f"https://docs.google.com/spreadsheets/d/{BOOK}/edit#gid={GID}"
HEADERS = ["Submission ID", "Submitted at (WIB)", "Campaign", "Facility", "Office email",
           "Tactical plan", "Target date", "Source judgment", "Source backlog (parcels)",
           "Source snapshot at", "Source row URL", "Record type"]
MAX_ROWS = 100000
WIB = timezone(timedelta(hours=7), "WIB")


class ResponseError(Exception):
    """Safe message for form/export failures; never includes a response body."""


def campaign_row(snapshot, event):
    """Resolve client selection against server data; no client-provided metrics."""
    if not isinstance(event, dict) or event.get("type") != "planning_input":
        return None
    nonce = event.get("nonce")
    if not isinstance(nonce, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", nonce):
        return None
    row_id = event.get("source_row")
    if type(row_id) is not int:
        return None
    found = [r for r in (snapshot or {}).get("rows", []) if r.get("source_row") == row_id]
    return dict(found[0]) if len(found) == 1 and not found[0].get("plan") else None


def make_response(pending, email, plan, target=None, *, now=None):
    """Validate all user fields independently of the browser."""
    email, plan = str(email or "").strip(), str(plan or "").strip()
    if len(email) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}", email):
        raise ResponseError("Enter a valid office email address.")
    if not 10 <= len(plan) <= 4000 or any(ord(c) < 32 and c not in "\n\r\t" for c in plan):
        raise ResponseError("Enter a tactical plan between 10 and 4,000 characters.")
    try:
        submission_id = str(UUID(pending["submission_id"]))
        row = pending["row"]
        if not row.get("name") or not pending.get("campaign") or not row.get("row_url"):
            raise ValueError
        if target is not None and type(target) is not date:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ResponseError("Reopen Need input from the campaign table before submitting.") from None
    stamp = (now or datetime.now(WIB)).astimezone(WIB)
    return [submission_id, stamp.isoformat(timespec="seconds"), pending["campaign"], row["name"],
            email, plan, target.isoformat() if target else "", row.get("judgment") or "",
            row.get("backlog") if row.get("backlog") is not None else "",
            pending.get("fetched_at") or "", row["row_url"], "submission"]


def safe_csv(rows):
    """Neutralize spreadsheet formulas in CSV without changing saved RAW text."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(HEADERS)
    seen = set()
    for row in rows:
        row = (list(row) + [""] * len(HEADERS))[:len(HEADERS)]
        if row[-1] != "submission" or not row[0] or row[0] in seen:
            continue
        seen.add(row[0])
        def cell(value):
            value = str(value)
            return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value
        writer.writerow([cell(v) for v in row])
    return output.getvalue().encode("utf-8-sig")


@contextmanager
def authorized_session(service_info):
    from google.oauth2.service_account import Credentials
    from google.auth.transport.requests import AuthorizedSession
    from google.auth.exceptions import GoogleAuthError
    from requests.exceptions import RequestException
    try:
        info = dict(service_info)
        info["token_uri"] = "https://oauth2.googleapis.com/token"
        credentials = Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
        with AuthorizedSession(credentials, refresh_timeout=20) as session:
            yield session
    except ResponseError:
        raise
    except (GoogleAuthError, RequestException, ValueError, KeyError, TypeError):
        raise ResponseError("Could not confirm the Google Sheets operation. Your form is retained. Retry to check whether it was saved.") from None


class ResponseStore:
    """Serialize app writes and check durable submission IDs before retrying."""
    def __init__(self):
        self.lock = Lock()

    @staticmethod
    def _request(session, method, suffix="", **kwargs):
        response = getattr(session, method)(f"https://sheets.googleapis.com/v4/spreadsheets/{BOOK}" + suffix, timeout=20, **kwargs)
        if response.status_code in (401, 403, 404):
            raise ResponseError("The response workbook is unavailable to the app. Its service account needs Editor access to the response workbook.")
        if response.status_code != 200:
            raise ResponseError("Google Sheets did not confirm the operation. Retry to check whether your submission was saved.")
        try:
            return response.json()
        except ValueError:
            raise ResponseError("Google Sheets returned an unreadable result. Please retry.") from None

    def _table(self, session):
        metadata = self._request(session, "get", params={"fields":"sheets(properties(sheetId,title,gridProperties(rowCount)))"})
        props = next((s["properties"] for s in metadata.get("sheets", []) if s["properties"]["sheetId"] == GID), None)
        if not props:
            raise ResponseError("The configured Responses tab was not found.")
        prefix = "'" + props["title"].replace("'", "''") + "'!"
        head = self._values(session, prefix + "A1:L1")
        if head != [HEADERS]:
            raise ResponseError("The response headers changed. Ask the app owner to restore the response table.")
        count = props.get("gridProperties", {}).get("rowCount", 0)
        if not isinstance(count, int) or not 1 <= count <= MAX_ROWS:
            raise ResponseError("The response table exceeds the app export limit. Export directly from Google Sheets.")
        return prefix, count

    def _values(self, session, a1):
        return self._request(session, "get", "/values/" + quote(a1, safe=""), params={"valueRenderOption":"UNFORMATTED_VALUE"}).get("values", [])

    def save(self, service_info, row, *, session_factory=authorized_session):
        if len(row) != len(HEADERS) or row[-1] != "submission":
            raise ResponseError("Invalid response record.")
        with self.lock, session_factory(service_info) as session:
            prefix, count = self._table(session)
            for start in range(2, count + 1, 1000):
                ids = self._values(session, f"{prefix}A{start}:A{min(start+999,count)}")
                if any(r and r[0] == row[0] for r in ids):
                    return "already_saved"
            data = self._request(session, "post", "/values/" + quote(prefix + "A:L", safe="") + ":append",
                                 params={"valueInputOption":"RAW", "insertDataOption":"INSERT_ROWS"},
                                 json={"majorDimension":"ROWS", "values":[row]})
            if data.get("updates", {}).get("updatedRows") != 1:
                raise ResponseError("The save could not be confirmed. Retry to check your submission ID before writing again.")
            return "saved"

    def export(self, service_info, *, session_factory=authorized_session):
        with self.lock, session_factory(service_info) as session:
            prefix, count = self._table(session)
            rows = []
            for start in range(2, count + 1, 1000):
                rows.extend(self._values(session, f"{prefix}A{start}:L{min(start+999,count)}"))
            return safe_csv(rows)
