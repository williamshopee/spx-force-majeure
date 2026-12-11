"""Durable, source-backed FM history. No end date is inferred from feed removal."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timezone
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3
import tempfile
from urllib.parse import urlsplit

DB_NAME = 'fm_history.sqlite3.gz'
HEADERS = ['start date', 'end date', 'force majeure issue', 'facility affected', 'news/source url']
ASSESSMENTS = {'mapped_event', 'news_lead', 'official_warning'}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS snapshots (
 id TEXT PRIMARY KEY, observed_at TEXT NOT NULL, time_basis TEXT NOT NULL,
 origin TEXT NOT NULL, event_count INTEGER NOT NULL, facility_rows INTEGER NOT NULL,
 rejected_rows INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events (
 record_id TEXT PRIMARY KEY, event_id TEXT NOT NULL, hazard TEXT NOT NULL,
 issue TEXT NOT NULL, assessment TEXT NOT NULL, start_date TEXT, end_date TEXT,
 first_logged TEXT NOT NULL, last_logged TEXT NOT NULL, source TEXT NOT NULL,
 source_url TEXT NOT NULL, first_snapshot TEXT NOT NULL, last_snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exposures (
 record_id TEXT NOT NULL REFERENCES events(record_id), facility_key TEXT NOT NULL,
 facility_name TEXT NOT NULL, latitude REAL, longitude REAL,
 first_logged TEXT NOT NULL, last_logged TEXT NOT NULL,
 impact_model TEXT NOT NULL, severity_band TEXT NOT NULL,
 first_snapshot TEXT NOT NULL, last_snapshot TEXT NOT NULL,
 PRIMARY KEY(record_id, facility_key));
CREATE INDEX IF NOT EXISTS history_hazard ON events(hazard, assessment, start_date);
CREATE INDEX IF NOT EXISTS history_facility ON exposures(facility_name);
PRAGMA user_version=1;
'''


class HistoryError(ValueError):
    pass


def text(value, limit=1000):
    return str(value or '').strip()[:limit]


def stamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return dt.replace(tzinfo=dt.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat(timespec='seconds')
    except (ValueError, TypeError):
        return None


def reported_date(value):
    """Preserve the source's calendar date; missing dates stay missing."""
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except (ValueError, TypeError):
        return None


def safe_url(value):
    value = text(value, 2000)
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme in ('http', 'https') and parsed.netloc else ''
    except ValueError:
        return ''


def connect(path, writable=False):
    path = Path(path)
    if writable:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=30)
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version not in (0, 1):
            conn.close()
            raise HistoryError('Unsupported history database version.')
        if version == 0:
            conn.executescript(SCHEMA)
        conn.execute('PRAGMA foreign_keys=ON')
    elif path.suffix == '.gz':
        with gzip.open(path, 'rb') as file:
            raw = file.read(256_000_001)
        if len(raw) > 256_000_000:
            raise HistoryError('The history archive exceeds the supported size.')
        conn = sqlite3.connect(':memory:')
        conn.deserialize(raw)
        conn.execute('PRAGMA query_only=ON')
        if conn.execute('PRAGMA user_version').fetchone()[0] != 1:
            conn.close()
            raise HistoryError('Unsupported history database version.')
    else:
        conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
        if conn.execute('PRAGMA user_version').fetchone()[0] != 1:
            conn.close()
            raise HistoryError('Unsupported history database version.')
    conn.row_factory = sqlite3.Row
    return conn


def event_record(ev, observed):
    eid, name = text(ev.get('id'), 300), text(ev.get('name'))
    if not eid or not name:
        return None
    assessment = ('official_warning' if ev.get('assessment') == 'official_warning'
                  else 'news_lead' if ev.get('status') == 'unverified' else 'mapped_event')
    start = reported_date(ev.get('started'))
    # Keep earlier dates and issue/alert titles rather than rewriting past exposure.
    key = hashlib.sha256(json.dumps([eid, start, assessment, name], ensure_ascii=False).encode()).hexdigest()
    end = reported_date(ev.get('ended'))
    if end and ((start and end < start) or end > observed[:10]):
        end = None
    return dict(record_id=key, event_id=eid, hazard=text(ev.get('hazard') or 'other', 50),
                issue=name, assessment=assessment, start_date=start, end_date=end,
                source=text(ev.get('source'), 200), source_url=safe_url(ev.get('source_url')))


def coordinate(value, limit):
    try:
        result = float(value)
        return result if math.isfinite(result) and abs(result) <= limit else None
    except (ValueError, TypeError):
        return None


