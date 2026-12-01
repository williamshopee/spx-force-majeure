import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from capacity_planning import (PAYLOAD_TAG, PlanningStore, embed_planning, fetch_planning,
                               metric, month, parse_campaign, parse_capacity)
from stuck_tracker import TrackerError

STATIONS = [["Example DC", -6, 110, 2, 1], ["Other DC", -7, 110, 2, 1], ["Hub",-6,110,0,1]]

def campaign():
    return [[["Tracker 12.12"],["Facility Name"],["Example DC"],["Other DC"],["Unmapped DC"]],
            [[],["12.12 Max Daily Projection","Actual","Staging Gap (Parcels)","Staging Gap - Backlog (Days)",
                 "Sorting Gap (Parcels)","Max Backlog (Parcels)","Simulation Judgment","Tactical Plan"],
             ["100","90","20","1","5","25","Staging & Sorting Issue","Plan ready"],
             ["50","40","0","0","0","0","No Issue"],
             ["10","10","0","0","1","#REF!","Sorting Issue"]]]

def capacity():
    rows=[[] for _ in range(11)]
    rows[8]=["Nationwide Space (SQM)",None,None,None,None,"SUM","1,000"]
    rows[10]=["SOC Name","First Overcapacity","Gap at First Overcapacity (SQM)","Dock Ratio"]
    rows.extend([["Example DC","Jul-27","50",None,None,"Manual","100"],
                 ["Other DC","Safe",None,"0"],["Unmapped DC"], ["Other future DC","Jan-29","25.5","3.1"]])
    return [rows,[["900","1,100","950"],["900","1,100","950"],["Apr-27","May-27","Jun-27"]]]

