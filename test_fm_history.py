import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

from fm_history import (HEADERS, HistoryError, archive_snapshot, connect, coverage, csv_bytes, query, main, publish_database)


def snapshot(events=None, when='2026-12-01T12:00:00Z'):
    if events is None:
        events = [dict(id='flood:one', hazard='flood', name='Banjir', source='Official source',
                       source_url='https://example.com/report', started='2026-11-30T01:00:00Z', status='active')]
    return json.dumps(dict(generated_at=when, events=events)).encode()


def impacts(name='Hub A', event_id='flood:one', issue='Banjir', start='2026-11-30T01:00:00Z', hazard='flood', lat='-6', status='active'):
    f = io.StringIO(); w = csv.writer(f)
    w.writerow(['event_id', 'hazard', 'event_name', 'status', 'event_started', 'station_name', 'latitude', 'longitude', 'impact_model', 'severity_band'])
    w.writerow([event_id, hazard, issue, status, start, name, lat, '106', 'polygon', 'Exposure'])
    return f.getvalue().encode()


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.temp.name)/'history.sqlite3', writable=True)

    def tearDown(self):
        self.conn.close(); self.temp.cleanup()

    def test_durable_log_with_source_url_and_duplicate_snapshot(self):
        self.assertTrue(archive_snapshot(self.conn, snapshot(), impacts(), 'commit:first'))
        self.assertFalse(archive_snapshot(self.conn, snapshot(), impacts(), 'commit:repeat'))
        stats, rows = query(self.conn)
        self.assertEqual((stats['rows'], stats['records'], stats['facilities']), (1, 1, 1))
        data = list(csv.reader(io.StringIO(csv_bytes(rows).decode('utf-8-sig'))))
        self.assertEqual(data[0], HEADERS)
        self.assertEqual(data[1], ['2026-11-30', '', 'Banjir', 'Hub A', 'https://example.com/report'])
        self.assertEqual(rows[0]['first_evidence'], 'commit:first')
        self.assertEqual(coverage(self.conn)['snapshots'], 1)

    def test_missing_or_removed_events_never_get_an_invented_end(self):
        ev = dict(id='flood:one', hazard='flood', name='Banjir', status='active', expires='2026-12-01T13:00:00Z')
        archive_snapshot(self.conn, snapshot([ev]), impacts(start=''))
        archive_snapshot(self.conn, snapshot([], '2026-12-02T00:00:00Z'))
        _, rows = query(self.conn)
        self.assertIsNone(rows[0]['start_date']); self.assertIsNone(rows[0]['end_date'])
        self.assertEqual(rows[0]['facility_last_logged'], '2026-12-01T12:00:00+00:00')

    def test_explicit_end_only_and_different_reported_start_records(self):
        ev = json.loads(snapshot())['events'][0]
        for end in ['2026-11-29', '2027-01-01', 'not a date']:
            ev['ended'] = end
            archive_snapshot(self.conn, snapshot([ev]), impacts())
        self.assertIsNone(query(self.conn)[1][0]['end_date'])
        ev['ended'] = '2026-12-01'
        archive_snapshot(self.conn, snapshot([ev]), impacts())
        self.assertEqual(query(self.conn)[1][0]['end_date'], '2026-12-01')
        ev['started'] = '2026-12-01T00:00:00Z'
        archive_snapshot(self.conn, snapshot([ev]), impacts(start=ev['started']))
        self.assertEqual(query(self.conn)[0]['records'], 2)

    def test_out_of_order_backfill_preserves_latest_metadata_and_evidence(self):
        ev = json.loads(snapshot())['events'][0]
        ev['source'] = 'Latest source'
        archive_snapshot(self.conn, snapshot([ev], '2026-12-03T00:00:00Z'), impacts(), 'new')
        archive_snapshot(self.conn, snapshot(), impacts(), 'old')
        _, rows = query(self.conn)
        self.assertEqual(rows[0]['source'], 'Latest source')
        self.assertEqual(rows[0]['first_evidence'], 'old')
        self.assertEqual(rows[0]['last_evidence'], 'new')
        self.assertEqual(rows[0]['facility_first_logged'], '2026-12-01T12:00:00+00:00')

    def test_changed_issue_titles_preserve_previous_logged_version(self):
        archive_snapshot(self.conn, snapshot(), impacts())
        ev = json.loads(snapshot())['events'][0]
        ev['name'] = 'Banjir updated issue'
        archive_snapshot(self.conn, snapshot([ev], '2026-12-02T00:00:00Z'), impacts(issue=ev['name']))
        stats, rows = query(self.conn)
        self.assertEqual(stats['source_events'], 1)
        self.assertEqual(stats['records'], 2)
        self.assertEqual({r['issue'] for r in rows}, {'Banjir', 'Banjir updated issue'})

    def test_unverified_news_and_warnings_do_not_acquire_csv_facilities(self):
        ev = json.loads(snapshot())['events'][0]
        ev['status'] = 'unverified'
        archive_snapshot(self.conn, snapshot([ev]), impacts())
        self.assertEqual(query(self.conn)[0]['rows'], 0)
        self.assertEqual(query(self.conn, assessment='news_lead', include_unmapped=True)[0]['rows'], 1)
        ev['status'] = 'active'; ev['assessment'] = 'official_warning'
        archive_snapshot(self.conn, snapshot([ev]), impacts())
        self.assertEqual(self.conn.execute('select count(*) from exposures').fetchone()[0], 0)

    def test_csv_event_date_name_hazard_mismatch_is_excluded(self):
        for row in [impacts(event_id='other'), impacts(start='2026-12-01'), impacts(issue='Wrong title'), impacts(hazard='volcano')]:
            archive_snapshot(self.conn, snapshot(), row)
        self.assertEqual(query(self.conn)[0]['rows'], 0)
        self.assertEqual(coverage(self.conn)['rejected_rows'], 4)

    def test_same_facility_name_at_different_coordinates_is_not_merged(self):
        archive_snapshot(self.conn, snapshot(), impacts())
        archive_snapshot(self.conn, snapshot(when='2026-12-02T00:00:00Z'), impacts(lat='-7'))
        self.assertEqual(query(self.conn)[0]['facilities'], 2)

    def test_literal_search_date_filters_unknown_dates_and_query_parameters(self):
        archive_snapshot(self.conn, snapshot(), impacts(name='Hub % A'))
        self.assertEqual(query(self.conn, facility='%')[0]['rows'], 1)
        self.assertEqual(query(self.conn, facility="' OR 1=1 --")[0]['rows'], 0)
        self.assertEqual(query(self.conn, since='2026-12-01')[0]['rows'], 0)
        ev = json.loads(snapshot())['events'][0]; ev['started'] = None
        archive_snapshot(self.conn, snapshot([ev]), impacts(start=''))
        self.assertEqual(query(self.conn, since='2026-12-01')[0]['rows'], 1)
        self.assertEqual(query(self.conn, since='2026-12-01', include_unknown=False)[0]['rows'], 0)

    def test_bad_input_does_not_erase_previous_history(self):
        archive_snapshot(self.conn, snapshot(), impacts())
        for bad in [b'bad', b'[]', b'{}']:
            with self.assertRaises((HistoryError, ValueError)):
                archive_snapshot(self.conn, bad, impacts())
        with self.assertRaises(HistoryError):
            archive_snapshot(self.conn, snapshot(), b'bad,header\n1,2')
        self.assertEqual(query(self.conn)[0]['rows'], 1)
        self.assertEqual(coverage(self.conn)['snapshots'], 1)

    def test_formula_safe_csv_and_commit_time_fallback(self):
        archive_snapshot(self.conn, snapshot(when=None), impacts(name='=HYPERLINK("evil")'), fallback_time='2026-12-02T00:00:00Z')
        _, rows = query(self.conn)
        data = list(csv.reader(io.StringIO(csv_bytes(rows).decode('utf-8-sig'))))
        self.assertTrue(data[1][3].startswith("'="))
        audit = list(csv.reader(io.StringIO(csv_bytes(rows, detailed=True).decode('utf-8-sig'))))
        self.assertEqual(audit[1][audit[0].index('latitude')], '-6.0')
        self.assertIn('Git commit time', self.conn.execute('select time_basis from snapshots').fetchone()[0])
        self.assertEqual(len(data[0]), 5)

    def test_compressed_database_roundtrip_append_and_failed_refresh_are_atomic(self):
        archive_snapshot(self.conn, snapshot(), impacts())
        folder = Path(self.temp.name)
        target = folder/'published.sqlite3.gz'
        publish_database(folder/'history.sqlite3', target)
        with connect(target) as loaded:
            self.assertEqual(query(loaded)[0]['rows'], 1)
            with self.assertRaises(Exception):
                loaded.execute('delete from events')
        evfile, csvfile = folder/'events.json', folder/'impact.csv'
        evfile.write_bytes(snapshot()); csvfile.write_bytes(impacts())
        args = ['--db', str(target), '--events', str(evfile), '--impacts', str(csvfile)]
        raw = target.read_bytes()
        main(args)
        self.assertEqual(raw, target.read_bytes())
        evfile.write_bytes(snapshot(when='2026-12-02T00:00:00Z'))
        main(args)
        with connect(target) as loaded:
            self.assertEqual(coverage(loaded)['snapshots'], 2)
        raw = target.read_bytes(); evfile.write_bytes(b'broken')
        with self.assertRaises(ValueError):
            main(args)
        self.assertEqual(raw, target.read_bytes())


if __name__ == '__main__':
    unittest.main()
