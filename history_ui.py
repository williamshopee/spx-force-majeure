"""On-demand history browser; separate from private planning/tracker data."""
from pathlib import Path
import sqlite3

import streamlit as st

from fm_history import HEADERS, HistoryError, connect, coverage, csv_bytes, query


@st.cache_data(max_entries=4, show_spinner=False)
def load_view(path, revision, filters):
    conn = connect(path)
    try:
        stats, rows = query(conn, **filters)
        _, all_rows = query(conn, limit=None, **filters)
        return coverage(conn), stats, rows, csv_bytes(all_rows), csv_bytes(all_rows, detailed=True)
    finally:
        conn.close()


def render_history(path):
    path = Path(path)
    st.write('Search past events and download their saved facility lists.')
    st.caption('Facilities are recorded map exposure estimates, not confirmed outages. Unknown dates stay blank in CSV.')
    if not path.exists():
        st.info('The permanent history archive has not been published yet.')
        return
    try:
        conn = connect(path)
        try:
            info = coverage(conn)
        finally:
            conn.close()
        labels = {'Flood': 'flood', 'All types': 'all'}
        labels.update({h.replace('_', ' ').title(): h for h in info['hazards'] if h != 'flood'})
        left, right = st.columns(2)
        hazard = labels[left.selectbox('Force majeure type', list(labels), key='history_hazard')]
        evidence_labels = {'Mapped event exposure': 'mapped_event', 'News leads · unverified': 'news_lead',
                           'Official warnings': 'official_warning', 'All records': 'all'}
        assessment = evidence_labels[right.selectbox('Record category', list(evidence_labels), key='history_assessment')]
        left, right = st.columns(2)
        facility = left.text_input('Facility contains', key='history_facility', placeholder='e.g. Pekanbaru')
        issue = right.text_input('Issue contains', key='history_issue', placeholder='Event name')
        with st.expander('Date filters and missing information'):
            left, right = st.columns(2)
            since = left.date_input('Event start from', value=None, key='history_since')
            until = right.date_input('Event start to', value=None, key='history_until')
            unknown = st.checkbox('Include records with an unknown start date', value=True, key='history_unknown')
            unmapped = st.checkbox('Include records without a saved facility list', value=assessment != 'mapped_event', key='history_unmapped_' + assessment)
            st.caption('Dates use the source-reported calendar date. News publication dates are not incident start dates. '
                       'Changing reported start dates or issue titles creates separate logged versions for the same source ID.')
        if since and until and since > until:
            st.warning('Event start from must be on or before Event start to.')
            return
        filters = dict(hazard=hazard, assessment=assessment, facility=facility, issue=issue,
                       since=str(since) if since else None, until=str(until) if until else None,
                       include_unknown=unknown, include_unmapped=unmapped)
        revision = (path.stat().st_mtime_ns, path.stat().st_size, tuple(HEADERS))
        info, stats, rows, simple_csv, audit_csv = load_view(str(path), revision, filters)
        st.markdown(f"**{stats['source_events']:,} source events · {stats['records']:,} logged versions · {stats['facilities']:,} facilities · {stats['rows']:,} rows**")
        st.caption(f"{info['snapshots']:,} saved snapshots · {info['earliest'][:10] if info['earliest'] else '—'} "
                   f"to {info['latest'][:10] if info['latest'] else '—'} · Latest archived: "
                   + (info['latest'][:16].replace('T',' ') + ' UTC' if info['latest'] else 'not recorded'))
        if not rows:
            st.info('No saved records match these filters. This does not establish that no flood or disruption occurred.')
            return
        display = [{'Start date': r['start_date'] or 'Not reported', 'End date': r['end_date'] or 'Not reported',
                    'Force majeure issue': r['issue'], 'Facility affected': r['facility_name'] or 'No saved facility list',
                    'News/source URL': r['source_url'] or None} for r in rows]
        st.dataframe(display, hide_index=True, width='stretch', height=320,
                     column_config={'News/source URL': st.column_config.LinkColumn('News/source URL', display_text='Open report')})
        if stats['rows'] > len(rows):
            st.caption(f"Showing the first {len(rows):,} rows. Use Download history CSV below for all {stats['rows']:,} matching rows.")
        prefix = 'flood' if hazard == 'flood' else 'force-majeure'
        st.download_button('Download history CSV · 5 columns', simple_csv,
                           file_name=f'spx-{prefix}-history.csv', mime='text/csv', key='history_csv')
        with st.expander('Sources and logging evidence'):
            st.caption('This is saved-snapshot coverage, not a complete incident census. App-only refreshes and gaps between repository snapshots cannot be reconstructed. '
                       'Durable history is appended after successful scheduled GitHub refreshes, normally every 30 minutes subject to delays. '
                       'App-only 10-minute refreshes are not durably archived. Open this menu again to load a newer published archive.')
            st.caption('End date stays blank unless an explicit past end date was reported. Feed removal, retention expiry, warning expiry and last logged time are not incident end dates.')
            st.caption('First/last logged only bound saved observations. They do not establish continuous exposure or an incident end. '
                       'Physical-model and airport-catchment exposure can be distinguished in the evidence export. '
                       'News leads and warnings have no facility list in the impact CSV and are kept separate.')
            st.dataframe([{k: r[k] for k in ('event_id', 'source', 'source_url', 'assessment', 'facility_first_logged',
                                            'facility_last_logged', 'impact_model', 'first_evidence', 'last_evidence')}
                          for r in rows[:100]], hide_index=True, width='stretch', height=220)
            st.download_button('Download history with evidence', audit_csv,
                               file_name=f'spx-{prefix}-history-evidence.csv', mime='text/csv', key='history_evidence_csv')
            if info['rejected_rows']:
                st.caption(f"{info['rejected_rows']:,} historical CSV rows failed event/date/category matching and were excluded from facility history.")
    except (HistoryError, sqlite3.Error, OSError) as error:
        st.error('The history archive could not be read. Retry after the repository finishes updating.')

