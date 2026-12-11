# SPX force-majeure watch

## Historical force majeure log

Open **Account → Force majeure history** in either map. Flood is selected by default. The five-column CSV contains `start date`, `end date`, `force majeure issue`, `facility affected`, and `news/source url`, with one row per logged event version and facility. Filter by hazard, record category, facility, issue or source start date. The table shows at most 500 rows; downloads contain the complete filtered result. The URL is the original linked source report, including GDACS reports for recovered mapped floods; it is not a guessed news-article match. The evidence CSV adds source IDs, coordinates, model/band, first/last saved observation and original GitHub evidence. Facilities represent the impact export's modeled exposure, including its separate airport catchment proxy, **not confirmed outages**. News leads and official warnings are archived separately without assigning them facility lists from unrelated impact rows. Rainfall forecasts are not FM incidents and are not archived here.

The initial archive recovers all 240 stored event/impact revisions available on main, covering 8 September–10 December 2026. It contains three source flood IDs with four reported-start-date versions: one source changed its start date from 10 to 9 October. Preserve both versions rather than silently replacing old dates or recomputing historical facility exposure against today's master. The initial flood export has 3,679 version/facility rows and 2,795 coordinate-distinct facilities (3,011 distinct source-event/facility-name pairs across versions). This is saved-snapshot coverage, not a complete census. Past app-only refreshes and gaps between GitHub snapshots cannot be recovered. Facility identities use name and stored coordinates so same-name sites are not silently merged. First/last logged times bound observations; they do not establish continuous exposure.

Start/end dates use only explicit source calendar dates. Missing values stay blank in CSV. Publication/update times, retention expiry, warning expiry and feed disappearance **never become an incident end date**. An explicit `ended` field is accepted only if valid, not before start, and not in the future of the saved snapshot. Current recovered flood records do not provide explicit end dates. Stable source IDs with different reported start dates remain separate logged versions.

`fm_history.py` maintains SQLite tables for snapshots, events and historical facility exposure. The durable artifact is **fm_history.sqlite3.gz**, containing only whitelisted fields from the already-public event JSON and impact CSV, never private tracker/planning/submission data or credentials. The app decompresses it into a read-only in-memory SQLite connection on demand. Each successful scheduled news-refresh job appends its actual event/impact output, atomically publishes the compressed database, then commits it alongside the matching source snapshot. Existing workflow serialization prevents competing generated-data writers. Failed ingestion never archives the previous snapshot as a new observation. Failed archive processing leaves the prior compressed database intact and stops publication. Exact repeated snapshots are idempotent; existing history is never pruned when events leave the active feed. This persistence runs on GitHub Actions, normally every 30 minutes subject to scheduling delays, without Codex or an LLM call. App-only 10-minute refreshes are not durably archived; the menu displays the latest archived timestamp explicitly.

Rebuild from a complete local public Git clone with `python backfill_history.py --repo PATH --db recovered.sqlite3`, then `publish_database` from `fm_history.py` can compress that SQLite database. Increment an existing published archive with `python fm_history.py --origin SOURCE_REFERENCE`. Test with `python -m unittest test_fm_history -v`. The archive supports source-backed reconstruction and future capture; it does not infer incident closure or operational confirmation.

## General map: free 14-day rainfall and BMKG

The **Forecast** tab has a **Forecast source** selector: **14-day rainfall · ECMWF**
and the existing **3-day village weather · BMKG**. Both are General-only.
Facility popups have separate shortcuts. The ECMWF view supports facility search,
a date selector, a daily table, and sampled model points near facilities in the
current map area (at most 350 unique cells). It is separate from confirmed
hazards, SLA/exposure totals, impact CSVs and BMKG warning polygons.

