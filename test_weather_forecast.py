import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from weather_forecast import (ForecastError, ForecastStore, PAYLOAD_TAG, TTL, distance,
                              embed_forecasts, forecast_due, parse_forecast, request_codes)

NOW=datetime(2026,12,2,12,tzinfo=timezone.utc)
CODE="31.71.03.1001"


def payload(code=CODE):
    location={"adm4":code,"lat":-6.16,"lon":106.84,"desa":"Example","kecamatan":"District",
              "kotkab":"City","provinsi":"Province","timezone":"Asia/Jakarta"}
    period={"utc_datetime":"2026-12-03 12:00:00","analysis_date":"2026-12-02T00:00:00",
            "weather_desc":"Hujan Sedang","t":0,"hu":85,"ws":5,"tp":123}
    return {"lokasi":location,"data":[{"lokasi":location,"cuaca":[[period]]}]}


class Clock:
    def __init__(self):self.value=0
    def __call__(self):return self.value
    def sleep(self,seconds):self.value+=seconds


class ForecastTests(unittest.TestCase):
    def test_exact_location_times_and_zeros(self):
        raw=payload();raw["data"][0]["cuaca"][0].append({**raw["data"][0]["cuaca"][0][0],"utc_datetime":"2026-12-01 12:00:00"})
        parsed=parse_forecast(raw,CODE,now=NOW)
        self.assertEqual(len(parsed["periods"]),1)
        self.assertEqual(parsed["periods"][0]["temperature_c"],0)
        self.assertEqual(parsed["periods"][0]["valid_at"],"2026-12-03T12:00:00+00:00")
        self.assertNotIn("tp",parsed["periods"][0],"undocumented accumulation is not presented as rain amount")
        self.assertEqual(parsed["issued_at"],"2026-12-02T00:00:00+00:00")

    def test_layout_mismatch_future_issue_and_conflicting_times(self):
        for change in (lambda p:p["lokasi"].update(adm4="00.00.00.0000"),
                       lambda p:p["lokasi"].update(timezone="UTC"),
                       lambda p:p["data"][0].update(cuaca=None),
                       lambda p:p["data"][0]["cuaca"][0][0].update(analysis_date="2026-12-04T00:00:00")):
            raw=copy.deepcopy(payload());change(raw)
            with self.assertRaises(ForecastError):parse_forecast(raw,CODE,now=NOW)
        raw=payload();raw["data"][0]["cuaca"][0].append({**raw["data"][0]["cuaca"][0][0],"t":33})
        with self.assertRaisesRegex(ForecastError,"conflicting"):parse_forecast(raw,CODE,now=NOW)

    def test_facility_lookup_and_area_selection_are_bounded(self):
        rows=[[f"31.71.{y:02}.{x:04}",-7+y/10,106+x/10,"Village","District","City","Province"] for y in range(1,10) for x in range(1,10)]
        stations=[["Facility",-6.5,106.5,2]]
        event={"type":"forecast_facility","station_index":0,"nonce":"good_nonce"}
        codes,selection=request_codes(event,stations,rows)
        self.assertEqual(codes,["31.71.05.0005"]);self.assertEqual(selection["lookup_distance_km"],0)
        for wrong in (True,-1,999):
            with self.assertRaises(ForecastError):request_codes({**event,"station_index":wrong},stations,rows)
        with self.assertRaises(ForecastError):request_codes(event,[["Far",-1,120,0]],rows)
        codes,_=request_codes({"type":"forecast_area","bounds":[-7,106,-6,107],"nonce":"good_nonce"},stations,rows)
        self.assertLessEqual(len(codes),12);self.assertEqual(len(codes),len(set(codes)))
        for box in ([-12,90,7,145],[-7,106,-7,107],[-7,106,-6,120],[0,0,1,1]):
            with self.assertRaises(ForecastError):request_codes({"type":"forecast_area","bounds":box,"nonce":"good_nonce"},stations,rows)

    def test_cache_retry_and_rate_allowance(self):
        codes=[f"31.71.01.{n:04}" for n in range(1001,1014)];calls=[];clock=Clock()
        def reader(code):calls.append(code);return payload(code)
        store=ForecastStore(reader,clock,clock.sleep)
        with patch("weather_forecast.catalog",return_value=([],dict.fromkeys(codes))):
            first=store.get_many(codes[:12],now=NOW);self.assertEqual(len(calls),12)
            store.get_many(codes[:12],now=NOW+timedelta(hours=1));self.assertEqual(len(calls),12)
            busy=store.get_many(codes[12:],now=NOW);self.assertEqual(len(calls),12);self.assertEqual(busy[0]["status"],"error")
            self.assertIn("allowance",busy[0]["message"])
            clock.value+=61
            store.get_many(codes[12:],now=NOW);self.assertEqual(len(calls),13)
            store.reader=lambda _:(_ for _ in ()).throw(ForecastError("Offline"))
            stale=store.get_many(codes[:1],now=NOW+timedelta(seconds=TTL+1))[0]
            self.assertEqual(stale["status"],"cached");self.assertEqual(stale["fetched_at"],first[0]["fetched_at"])
            self.assertEqual(stale["periods"],first[0]["periods"])
            self.assertFalse(forecast_due({"rows":[stale]},now=NOW+timedelta(seconds=TTL+60)))
            self.assertTrue(forecast_due({"rows":[stale]},now=NOW+timedelta(seconds=TTL+301)))

    def test_general_only_safe_embedding(self):
        data={"rows":[{"village":"</script><script>alert(1)</script>"}]}
        self.assertEqual(embed_forecasts(PAYLOAD_TAG,data,"soc"),PAYLOAD_TAG)
        result=embed_forecasts(PAYLOAD_TAG,data,"general")
        self.assertNotIn("<script>alert",result);self.assertIn("\\u003c",result)
        self.assertAlmostEqual(distance([-6,106],[-6,106]),0)


if __name__=="__main__":unittest.main()