class PlanningTests(unittest.TestCase):
    def test_metrics_and_months_do_not_invent_missing_data(self):
        for value in (None,"", "#REF!","NaN","Infinity","-1","30%"):
            self.assertIsNone(metric(value))
        self.assertEqual(metric("0"),0)
        self.assertEqual(metric("1,234.5"),1234.5)
        self.assertIsNone(metric("1.5",integer=True))
        self.assertEqual(month("Apr-27"),"2027-04")
        self.assertIsNone(month("Safe"))
        self.assertIsNone(month("32-Jan-27"))

    def test_campaign_uses_source_judgment_and_max_backlog_not_daily_projection(self):
        result=parse_campaign(campaign(),"Tracker 12.12",STATIONS)
        self.assertEqual(result["campaign"],"12.12")
        self.assertEqual(result["flagged_count"],2)
        self.assertEqual(result["known_backlog"],25)
        self.assertEqual(result["missing_backlog"],1)
        self.assertEqual(result["rows"][0]["plan"],"Plan ready")
        self.assertFalse(result["rows"][1]["flagged"])
        self.assertEqual(result["rows"][0]["station_index"],0)
        self.assertIsNone(result["rows"][2]["station_index"])
        self.assertTrue(result["rows"][0]["action_url"].endswith("&range=AB3"))
        self.assertEqual(parse_campaign(campaign(),"Renamed tab",STATIONS)["campaign"],"12.12")

    def test_campaign_duplicate_source_rows_are_excluded_and_empty_list_is_valid(self):
        blocks=campaign();blocks[0].append(["EXAMPLE DC"]);blocks[1].append(blocks[1][2])
        result=parse_campaign(blocks,"Tracker",STATIONS)
        self.assertEqual(result["ambiguous"],2)
        self.assertNotIn("Example DC",[r["name"] for r in result["rows"]])
        self.assertEqual(parse_campaign([campaign()[0][:2],campaign()[1][:2]],"Tracker",STATIONS)["rows"],[])

    def test_capacity_preserves_authoritative_dates_and_individual_gaps(self):
        result=parse_capacity(capacity(),"Capacity",STATIONS)
        self.assertEqual(result["available_space"],1000)
        self.assertEqual(result["nationwide_overload"],"2027-05")
        self.assertEqual(result["nationwide_gap"],100)
        self.assertEqual(result["rows"][0]["overload_month"],"2027-07")
        self.assertEqual(result["rows"][0]["gap"],50)
        self.assertIsNone(result["rows"][0]["dock_ratio"])
        self.assertEqual(result["rows"][1]["dock_ratio"],0)
        self.assertEqual(result["rows"][1]["state"],"safe")
        self.assertEqual(result["rows"][2]["state"],"unknown")

    def test_capacity_no_crossing_and_incomplete_forecast_are_distinct(self):
        data=capacity();data[1][0]=["900","999","950"]
        result=parse_capacity(data,"Capacity",STATIONS)
        self.assertIsNone(result["nationwide_overload"])
        self.assertTrue(result["forecast_complete"])
        data[1][0]=["#REF!","1100","950"]
        result=parse_capacity(data,"Capacity",STATIONS)
        self.assertIsNone(result["nationwide_overload"],"missing early demand cannot produce a false earliest date")
        self.assertFalse(result["forecast_complete"])
        data[1][2]=["Jun-27","Apr-27","May-27"]
        with self.assertRaises(TrackerError):parse_capacity(data,"Capacity",STATIONS)

    def test_layout_errors_retain_original_snapshot_and_independent_menu_cache(self):
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        reader=MagicMock(return_value=(campaign(),"Tracker 12.12"))
        store=PlanningStore()
        first=store.get("campaign","one",{},STATIONS,reader=reader,now=now)
        self.assertEqual(reader.call_args.kwargs["ranges"],("B1:B300","U1:AB300"))
        store.get("campaign","one",{},STATIONS,reader=reader,now=now+timedelta(hours=19))
        self.assertEqual(reader.call_count,1)
        reader.side_effect=TrackerError("Unavailable")
        failed=store.get("campaign","one",{},STATIONS,reader=reader,now=now+timedelta(hours=20))
        self.assertEqual(failed["rows"],first["rows"])
        self.assertEqual(failed["fetched_at"],first["fetched_at"])
        self.assertEqual(failed["status"],"cached")
        store.get("campaign","one",{},STATIONS,reader=reader,now=now+timedelta(hours=20,minutes=4))
        self.assertEqual(reader.call_count,2)
        store.get("campaign","one",{},STATIONS,reader=reader,now=now+timedelta(hours=20,minutes=5))
        self.assertEqual(reader.call_count,3)
        self.assertEqual(store.get("capacity","one",{},STATIONS,reader=reader,now=now)["status"],"error")
        self.assertEqual(store.get("campaign","different",{},STATIONS,reader=reader,now=now)["status"],"error")
        reader.side_effect=None
        self.assertEqual(store.get("campaign","one",{},STATIONS,force=True,reader=reader,now=now)["status"],"ok")

    def test_header_error_retains_data_but_healthy_empty_clears(self):
        first=fetch_planning("campaign",{},STATIONS,reader=lambda *a,**k:(campaign(),"Tracker"))
        failed=fetch_planning("campaign",{},STATIONS,first,reader=lambda *a,**k:([[[]],[[]]],"Changed"))
        self.assertEqual(failed["status"],"cached")
        self.assertEqual(failed["rows"],first["rows"])
        blocks=campaign()
        empty=fetch_planning("campaign",{},STATIONS,first,reader=lambda *a,**k:([blocks[0][:2],blocks[1][:2]],"Tracker"))
        self.assertEqual(empty["status"],"ok")
        self.assertEqual(empty["rows"],[])

    def test_only_soc_gets_private_payload_and_script_text_is_safe(self):
        payload={"campaign":{"rows":[{"plan":"</script><script>alert(1)</script>"}]}}
        self.assertEqual(embed_planning(PAYLOAD_TAG,payload,"general"),PAYLOAD_TAG)
        self.assertEqual(embed_planning(PAYLOAD_TAG,None,"soc"),PAYLOAD_TAG)
        html=embed_planning(PAYLOAD_TAG,payload,"soc")
        self.assertNotIn("<script>alert",html)
        self.assertEqual(json.loads(html.split('>',1)[1].rsplit('</script>',1)[0]),payload)

if __name__=='__main__':unittest.main()