def archive_snapshot(conn, events_raw, impacts_raw=b'', origin='', fallback_time=None):
    """One transaction per snapshot. Import actual stored CSV rows, never remap history."""
    payload = json.loads(events_raw.decode('utf-8-sig'))
    if not isinstance(payload, dict) or not isinstance(payload.get('events'), list):
        raise HistoryError('The source is not an events snapshot.')
    observed = stamp(payload.get('generated_at'))
    basis = 'snapshot generated_at'
    if not observed:
        observed, basis = stamp(fallback_time), 'Git commit time; snapshot time unavailable'
    if not observed:
        raise HistoryError('A recorded snapshot or commit time is required.')
    sid = hashlib.sha256(events_raw + b'\0' + impacts_raw).hexdigest()
    if conn.execute('SELECT 1 FROM snapshots WHERE id=?', (sid,)).fetchone():
        return False
    records = {}
    for ev in payload['events']:
        if isinstance(ev, dict):
            row = event_record(ev, observed)
            if row:
                records[row['event_id']] = (row, ev)
    imported, rejected = [], 0
    if impacts_raw:
        reader = csv.DictReader(io.StringIO(impacts_raw.decode('utf-8-sig')))
        if not {'event_id', 'station_name', 'hazard', 'event_name'}.issubset(reader.fieldnames or []):
            raise HistoryError('The historical impact CSV has an unsupported header.')
        for impact in reader:
            pair = records.get(impact.get('event_id'))
            name = text(impact.get('station_name'), 300)
            if (not pair or not name or pair[0]['assessment'] != 'mapped_event'
                    or impact.get('status') == 'unverified'
                    or impact.get('hazard') != pair[0]['hazard']
                    or impact.get('event_name') != pair[0]['issue']
                    or reported_date(impact.get('event_started')) != pair[0]['start_date']):
                rejected += 1
                continue
            lat = coordinate(impact.get('latitude'), 90)
            lon = coordinate(impact.get('longitude'), 180)
            fkey = hashlib.sha256(json.dumps([name, lat, lon], ensure_ascii=False).encode()).hexdigest()
            imported.append((pair[0]['record_id'], fkey, name, lat, lon, observed, observed,
                             text(impact.get('impact_model'), 100), text(impact.get('severity_band'), 300), sid, sid))
    with conn:
        conn.execute('INSERT INTO snapshots VALUES (?,?,?,?,?,?,?)',
                     (sid, observed, basis, text(origin, 2000), len(records), len(imported), rejected))
        for row, _ in records.values():
            conn.execute('''INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
             ON CONFLICT(record_id) DO UPDATE SET
              first_logged=min(first_logged,excluded.first_logged),
              first_snapshot=CASE WHEN excluded.first_logged<first_logged THEN excluded.first_snapshot ELSE first_snapshot END,
              issue=CASE WHEN excluded.last_logged>=last_logged THEN excluded.issue ELSE issue END,
              source=CASE WHEN excluded.last_logged>=last_logged THEN excluded.source ELSE source END,
              source_url=CASE WHEN excluded.last_logged>=last_logged THEN excluded.source_url ELSE source_url END,
              end_date=CASE WHEN excluded.last_logged>=last_logged THEN coalesce(excluded.end_date,end_date) ELSE end_date END,
              last_snapshot=CASE WHEN excluded.last_logged>=last_logged THEN excluded.last_snapshot ELSE last_snapshot END,
              last_logged=max(last_logged,excluded.last_logged)''',
             (row['record_id'], row['event_id'], row['hazard'], row['issue'], row['assessment'], row['start_date'],
              row['end_date'], observed, observed, row['source'], row['source_url'], sid, sid))
        conn.executemany('''INSERT INTO exposures VALUES (?,?,?,?,?,?,?,?,?,?,?)
         ON CONFLICT(record_id,facility_key) DO UPDATE SET
          first_snapshot=CASE WHEN excluded.first_logged<first_logged THEN excluded.first_snapshot ELSE first_snapshot END,
          first_logged=min(first_logged,excluded.first_logged),
          impact_model=CASE WHEN excluded.last_logged>=last_logged THEN excluded.impact_model ELSE impact_model END,
          severity_band=CASE WHEN excluded.last_logged>=last_logged THEN excluded.severity_band ELSE severity_band END,
          last_snapshot=CASE WHEN excluded.last_logged>=last_logged THEN excluded.last_snapshot ELSE last_snapshot END,
          last_logged=max(last_logged,excluded.last_logged)''', imported)
    return True


