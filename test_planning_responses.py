import csv
import io
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timezone
from urllib.parse import unquote

from planning_responses import (BOOK, GID, HEADERS, ResponseError, ResponseStore,
                                campaign_row, make_response, safe_csv)

PENDING = {"submission_id":"02345678-1234-4234-8234-123456789012", "campaign":"12.12",
           "fetched_at":"2026-12-01T02:00:00Z", "row":{"name":"Example DC", "source_row":8,
           "row_url":"https://docs.google.com/spreadsheets/d/source/edit#gid=1&range=A8",
           "judgment":"Sorting Issue", "backlog":0}}


class Reply:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status
    def json(self):
        return self.data


class Session:
    def __init__(self):
        self.rows, self.writes, self.headers = [], [], HEADERS[:]
        self.status, self.lose_ack = 200, False
    def get(self, url, **kwargs):
        if self.status != 200:
            return Reply({"error":"private server response"}, self.status)
        self.last_url = url
        if "/values/" not in url:
            return Reply({"sheets":[{"properties":{"sheetId":GID,"title":"Responses", "gridProperties":{"rowCount":1000}}}]})
        a1 = unquote(url.split("/values/",1)[1])
        if a1.endswith("A1:L1"):
            return Reply({"values":[self.headers]})
        return Reply({"values":[[r[0]] for r in self.rows] if ":A" in a1 else self.rows})
    def post(self, url, **kwargs):
        self.writes.append((url, kwargs))
        self.rows.extend(kwargs["json"]["values"])
        return Reply({"updates":{} if self.lose_ack else {"updatedRows":1}})
    @contextmanager
    def factory(self, _):
        yield self


class ResponsesTests(unittest.TestCase):
    def test_selection_resolved_from_server(self):
        event = {"type":"planning_input", "source_row":8,"nonce":"fresh_nonce_123", "name":"Forged"}
        self.assertEqual(campaign_row({"rows":[PENDING["row"]]},event)["name"], "Example DC")
        for change in ({"source_row":999}, {"source_row":True}, {"nonce":"<bad>"}, {"type":"other"}):
            self.assertIsNone(campaign_row({"rows":[PENDING["row"]]}, {**event,**change}))
        self.assertIsNone(campaign_row({"rows":[{**PENDING["row"],"plan":"Existing"}]},event))

    def test_validation_and_metadata(self):
        stamp = datetime(2026,12,1,2,tzinfo=timezone.utc)
        row = make_response(PENDING," office@example.com ","  Allocate additional sorting staff.  ",date(2026,12,4),now=stamp)
        self.assertEqual(row[1],"2026-12-01T09:00:00+07:00")
        self.assertEqual(row[4],"office@example.com")
        self.assertEqual(row[6],"2026-12-04")
        self.assertEqual(row[8],0)
        self.assertEqual(row[-1],"submission")
        for email, plan in (("bad","Long enough plan"), ("a@example.com\nBcc:x@y.com","Long enough plan"),
                            ("a@example.com",""), ("a@example.com","x"*4001)):
            with self.assertRaises(ResponseError):
                make_response(PENDING,email,plan)

    def test_append_raw_once_even_after_ack_lost(self):
        session, store = Session(), ResponseStore()
        row = make_response(PENDING,"office@example.com","=A1 is literal user text")
        session.lose_ack = True
        with self.assertRaises(ResponseError):
            store.save({},row,session_factory=session.factory)
        self.assertEqual(store.save({},row,session_factory=session.factory),"already_saved")
        self.assertEqual(len(session.writes),1)
        url, args = session.writes[0]
        self.assertIn(BOOK,url)
        self.assertEqual(args["params"],{"valueInputOption":"RAW","insertDataOption":"INSERT_ROWS"})
        self.assertEqual(args["json"]["values"][0][5],"=A1 is literal user text")

    def test_headers_and_permission_fail_closed(self):
        session, store = Session(), ResponseStore()
        row = make_response(PENDING,"office@example.com","Allocate extra staff.")
        session.headers = ["Changed"]
        with self.assertRaisesRegex(ResponseError,"headers changed"):
            store.save({},row,session_factory=session.factory)
        session.status = 403
        with self.assertRaisesRegex(ResponseError,"Editor access"):
            store.export({},session_factory=session.factory)
        self.assertFalse(session.writes)

    def test_csv_is_safe_complete_and_deduplicated(self):
        row = make_response(PENDING,"office@example.com",'  =HYPERLINK("url")\nwith, commas')
        data = safe_csv([row,row,["test"]])
        parsed = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        self.assertEqual(parsed[0],HEADERS)
        self.assertEqual(len(parsed),2)
        self.assertTrue(parsed[1][5].startswith("'="))
        self.assertIn("with, commas",parsed[1][5])
        session = Session()
        session.rows = [row]
        self.assertEqual(ResponseStore().export({},session_factory=session.factory),data)


if __name__ == "__main__":
    unittest.main()