The free [ECMWF open-data subset](https://www.ecmwf.int/en/forecasts/datasets/open-data)
allows commercial use with attribution under CC BY 4.0. The app uses direct
official downloads, no paid weather API, account or key. **ECMWF IFS control**
0.25-degree total precipitation (`tp`, metres) is decoded only in the scheduled
public-data job. Source indexes select one byte range per required cumulative
field, with run/date/lead-time/unit/grid/accumulation validation before publication.
The longitude origin is read from GRIB metadata, not assumed. Rainfall amounts
are differences between consecutive 24-hour accumulations, converted to mm and
rounded to 0.1 mm. Only rounding-scale decreases within the combined GRIB packing
error are clipped to zero. Larger decreases reject the whole snapshot. Missing
data stays missing. Total precipitation includes water-equivalent frozen
precipitation where present; it is not an observation at a building.

Daily windows are **00:00–00:00 UTC**, which is **07:00–07:00 WIB**,
**08:00–08:00 WITA**, or **09:00–09:00 WIT**. Dates name the window start.
The current window can be in progress. The table explicitly marks the longer
lead-time outlook. The dataset contains fourteen complete 24-hour windows from
one run; the browser removes expired windows and shows the remaining count.
Week two is planning guidance, not a precise local rain or flood prediction.
Colors indicate numeric rainfall amounts, not HSE action thresholds.

`.github/workflows/rainfall.yml` checks hourly at minute 35 for a newer complete
00/12 UTC long-range run, with a nine-hour publication allowance. Normally it
downloads twice a day. It publishes `rainfall_14d.json.gz` and `rainfall_status.json`.
No-change checks avoid downloading already-published fields. The job shares the
news workflow's concurrency group, so automated commits do not race. A failed
refresh keeps the prior dataset and original issue time, publishes a failure
status, and fails its workflow visibly. The app labels cached/overdue forecasts
(model age over 30 hours), and never fills expired dates with invented values.
The sixty-second app watcher detects changed snapshots after GitHub/Streamlit
sync. A sleeping app reads the published snapshot when reopened. Data is free;
processing uses the existing GitHub/hosting resources and their quotas.

Only the generator needs `requirements-rainfall.txt` (NumPy and ECMWF ecCodes).
Streamlit reads the small compressed JSON using its standard library. No private
tracker, response or planning data is read by this workflow. Grid cells can
extend over coasts; overlay points are sampled near the existing Indonesian
facility master. The app does not send facility names or coordinates to ECMWF.

Validation: `python -m unittest test_rainfall14 -v`, `node test_news_ui.cjs`,
and a real fourteen-window source decode. Source field URLs and SHA-256 digests
are recorded in the snapshot for reproducibility.

## General map: BMKG rain forecasts

General has a **Forecast** tab and a **BMKG rain forecast near this facility**
button in facility popups. Search a facility or zoom in and **Load this map
area**. This loads at most 12 sampled village centers in the visible area,
with a time selector, rain-category point overlay, and a three-day timeline.
Forecasts are separate from confirmed events, exposure/SLA calculations, and
impact CSVs. They do not establish an operational disruption. The interface
displays weather conditions as reported by BMKG; it does not convert the
undocumented `tp` field into rainfall totals or thresholds.

Source: [BMKG open forecast API](https://data.bmkg.go.id/prakiraan-cuaca/),
three-hourly forecasts, updated twice daily, with visible BMKG attribution.
The General app fetches on demand through its server using a strict ADM4
allowlist. It caches each village for six hours (failed checks retry after
five minutes), retains labeled last-good periods on failures, and removes
expired periods from the point overlay. The process-wide fetch allowance is
12 requests/minute with 1.1-second spacing and a 25-second per-action budget,
leaving headroom for the app's other BMKG requests under the published limit
of 60 requests/minute/IP. No forecast requests run in public GitHub workflows.
An active session rechecks loaded forecasts when due; a restarted server
requires loading the desired area again.

Village lookup is a compact, pinned snapshot of
[rafiyq/wilayah v0.6.2](https://github.com/rafiyq/wilayah), an MIT-licensed
Kemendagri/BIG-derived center lookup. See `FORECAST-LOCATIONS-LICENSE` and the
source/hash metadata in `forecast_locations.json.gz`. The package contains
82,279 usable Indonesia village centers. Invalid/out-of-bounds locations are
excluded. Some upstream centers are district fallbacks; nearest-center
matching does not prove village containment. A facility lookup uses the
nearest center within 25 km and shows its distance. The actual BMKG response
must match the ADM4 code, return valid Indonesia coordinates/time zone, and
remain within 25 km of the selected facility before it is displayed. Changed
or unsupported village codes produce an unavailable state, never guessed
forecasts. Village forecast times use WIB/WITA/WIT; the shared map-time selector
is labeled WIB. General forecast payloads are null in SOC builds.

BNPB news discovery now checks up to 20 relevant recent index links per run
within a 45-second budget, retaining the existing 72-hour window, publication
timestamps, partial-failure labels, source links, and unverified news status.

## Automatic kerusuhan / unrest news

`detik_unrest` discovers public detikcom article links through small search
pages for kerusuhan, kericuhan and the Kendari watch. It reads each article's
headline and original publication metadata, keeps a 72-hour window, and stores
only the title, source link and location-screening evidence, not article copy.
The feed works independently of GDELT. It uses the existing 30-minute GitHub
refresh (which can be delayed) and the active app's shared 10-minute bucket.
Discovery is capped at three queries and 24 article reads in a 35-second budget,
with five-second socket timeouts and one attempt per request.

Open **Updates → Filters & sort → Kerusuhan / unrest**, select a report, then
review its source and estimated locations. Headline-only place matching avoids
article-body background locations; funeral destinations and victims' origin
clauses are excluded. Province-only mentions are context markers with no local
exposure zone. Reports without usable locations remain in the list. This is
publisher-reported, unverified news: no road closure, facility outage, confirmed
impact count or SLA extension is inferred. Overseas/sports sections and standalone
fact-check rumor headlines are excluded. Layout/date failures produce a failed
or degraded feed; outages retain dated reports with cached labels and original
publication times. No API key, paid provider or model call is needed.

## SOC planning workspaces

The **SOC map only** has a Workspace selector for **Operations map**, **Campaign preparation**, and **Long-term capacity planning**. General builds retain a null planning payload. Source values are read after SOC login and embedded in memory; public builds, GitHub workflows and event/state files never receive private planning data. Explicit SOC response submissions store their selected facility's campaign context in the private response workbook and its on-demand CSV.

The existing service account needs **Viewer** access to the Capacity Map Database workbook (`1hydnmo3QtRmVMS4PQ0Ov0OqoEkifdxkY1KWIc9_oWPE`). Its credential stays in the existing private Streamlit Secrets configuration; no new key is required. Sheets permissions apply to the workbook, while app requests are limited to these summary ranges:

- **Campaign preparation:** tab ID `1932833251` (currently Tracker 12.12), `B1:B300` and `U1:AB300`. Campaign name follows the Max Daily Projection header, with the tab title as fallback. Flags use the supplied Simulation Judgment or a positive Max Backlog, and the headline total sums known Max Backlog values among flagged facilities. Missing judgments/counts are disclosed. No daily-projection sum or new capacity simulation is substituted. Tactical Plan text is displayed as reported. **Need input** opens a response form; **View plan** opens the exact AB source cell for an existing source plan. Submissions are collected separately and do not overwrite the planning source or infer readiness.
- **Long-term capacity planning:** tab ID `1108045739`, `A1:M300` and `CM9:EE11`. Individual dates/gaps come directly from First Overcapacity and Gap at First Overcapacity. Dock Ratio uses column D; blanks stay unavailable. Available space uses the source SUM in G9. Nationwide overload/gap is the earliest month campaign-day SUM demand exceeds that total, using the same Apr 2027–Dec 2030 projection block referenced by the inspected source formulas. It is a nationwide net gap at that month, separate from each facility's own first gap. Missing early forecast values prevent a false earliest-date claim. "Safe" means within the supplied source horizon.

Menus include filters, sorting, a ten-row initial table with Show more, map fitting, source links and source timestamps. Clicking a matched SOC opens its details and direct network focus; unmatched locations stay in the table without guessed coordinates. Source duplicates and ambiguous matches are reported. The larger planning sidebar preserves the map and returns to the original four Operations tabs from the selector or an Operations action. Only the workspace choice is remembered in browser session storage; no source values are stored there.

Both readers have independent process-memory snapshots: successful reads last **20 hours**, failed checks retry after **5 minutes** while open, and **Account → Refresh data** forces both checks. A failed menu preserves its own last-good values/timestamp without blocking the other. A server restart clears these private snapshots. Table reads stop with an explicit error if they fill the 300-row safety limit. Workbook tabs resolve by numeric ID so renames are safe. Validation: `python -m unittest test_capacity_planning test_stuck_tracker -v` and `node test_news_ui.cjs`.

## General account: private L&D Stuck tracker

The General account can read a private Google Sheet at runtime using a Google service account with Viewer access. In the selected tab, the summary must have the following seven columns in A:G (the header may follow title rows): `SOC`, `# absolute`, `% of inbound`, `%_stuck_still_alive`, `Stuck Aging < 16 Days`, `Most Last Status`, `% of Last Status`. The app resolves the tab by its configured numeric `gid`, so renaming the tab is safe. It reads only A1:P1000, including the prefiltered SOC table in I:P; it does not request employee-contact column Q or parcel-level tabs.

In General, **Layers → Threshold density** replaces the former all-facility density view. Its membership comes exclusively from the sheet's I–Q threshold table (I:P supplies the needed fields, and Q is omitted). Expected headers are `SOC`, `Stuck Aging < 16 Days`, `Region`, `# absolute`, `%_stuck_still_alive`, `Most Last Status`, `% of Last Status`, `% of inbound`. No threshold is recalculated, and no parcel count is used as a heat weight: each matched SOC contributes one equal-weight point. The layer shows concentration of the listed SOCs. It includes small clickable SOC centers, a visible-source timestamp, unmatched/ambiguous counts, and **Fit threshold SOCs**. Locations restores the full map. A healthy empty table produces an empty density layer; an unavailable table never falls back to all facilities. Table failures retain the previous list with its original timestamp and a cached label independently of A:G. SOC-account facility density and network focus keep their existing behavior. The 20-hour private refresh policy is unchanged; a parser revision forces one initial read of the expanded summary range.

## General facility popups: nearest mapped FM event

General's **Facilities → Top 10 stuck SOCs** ranks the full A:G SOC summary by `# absolute`, descending (name breaks ties). This is separate from membership in the threshold-density list. Nationwide totals, duplicate/ambiguous rows and unavailable counts are excluded; real zeros stay valid. SOCs without matching coordinates remain in the ranking with **No map location**. Mapped rows open their facility popup in Locations mode. The collapsible list shares the private 20-hour snapshot, fetch time and cached-error labels; no extra Sheets call or model call is made for the ranking.

Every General-map facility popup shows the nearest active confirmed event among the loaded events with valid reported coordinates. Distance is geodesic straight-line distance to the reported event location, not to a hazard polygon boundary or a road route. Airport-closure events use their nearest affected airport that has valid map coordinates. Unverified news leads, official weather warnings, stale/inactive events, expired records, and invalid locations are excluded. Proximity does not establish a facility disruption or change exposure/SLA results. The card includes the source, event-snapshot time, overdue warning when applicable, and **Show event on map**. That action selects the latest loaded event by stable ID and restores Locations mode. SOC-account popups are unchanged. Validation includes eligibility, airport closures, date-line distances, invalid/expired data, safe source text/links, and empty datasets in `test_facility_insights.cjs`.

Matching SOC popups show **L&D Stuck** with all six metrics, the app's fetch time in WIB, and an authenticated source link. Matching ignores case and extra whitespace only. Ambiguous/duplicate names are skipped; no fuzzy matching or inferred zeros. Source formula errors and blanks show **Not available**. Name-only rows and Nationwide totals are excluded. LM/FM popups and the SOC account receive no tracker data. Hazard exposure and SLA calculations do not use these metrics.

One-time setup by the app owner:

1. In a Google Cloud project, enable **Google Sheets API**. Create a service account with no project IAM role, then create its JSON key. Use an organization-approved account/project if required.
2. Share only the intended source spreadsheet with that service account's `client_email` as **Viewer**. Keep the spreadsheet private.
3. In **Streamlit Community Cloud → app Settings → Secrets**, append the configuration below, keeping existing password settings. Replace the placeholders. Paste the complete downloaded JSON between the triple single quotes. Do not put it in GitHub, a browser page script, or chat.

```toml
[stuck_tracker]
spreadsheet_id = "YOUR_SPREADSHEET_ID"
worksheet_gid = 123456789
service_account_json = '''
PASTE_COMPLETE_SERVICE_ACCOUNT_JSON_HERE
'''
```

An existing `[gcp_service_account]` TOML table is also supported if `service_account_json` is omitted. The connection requests only `spreadsheets.readonly`. The service account should be shared only into the intended file; Google OAuth scopes cover files rather than individual tabs. The app itself requests only the bounded summary range.

After saving Secrets, sign in as General and open **Layers → L&D Stuck · SOC** to verify the connection and match count. **Account → Refresh data** forces a new check. Successful tracker reads have a shared **20-hour process-memory cache**, independent of the news/weather map's 10-minute bucket. Failed checks retry after **5 minutes** while the app is active; failures do not get cached for 20 hours. The existing 60-second watcher requests a rerun when a check is due, and the locked shared store prevents concurrent sessions from repeating it. Recovery resets the normal 20-hour interval. A partial threshold-table failure also uses the shorter retry delay. Normal map rebuilds reuse the tracker snapshot; parser cache identity uses a content hash so unchanged code timestamps do not reset it. A closed or sleeping app checks on its next visit when due; server restarts, deployments, changed credentials/station data, or manual refresh can cause an earlier read. Failed checks retain the original successful data timestamp. The browser marks a successful snapshot overdue after 21 hours (one hour of grace); a failed check is labeled immediately. Network, authentication and invalid-configuration failures use separate safe messages without raw exceptions, tokens or keys. This refreshes formulas' current displayed values; it cannot guarantee that the tracker owner's upstream daily refresh has completed. Fetch time is not a business-data date. Google Sheets requests run directly in the app without Codex, an LLM call, or model-token usage. Only work requested from Codex itself uses Codex usage.

Tracker values are injected into General's HTML in server memory after login. They are never written to generated HTML on disk, events/state files, CSV exports, or GitHub. Scheduled public GitHub workflows do not fetch this private source. A failed refresh preserves the last good process-memory snapshot, labels it cached, and keeps its original fetch timestamp. After a server restart, unavailable data stays unavailable until a successful connection. Credentials and raw API responses are not logged. The app's existing shared team password remains the access mechanism; this feature does not add individual identity controls.

Validation: `python -m unittest test_stuck_tracker -v` and `node test_news_ui.cjs` cover SOC-only scope, exact/ambiguous names, errors versus zeros, cached failures, range/scope restrictions, and safe embedding/rendering.

## SOC connection focus

In the SOC map, selecting a sorting center with recorded network links shows
only that SOC and its directly connected inbound and outbound facilities.
The node set is deduplicated; second-hop connections are not included. A
floating card identifies the selected SOC and recorded connection counts.
**Fit network** frames its visible facilities, and **Show all facilities**
clears the filter while preserving facility-type selections.

The focus persists when its popup closes or a connected hub is inspected.
Selecting another SOC replaces the focus; a SOC with no recorded links restores
the full map. Searching for an unrelated hub also exits the focus. Point and
density rendering, map hit testing and the in-view counter use the same
visibility filter. The selected SOC remains visible if its type is turned off.
Navigation previews are hidden when SOC focus starts; previewing A/B exits the
SOC focus. This is a visual facility filter and does not recalculate hazard
exposure totals or SLA exports. General Map builds still contain no SOC network
or profile data.

## Facility navigation

Open **Navigate**, search for a start facility (A) and destination (B), and
select exact matches from the suggestions. Duplicate names remain separate
records, with coordinates shown for identification. **Get driving directions**
opens Google Maps with both facility coordinates and driving mode. Google Maps
displays its road route, road distance and travel-time estimate there; these
values are not calculated or copied into this dashboard. No API key is needed
for the [official Maps URL integration](https://developers.google.com/maps/documentation/urls/get-started).

**Preview A and B on the map** adds labeled endpoint markers. The optional
straight-line reference is geographic separation, not road distance or a
driving route. Editing either selected name clears stale markers, distance and
directions until another exact facility is chosen. Swap and clear controls are
included. Facility popups also offer **Directions from here** and **Directions
to here** shortcuts. The same controls work in General and SOC views.

Google directions use stored facility coordinates; check entrances and road
access before dispatch. Hazard overlays do not automatically reroute the trip,
and driving mode does not validate truck restrictions. Displaying road routes
and driving estimates directly inside the dashboard would require a separately
configured routing API; this key-free implementation hands that calculation to
Google Maps instead of inventing an ETA from straight-line distance.

`navigation.js` is embedded by `build_map.py`. `node test_news_ui.cjs` includes
`test_navigation.cjs`, covering coordinate order, URL encoding, duplicate
facility identity, endpoint previews, swap, edited-input invalidation and clear.

## Map workspace

The sidebar has four task sections. **Updates** shows category counts, four
recent updates and a **Show more** button. **Filters & sort** contains hazard
filters and ordering. Select an update to show its area and review controls;
clear the selection to return to the overview. News area controls, evidence
and attribution expand when needed. **Facilities** contains name search,
facility types and island navigation. **Navigate** plans facility-to-facility
directions. **Layers** contains point/density mode,
optional overlays and source freshness. The feed-status link in the header
opens source details directly.

Area overlays start off for a calmer overview; selecting a news item or BMKG
warning shows that item's area automatically. Layers can display all areas
together. The map uses smaller facility dots at regional zooms. Each workspace
panel has one scroll area, with keyboard-accessible tabs and a stacked layout
on small screens. Account, manual refresh, global impact download and sign-out
are in the compact account menu above the map. The previous duplicate
Streamlit event list and filters have been removed. Data refresh, exposure
calculations and General/SOC data separation are unchanged.

## Weather warnings, administrative areas and freshness

The map separates three kinds of updates: confirmed source events with the
existing impact model, unverified news leads, and official BMKG weather
warnings. A warning or a news screening area does not confirm an operational
disruption and never adds an automatic SLA extension or an impacted-CSV row.

- **BMKG weather warnings:** the official [CAP nowcast RSS](https://www.bmkg.go.id/alerts/nowcast/id)
  and its CAP 1.2 detail messages supply blue polygons, issue/effective/expiry
  times, severity and certainty. Only Actual/Public messages are accepted.
  Updates and cancellations supersede referenced identifiers. Expired warnings
  are removed during ingestion and within 30 seconds in an open map. During a
  partial failure, only unexpired, non-superseded cached warnings are retained.
  A malformed polygon makes that detail incomplete; it is not mapped as healthy
  empty coverage. Requests use a 30-second budget, 4 workers and a maximum of
  40 detail links (41 requests including the index), below BMKG's published
  60 requests/minute limit per IP for one ingestion run. Concurrent app sessions
  share the Streamlit ingestion cache. Source: BMKG, visibly attributed.
- **Administrative screening:** news locations match by administrative name
  and center containment, with a labeled unique-name/nearby-center fallback.
  Ambiguous matches are skipped. Matched regency/city (ADM2) and district (ADM3)
  boundaries are embedded only for relevant news locations. The UI defaults to
  these amber areas, with an optional 0–50 km buffer; radius screening remains
  selectable. A missing boundary uses an explicit 10 km fallback radius.
  Province mentions remain markers without local exposure counts. Facility
  screening handles polygon holes and multipolygons and deduplicates overlaps.
  The separate news CSV records the area method and source, without SLA fields.
- **Freshness:** each feed shows its last attempted check and last complete
  successful fetch in WIB, separately from snapshot generation time. Failed
  and partial checks preserve the previous success timestamp. Cached records
  retain their original publication/issue time and are labeled. Older versions
  of the cache without a success ledger show "not recorded" until a full fetch
  succeeds.

Boundary data is a historical administrative reference, not a hazard footprint
or a claim about current legal boundaries: [geoBoundaries gbOpen IDN ADM2](https://www.geoboundaries.org/api/current/gbOpen/IDN/ADM2/)
(2020, 519 areas; BPS/WFP/OCHA) and [gbHumanitarian IDN ADM3](https://www.geoboundaries.org/api/current/gbHumanitarian/IDN/ADM3/)
(2019, 7,069 areas; OCHA ROAP/HDX), CC BY 3.0 IGO. The compressed dataset preserves
provider-simplified Polygon/MultiPolygon geometry and holes, with coordinates
rounded to five decimals. Place centers: GeoNames, CC BY 4.0. TurfJS 7.2.0
(MIT, `TURF-LICENSE`) is vendored from the official npm package and embedded by
`build_map.py` for geodesic buffers without another runtime CDN dependency.

**Production cadence:** `.github/workflows/refresh.yml` runs at minutes 17 and
47 of every hour (24/7), and on relevant source pushes or manual dispatch.
GitHub scheduling can be delayed. An active Streamlit session also fetches on
a shared 10-minute cache bucket; a 60-second fragment checks for a new bucket
or changed snapshot and reruns the app. Standalone HTTP maps poll JSON every
5 minutes. A downloaded HTML snapshot remains frozen. Warning expiry and
freshness age labels update in the browser every 30 seconds.

Queued refresh jobs check out the current `main` branch, including the previous
job's data commit. Rebuild the boundary package with
`python build_admin_boundaries.py --download`; the bundled provider metadata
pins the simplified geometry downloads used to create it.

Validation: `python -m unittest test_news test_news_estimates test_map_upgrades -v`
and `node test_news_ui.cjs` cover parser failures, CAP expiry and supersession,
cached warning recovery, SLA isolation, source timestamps, polygon holes,
multipolygons, buffers, filters and overlapping facility counts.

Pulls active hazard events in Indonesia from official feeds, works out which
SPX facilities each one reaches, and feeds the station map. Two artifacts come
out of every run:

| File | What it is | Who reads it |
|---|---|---|
| `out/events.json` | ~20 KB. Event geometry, severity bands, counts, airport exposure. | The map (polls it every 5 min) |
| `out/impacted_facilities.csv` | One row per affected facility per event, with distance, bearing, severity band and a proposed SLA extension. | You, or whatever job applies the SLA change |

```
feeds ─┐
       ├─▶ normalize ─▶ dedupe ─▶ impact model ─▶ air linehaul ─▶ retention ─┬▶ events.json
overrides.yaml ─┘                      │              │                      └▶ impacted_facilities.csv
                                       │              └── airports.csv + lanes.csv
                                       └── latlong.csv (8,324 facilities)
```

## Quick start

```bash
pip install pyyaml                 # optional but recommended
python ingest.py --dry-run         # fetch, print, write nothing
python ingest.py                   # real run
python build_map.py                # build out/index.html
cd ../out && python -m http.server 8080
```

Open `http://localhost:8080`. Pick an event in the sidebar to see its zone and
the affected facilities. Adjust the radius, filter by station type, export CSV.

Serving it matters — see the next section for why. For a frozen copy you can
email or drop in Slack:

```bash
python build_map.py --embed --out ../out/map.html
```

## How it stays current

For a standalone HTTP deployment, **the data file changes between map builds**.
The live Streamlit app instead rebuilds its embedded map when its snapshot
changes, as described under Production cadence above.

```
cron, every 30 min          static web host              browser tab
  ingest.py ──writes──▶  events.json  ◀──fetch every 5 min──  index.html
                         index.html   ◀──loaded once────────
```

`index.html` is static and dumb. On load it fetches `events.json`, then
re-fetches it every five minutes with `cache: 'no-store'`. Cron rewrites that
JSON in place. Nobody rebuilds the HTML and nobody reloads the tab.

**It must be served over HTTP.** If you double-click the file, the browser
blocks `fetch` on `file://` for security and the page falls back to whatever
was embedded at build time — then it never updates again. Any static host
works; you do not need an app server:

```bash
cd out && python -m http.server 8080      # fine for one person
```

For a team, drop `index.html` + `events.json` on internal nginx, an S3-style
bucket with static hosting, or whatever serves your dashboards. Cron needs to
run somewhere with outbound access to `data.bmkg.go.id` and `www.gdacs.org`,
and write access to wherever `events.json` is served from. Those can be the
same box or not.

`map.html` is the opposite by design: events embedded, opens with a double
click, **frozen at build time**. That is the one to email or paste in Slack.
Rebuild it to refresh. Do not use it as the ops view.

### Knowing when it has stopped

A polling page fails quietly — it keeps showing yesterday's data with a
politely increasing "updated N min ago" that nobody reads. So the page shouts
instead:

| Condition | What you see |
|---|---|
| `events.json` under 45 min old | Normal status line with the age |
| Over 45 min | Amber banner: *Data is N minutes old* |
| Over 3 hours | Red banner, same message |
| A poll returns non-200 | *Last N refreshes failed*, keeps the last good snapshot but stops implying it is current |
| No `events.json` at all | Tells you to run `ingest.py` or serve the folder |
| A feed failed but the run succeeded | Status line notes it, details under *Feeds and attribution* |

The 45-minute threshold flags a delayed 30-minute refresh. `STALE_MIN` and
`DEAD_MIN` are at the top of the
event-loading section in `map_template.html` if you change the cadence.

Two things the page cannot tell you, so put them in your own monitoring: the
cron not running at all on a host nobody is watching, and `ingest.py` exiting 2
because every feed failed. Both show up as a stale banner **only if someone has
the tab open**. Alert on the exit code and on the mtime of `events.json`.

## Scheduling

Earthquakes are the only thing here that needs minutes. Volcano levels and
flood footprints move on the order of hours.

```cron
*/10 * * * *  cd /srv/spx-fm/ingest && /usr/bin/python3 ingest.py >> ../out/ingest.log 2>&1
```

Airflow, if you already have it:

```python
BashOperator(
    task_id="fm_ingest",
    bash_command="cd /srv/spx-fm/ingest && python ingest.py",
    retries=2, retry_delay=timedelta(minutes=3),
)
```

The script is idempotent. `state.json` stores first-seen timestamps, dated news
and unexpired warning caches, and the source freshness ledger. Preserve it
across runs so temporary feed failures do not discard useful recent evidence.

Failure behaviour worth knowing before you wire alerting to this:

- One source failing never fails the run. You get degraded output and a
  `source_health` entry the map displays.
- If **every** source fails, the script exits 2 and does **not** touch
  `events.json`. A stale map beats an empty one during an incident.
- Writes are atomic (`os.replace`), so the map never reads a half-written file.

## Sources

### Indonesia news updates

News can now be shown as **Estimated news areas** in both map views. The
location matcher uses 7,665 Indonesian province, regency/city and district
centers from [GeoNames](https://www.geonames.org/) (CC BY 4.0). It reads BNPB
article-body paragraphs, ignores datelines/captions/related-story links, uses
province/regency context to disambiguate names, and leaves conflicts unresolved.
GDELT leads use their headline only and carry that evidence label.

Amber outlines are **administrative screening areas**, not a physical hazard
forecast. Matched boundaries are the default, with an optional 0–50 km buffer.
Center/radius mode remains available at 1–50 km, default 10 km, and is an
explicit fallback for missing boundaries. Click a news item to focus its
locations, then a place to zoom in and read its evidence.
Province-only mentions get a context marker with no radius or facility count.
The separate estimated-exposure CSV lists nearby facilities and source links,
without SLA extensions. Confirmed impact totals and their CSV remain unchanged.

Rebuild the place dataset with `python build_news_gazetteer.py geonames-ID.zip`
after downloading the [official Indonesia extract](https://download.geonames.org/export/dump/ID.zip).
The GeoNames dataset supplies centers; `admin_boundaries.json.gz` supplies the
separate licensed boundaries. Match confidence is qualitative location
evidence, not a calibrated impact probability.

The `bnpb_news` source reads the official BNPB news index and checks up to eight
recent hazard bulletins per run, including daily situation reports. It uses the
article's visible publication timestamp in WIB, keeps a 72-hour window, and
does not substitute publication time for the incident start time. Unreadable
articles produce a degraded feed status while successful articles remain
available. A missing index layout or complete retrieval failure is a failed feed.

In the map, use **Show → News leads** and **Sort → Latest first**. Each list
item has a source link even when it has no coordinates. **Facility exposure**
restores impact ordering. GDELT timestamps are labelled **Discovered** because
its `seendate` is an indexing time. Place-name screening can estimate areas
from text, but never confirms closure status, operational impact or SLA
extensions. Review the source before creating a confirmed override.

News uses one attempt per request with a five-second socket timeout and a
30-second BNPB fetch budget. GDELT has a 20-second budget and defers remaining
queries when rate limited. `python preview_news.py` creates `latest_news.json`
and `preview_news.html` with BNPB bulletins only; it leaves `events.json` intact.
Recent news is also cached in `state.json`. If a news source fails, reports
within its lookback window remain visible as **cached reports**, with their
original timestamps and a failed-feed warning. Expired and undated reports
are not retained. A healthy empty feed clears the cache for that source.

No new dependency is required. Validate with `python -m unittest test_news -v`
and, when Node is available, `node test_news_ui.cjs`. The existing refresh
workflow and Streamlit map builder use the updated source and template.
The refresh workflow runs every 30 minutes around the clock and also after
source/configuration changes on `main`. GitHub can delay scheduled runs.
It checks the news parser and map controls before refreshing the data. If all
enabled automatic sources fail, ingestion preserves the previous data file.

| Source | Hazards | Status | Notes |
|---|---|---|---|
| **BMKG** open data | earthquake | **Verified live 2026-09-07** | `data.bmkg.go.id/DataMKG/TEWS/{autogempa,gempadirasakan,gempaterkini}.json`. Also gives observed felt-intensity (MMI) per city, which is better than any model. |
| **GDACS** (EC-JRC) | earthquake, flood, cyclone, volcano, wildfire | **Verified live 2026-09-07** | `geteventlist/SEARCH` + `getgeometry`. The geometry endpoint returns real affected-area polygons. |
| **PVMBG / MAGMA** | volcano alert levels | **HTML scrape — will break** | No public JSON API exists. Marked `optional`, so a failure is logged and skipped. |
| **GDELT 2.0** | news leads | **Documented, not verified from here** | Free, no key. Smoke-test before trusting. Everything from it is quarantined (below). |
| X / Twitter | — | **Off by default** | See below. |
| `overrides.yaml` | anything | Manual | Confirmed facts and airport closures. A human beats a guess. |
| **OurAirports** | airport locations | **Public domain** | 69 Indonesian scheduled airports, filtered from `ourairports.com`. CGK cross-checked against Wikipedia. |

Two attribution obligations, both already surfaced in the map's "Feeds and
attribution" panel — keep them there:

- **BMKG requires visible credit** wherever its earthquake data is displayed.
- **GDACS asks to be acknowledged** as the source.

### Why `EVENTS4APP` is not used

GDACS has a convenient `geteventlist/EVENTS4APP` endpoint, but it caps at 100
global events over 4 days. On a normal day, green-level wildfires in Africa and
Australia fill most of it and Indonesian events fall off the end. `SEARCH` with
`country=IDN` and a date window is the correct call.

Note that GDACS tags an event with Indonesia if Indonesia is an *affected*
country, so a centroid can land outside the archipelago. Those are kept and
flagged rather than dropped, because a cyclone centred in the Arafura Sea can
still hit Merauke.

### Why news is quarantined

Official feeds publish a hazard with coordinates and a severity. News publishes
a sentence. You cannot geocode "banjir di Bekasi" to a polygon without guessing,
and a guess here means extending SLA on the wrong region — or worse, failing to
extend it on the right one and having the numbers look fine.

So every news item lands as `status: "unverified"`, with no coordinates and no
impact zone. The map lists it, greys it out, and refuses to count it. It is a
tip-off that something is happening, and a prompt for someone to look.

To promote one, add a real event to a local overrides file with coordinates and
a hazard type, and it flows through the same impact model as everything else.
That deliberate manual step is the feature.

News is still worth having: strikes, demos blocking a toll road, port
congestion and bridge collapses are genuine force-majeure causes that BMKG and
GDACS will never publish.

### On scraping X

You asked about X specifically, so, plainly:

- Scraping x.com breaks their terms of service, and the unofficial endpoints
  rotate often enough that a scraper is a permanent maintenance job.
- The paid API v2 works. Basic tier is around USD 200/month for
  recent-search volume that would cover a few accounts.
- The accounts actually worth reading — `@infoBMKG`, `@id_magma`,
  `@BNPB_Indonesia` — post the same facts that arrive through the official
  feeds above, usually at the same time or later, because the feed is what the
  tweet is generated from.

The config has an `x_twitter` block, disabled, with the account list, so if you
get a key it is a small addition. I would not spend the budget until the free
sources are exhausted.

## Impact models

Two models, and the difference matters when you defend a number.

**polygon** — the hazard footprint is known, from GDACS `getgeometry`. Facility
in or out is a fact. Severity within the footprint still tracks distance from
the source, so bands still apply; anything past the last band is clamped into
it rather than dropped, since the polygon already said it is affected.

**radial** — distance bands from the centre, optionally limited to bearing
corridors. An approximation. Used when no footprint is published.

Corridors exist because wind-driven hazards are not circular. Ash and smoke go
where the wind goes, and a ring overstates one side while understating the
other. Set them per event in `config.yaml` or via an override.

### Earthquake radii are rules of thumb, not physics

`config.yaml` maps magnitude to three radii. These are **not** derived from a
ground-motion model, and the file says so. Writing an attenuation relation
with invented coefficients would give you false precision on the exact number
you would put in front of a regional manager.

Two things make up for it:

1. **BMKG's observed felt-intensity beats the model.** Where BMKG publishes a
   `Dirasakan` string, it is parsed into place-and-MMI pairs and attached to the
   event. The map shows it and says outright that observed readings beat the
   bands. Use it.
2. **The radii are yours to tune.** Recalibrate `magnitude_radius_km` against
   your own incident history — you have the L&D and SLA-breach data to do it
   properly, which is a better calibration set than any published IPE.

Deep quakes get a `deep_radius_multiplier`: they are felt over a wider area but
far less hard at any given point, so a raw magnitude-radius table overstates
them badly. Default cutoff 300 km, multiplier 0.55.

### SLA days are placeholders

`sla_days` in the config and the `+ Days` column in the map default to 3/2/1.
That is a shape, not a recommendation. Set your own policy; the map's numbers
are editable before export and flow into the CSV.

## Air linehaul

The impact a distance model cannot see. When an event shuts an airport, every
facility that flies through it is exposed, however far away.

An event reaches an airport two ways:

- **Declared** — an `airport_closure` event in `overrides.yaml` names IATA
  codes. Use this when the Ministry of Transport announces closures.
- **Inferred** — an airport falls inside an event's own impact zone. Detected
  automatically, no manual step. On the test fixtures the M5.6 near Garut
  swallows BDO at 17 km, KJT at 77, HLP at 117 and CGK at 146.

Facilities are then split two ways:

| | Meaning |
|---|---|
| **Gateway airport closed** | The facility's own nearest airport is shut. |
| **Routes via a closed hub** | Its gateway is open, but the hub it feeds into is shut. |

### The proxy, stated plainly

Gateway = nearest scheduled airport. Via-hub = nearest hub-tier airport to that
gateway. **This is a proxy, and it is the most load-bearing assumption in the
whole pipeline.** Real air freight does not always route through the nearest
airport.

Supply `lanes.csv` and it overrides the proxy entirely:

```csv
station_name,gateway_iata,hub_iata
Rajabasa 2 Hub,TKG,CGK
Makassar 3 Hub,UPG,UPG
```

You do not need a complete file — anything present overrides, anything absent
falls back to nearest-airport. **This is the single highest-value file you can
add here.** Everything else in this pipeline is public data; only you have this.

`gateway_max_km` (default 400) treats a facility further than that from any
airport as road-fed. All 8,324 currently fall inside 400 km of an airport, so
the setting does nothing today — it matters if the network extends into the
interior.

### Air counts are never summed into the severity bands

Ashfall at a hub 40 km away and SLA risk at a facility 1,500 km away that
routes through it are different problems. Adding them produces a number nobody
can defend, so the map reports them as separate rows and the CSV tags them
`Air linehaul (gateway: ...)` or `(via hub: ...)`.

A facility already inside the physical zone is **not** also counted as an air
case — it is that event's problem already, and double-counting would corrupt
any pivot on the CSV. Watch what this does when you drag the radius: on the
Garut quake, going from 170 km to 50 km drops in-zone from 2,116 to 273 while
gateway-only exposure rises from 102 to 1,823. Total exposure barely moves,
because tightening a radius does not close fewer airports. That behaviour is
the point of the whole section.

## Manual overrides

`overrides.yaml` is where confirmed facts go. Two jobs: promote a news lead
once a human has found coordinates, and record what no feed publishes —
airport closures, road cuts, strikes, port backlogs.

Overrides are loaded last so a confirmed manual event survives dedupe against
the automated guess it replaces. Entries expire on their own via `until`, and
an expired entry is logged and skipped rather than silently kept. Templates for
each hazard type are in the file, commented out.

## Tuning

Everything lives in `config.yaml`. The changes you are most likely to make:

- `min_magnitude` — 4.5 is chatty. Raise it if the list is noisy.
- `retention_hours` — how long an event stays visible per hazard type.
- `drop_events_with_zero_facilities` — on by default. An M5 in the Banda Sea
  400 km from anything is not an ops event.
- `impact_models.*.bands` — the radii and labels that drive everything.
- `magnitude_radius_km` — see above.
- `air_linehaul.gateway_max_km` and `air_linehaul.sla_days`.
- `airports.csv` `tier` column — which airports count as hubs for routing. It
  is currently OurAirports' `large_airport` flag, which is a proxy for cargo
  importance. If SPX treats a different set as air hubs, edit the column; the
  model reads it and does not infer it.

`volcanoes.csv` maps PVMBG volcano names to coordinates, because MAGMA
publishes neither. It covers roughly 30 of Indonesia's 127 active volcanoes —
the ones usually above Level II. Any name the pipeline cannot resolve is logged
as `volcano not in gazetteer`; add it when you see it, and verify coordinates
against the Smithsonian Global Volcanism Program first.

## Campaign response form (SOC only)

`Need input` opens a native Streamlit form for office email, tactical plan, and an
optional target date. Campaign/facility/judgment/backlog/source timestamp are
resolved from the server's selected campaign snapshot. The response is appended
to a separate private response workbook, using the existing service-account
credential. Only this response workbook needs Editor permission; planning and
tracker workbooks keep Viewer permission. No key or response is committed or
written to local CSV storage.

The destination is configured in `planning_responses.py` (`BOOK`, `GID`, and
`HEADERS`). Keep the header row intact. Writes use Sheets `RAW` input and a
submission UUID. Retrying an uncertain save checks the durable UUID first. The
form keeps its values on validation/network errors and shows success only after
Google confirms the write or the same UUID is found. This is a shared SOC login;
email is supplied by the user, not independently verified.
Scheduled map checks pause while the form is open. Opening/submitting the form
reuses the last news-ingestion report instead of blocking on an unrelated news
fetch; normal checks resume after the form closes.

Use **Account → Prepare responses CSV → Download responses CSV** for a fresh
export. It reads the response workbook on demand, neutralizes formula-like text
for spreadsheet programs, and retains multiline/comma-containing plans. Export
reads are paged and capped at 100,000 sheet rows; use Sheets directly above that
limit. `Take action` is an enabled placeholder button with no handler or link.
See the [Streamlit component documentation](https://docs.streamlit.io/develop/concepts/custom-components/components-v1/intro)
and [Sheets append API](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/append).

## Testing without network

```bash
python ingest.py --save-fixtures fixtures      # once, with network
python ingest.py --fixtures fixtures           # offline, repeatable
```

The bundled `fixtures/` has the real BMKG payload from 2026-09-07 plus GDACS
events covering every code path: polygon and radial, a deep quake, a
centroid-outside-Indonesia cyclone, a missing geometry response, and
duplicate news headlines.

## Known limitations

**Airport closures still need a human.** Nothing publishes Indonesian airport
closures as a feed. NOTAMs exist but are not freely queryable, and the ash
advisories from VAAC Darwin tell you where the ash is, not which runway is
shut. So `airport_closure` events come from `overrides.yaml`. The inferred path
(airport inside an impact zone) is automatic and catches most cases early, but
it flags *risk*, not a confirmed closure.

**Hub tiering is a guess.** 19 of the 69 airports are marked `hub` from
OurAirports' size classification. That is a proxy for cargo importance, not
your network. Fix the `tier` column.

**Administrative screening is approximate.** Historical district/regency
boundaries identify places named in news. They can include unaffected areas,
and missing or ambiguous names still require review. The optional buffer is
an operator-selected screening distance, not a calibrated risk prediction.

**MAGMA will break.** It is a scrape. When it does, volcano events still arrive
via GDACS, just without Indonesian alert levels and official exclusion radii.

**GDELT is unverified from my side.** The endpoint is stable and well known, but
I could not reach it to confirm. Run `--dry-run` and check the `gdelt` line in
`source_health` before relying on it.

**Facility list is static.** `latlong.csv` is a snapshot. Wire it to whatever
system owns station master data, or the map will quietly go stale as the
network changes.