def selection(hazard='flood', assessment='mapped_event', facility='', issue='', since=None, until=None,
              include_unknown=True, include_unmapped=False):
    clauses, params = [], []
    for column, value in [('e.hazard', hazard), ('e.assessment', assessment)]:
        if value and value != 'all':
            clauses.append(column + '=?'); params.append(value)
    for column, value in [('f.facility_name', facility), ('e.issue', issue)]:
        if text(value):
            clauses.append('instr(lower(coalesce(' + column + ",'')),lower(?))>0")
            params.append(text(value))
    for operator, value in [('>=', since), ('<=', until)]:
        if value:
            value = reported_date(value)
            if not value:
                raise HistoryError('Invalid date filter.')
            clauses.append('(e.start_date ' + operator + ' ?' + (' OR e.start_date IS NULL)' if include_unknown else ')'))
            params.append(value)
    if not include_unmapped:
        clauses.append('f.facility_key IS NOT NULL')
    return ' WHERE ' + ' AND '.join(clauses) if clauses else '', params


FROM = ' FROM events e LEFT JOIN exposures f ON f.record_id=e.record_id '
ORDER = " ORDER BY coalesce(e.start_date,substr(e.first_logged,1,10)) DESC,e.event_id,f.facility_name,f.facility_key"


def query(conn, limit=500, **filters):
    where, params = selection(**filters)
    stats = dict(conn.execute('''SELECT count(*) rows,count(DISTINCT e.record_id) records,count(DISTINCT e.event_id) source_events,
                               count(DISTINCT f.facility_key) facilities''' + FROM + where, params).fetchone())
    sql = '''SELECT e.start_date,e.end_date,e.issue,f.facility_name,e.event_id,e.hazard,e.assessment,
      e.source,e.source_url,e.first_logged event_first_logged,e.last_logged event_last_logged,
      f.first_logged facility_first_logged,f.last_logged facility_last_logged,f.latitude,f.longitude,f.impact_model,f.severity_band,
      (SELECT origin FROM snapshots WHERE id=coalesce(f.first_snapshot,e.first_snapshot)) first_evidence,
      (SELECT origin FROM snapshots WHERE id=coalesce(f.last_snapshot,e.last_snapshot)) last_evidence''' + FROM + where + ORDER
    if limit is not None:
        sql += ' LIMIT ?'; params = params + [max(1, min(1000, int(limit)))]
    return stats, [dict(r) for r in conn.execute(sql, params)]


def coverage(conn):
    result = dict(conn.execute('SELECT count(*) snapshots,min(observed_at) earliest,max(observed_at) latest,sum(rejected_rows) rejected_rows FROM snapshots').fetchone())
    result['hazards'] = [r[0] for r in conn.execute('SELECT DISTINCT hazard FROM events ORDER BY hazard')]
    return result


def csv_bytes(rows, detailed=False):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    fields = ['start_date', 'end_date', 'issue', 'facility_name', 'source_url']
    extra = ['event_id', 'hazard', 'assessment', 'source', 'event_first_logged', 'event_last_logged',
             'facility_first_logged', 'facility_last_logged', 'latitude', 'longitude', 'impact_model', 'severity_band', 'first_evidence', 'last_evidence'] if detailed else []
    writer.writerow(HEADERS + extra)
    for row in rows:
        values = []
        for key in fields + extra:
            original = row.get(key)
            value = '' if original is None else str(original)
            if isinstance(original, str) and (value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n'))):
                value = "'" + value
            values.append(value)
        writer.writerow(values)
    return ('\ufeff' + output.getvalue()).encode('utf-8')


def publish_database(database, target):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = gzip.compress(Path(database).read_bytes(), mtime=0)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as file:
        file.write(raw)
        temporary = Path(file.name)
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=Path(__file__).resolve().parent/DB_NAME)
    parser.add_argument('--events', type=Path, default=Path(__file__).resolve().parent/'events.json')
    parser.add_argument('--impacts', type=Path, default=Path(__file__).resolve().parent/'impacted_facilities.csv')
    parser.add_argument('--origin', default='scheduled repository snapshot')
    args = parser.parse_args(argv)
    if args.db.suffix != '.gz':
        parser.error('The published database must use a .gz filename.')
    # Build privately, then replace the published archive only after a full transaction.
    with tempfile.TemporaryDirectory() as folder:
        working = Path(folder)/'history.sqlite3'
        if args.db.exists():
            previous = connect(args.db)
            target = sqlite3.connect(working)
            try:
                previous.backup(target)
            finally:
                previous.close(); target.close()
        conn = connect(working, writable=True)
        try:
            changed = archive_snapshot(conn, args.events.read_bytes(), args.impacts.read_bytes(), args.origin)
            print('History snapshot archived.' if changed else 'History snapshot already archived.')
            print(json.dumps(coverage(conn)))
        finally:
            conn.close()
        if changed or not args.db.exists():
            publish_database(working, args.db)


if __name__ == '__main__':
    main()
