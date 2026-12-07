import copy
from datetime import datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import generate_rainfall as gen
from rainfall14 import COUNT, GRID, RainfallError, TAG, embed_rainfall, latest_cycle, payload, validate, windows

NOW = datetime(2026, 12, 7, 8, tzinfo=timezone.utc)
RUN = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)


def fixture(run=RUN):
    steps = windows(run, NOW)
    return {"schema": 1, "grid": dict(GRID), "model": "ECMWF IFS control", "units": "mm/24h",
            "issued_at": run.isoformat(), "generated_at": NOW.isoformat(),
            "periods": [{"start": (run+timedelta(hours=a)).isoformat(),
                         "end": (run+timedelta(hours=b)).isoformat(), "mm": [0.0]*COUNT}
                        for a, b in zip(steps, steps[1:])]}


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


class RainfallTests(unittest.TestCase):
    def test_long_range_cycles_and_full_daily_windows(self):
        self.assertEqual(latest_cycle(NOW), RUN)
        self.assertEqual(latest_cycle(NOW.replace(hour=9)), NOW.replace(hour=0))
        self.assertEqual(windows(RUN, NOW), list(range(12, 349, 24)))
        self.assertEqual(windows(NOW.replace(hour=0), NOW), list(range(0, 337, 24)))
        with self.assertRaises(RainfallError):
            windows(RUN-timedelta(days=2), NOW)

    def test_accumulations_converted_to_mm_without_inventing_missing_rain(self):
        self.assertEqual(gen.daily_values([.001, 0, .01], [.006, 0, .00995], .0001), [5.0, 0.0, 0.0])
        self.assertEqual(gen.daily_values([float('nan')], [.005], 0), [None])
        with self.assertRaises(RainfallError):
            gen.daily_values([.01], [.005], .0001)
        with self.assertRaises(RainfallError):
            gen.daily_values([0, 1], [0], 0)

    def test_grid_longitude_origin_is_rotated_correctly(self):
        self.assertEqual(gen.grid_columns(0)[0], 376)
        self.assertEqual(gen.grid_columns(180)[0], 1096)
        for origin in (0, 180, 359.75):
            columns = gen.grid_columns(origin)
            self.assertEqual(len(columns), GRID['cols'])
            self.assertAlmostEqual((origin+columns[-1]*.25)%360, 141.5)

    def test_index_selects_only_the_expected_run_precipitation_field(self):
        row = {"param": "tp", "levtype": "sfc", "type": "fc", "stream": "oper",
               "date": "20261206", "time": "1200", "step": "348", "_offset": 123, "_length": 400}
        raw = json.dumps(row).encode()
        self.assertEqual(gen.index_field(raw, RUN, 348), (123, 400))
        for changed in ({"date": "20261205"}, {"step": "240"}, {"param": "2t"}, {"_length": -1}):
            with self.assertRaises(RainfallError):
                gen.index_field(json.dumps({**row, **changed}).encode(), RUN, 348)
        with self.assertRaises(RainfallError):
            gen.index_field(raw+b'\n'+raw, RUN, 348)

    def test_build_probes_final_lead_and_does_not_mix_or_shorten_runs(self):
        calls = []
        def read(run, step):
            calls.append(step)
            return [step/1000]*COUNT, 0, {"step_hours": step}
        data = gen.build(RUN, NOW, read)
        self.assertEqual(calls[0], 348)
        self.assertEqual(len(data['periods']), 14)
        self.assertTrue(all(p['mm'][0] == 24 for p in data['periods']))
        with self.assertRaises(RuntimeError):
            gen.build(RUN, NOW, lambda *args: (_ for _ in ()).throw(RuntimeError('no final lead')))

    def test_bad_units_grid_times_and_values_are_rejected(self):
        data = fixture()
        self.assertIs(validate(data, NOW), data)
        mutations = [lambda d:d.update(units='m'), lambda d:d.update(grid={**GRID,'west':0}),
                     lambda d:d['periods'].pop(), lambda d:d['periods'][0].update(end=d['periods'][0]['start']),
                     lambda d:d['periods'][0]['mm'].pop(), lambda d:d['periods'][0]['mm'].__setitem__(0,True),
                     lambda d:d['periods'][0]['mm'].__setitem__(0,-1), lambda d:d['periods'][0]['mm'].__setitem__(0,float('nan')),
                     lambda d:d['periods'].__setitem__(0,'broken'), lambda d:d.update(issued_at='2027-01-01T00:00:00+00:00')]
        for mutation in mutations:
            broken = copy.deepcopy(data);mutation(broken)
            with self.assertRaises(RainfallError):
                validate(broken, NOW)

    def test_general_only_embedding_and_cached_status_keep_original_issue_time(self):
        data = fixture()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'rainfall_14d.json.gz').write_bytes(gzip.compress(json.dumps(data).encode()))
            (folder/'rainfall_status.json').write_text(json.dumps({'state':'failed','checked_at':NOW.isoformat()}))
            result = payload('general', folder, NOW)
            self.assertEqual(result['status'], 'cached')
            self.assertEqual(result['issued_at'], RUN.isoformat())
            self.assertEqual(result['available_periods'], 14)
            self.assertIsNone(payload('soc', folder, NOW))
            self.assertEqual(embed_rainfall(TAG, 'soc', folder, NOW), TAG)
            # SOC builds retain a null payload; no grid values are embedded.
            rendered = embed_rainfall(TAG, 'general', folder, NOW)
            self.assertIn('ECMWF IFS control', rendered)
            self.assertNotIn('NaN', rendered)
            expired = payload('general', folder, NOW+timedelta(days=20))
            self.assertEqual(expired['available_periods'], 0)
            self.assertIn('expired', expired['message'])

    def test_failed_generation_keeps_complete_previous_bytes(self):
        old = fixture(RUN-timedelta(hours=12))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp);path = folder/'rainfall_14d.json.gz'
            raw = gzip.compress(json.dumps(old).encode());path.write_bytes(raw)
            with patch.object(gen, 'datetime', Clock), patch.object(gen, 'build', side_effect=RuntimeError('offline')):
                self.assertEqual(gen.main(['--folder',tmp]), 1)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(json.loads((folder/'rainfall_status.json').read_text())['state'], 'failed')

    def test_current_complete_run_is_not_downloaded_again(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'rainfall_14d.json.gz').write_bytes(gzip.compress(json.dumps(fixture()).encode()))
            with patch.object(gen, 'datetime', Clock), patch.object(gen, 'build') as build:
                self.assertEqual(gen.main(['--folder',tmp]), 0)
                build.assert_not_called()

    def test_forced_refresh_rebuilds_current_run_without_downgrading(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'rainfall_14d.json.gz').write_bytes(gzip.compress(json.dumps(fixture()).encode()))
            with patch.object(gen, 'datetime', Clock), patch.object(gen, 'build', return_value=fixture()) as build:
                self.assertEqual(gen.main(['--folder',tmp,'--force']), 0)
                build.assert_called_once_with(RUN, NOW)
            with patch.object(gen, 'datetime', Clock), patch.object(gen, 'build', side_effect=RuntimeError('offline')) as build:
                self.assertEqual(gen.main(['--folder',tmp,'--force']), 1)
                build.assert_called_once_with(RUN, NOW)


if __name__ == '__main__':
    unittest.main()
