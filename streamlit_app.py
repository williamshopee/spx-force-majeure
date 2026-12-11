"""
SPX Force Majeure Watch (BCP) — Streamlit app.

Team login routes each team to the map built for them:
  General Map — L&D, HSE, OTM, 3PLM, Control Tower, SLA
  SOC Map     — SOC only (manpower and capacity layers, in development)

NOTE ON SECURITY. This login stops the wrong team opening the wrong map.
It is NOT a confidentiality control: the app runs on public infrastructure
and anything committed to the repo is readable without passing this screen.
"""

import json
import hashlib
from html import escape
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import streamlit as st
from build_map import load_stations
from stuck_tracker import SnapshotStore, embed_snapshot, refresh_due
from capacity_planning import PlanningStore, embed_planning
from planning_responses import ResponseStore, ResponseError, campaign_row, make_response, URL as RESPONSES_URL
from weather_forecast import ForecastStore, ForecastError, request_codes, embed_forecasts, distance, forecast_due
from rainfall14 import embed_rainfall
from fm_history import DB_NAME
from history_ui import render_history
from streamlit.components.v1 import declare_component

st.set_page_config(
    page_title="SPX BCP — Geospatial Analysis",
    page_icon="https://vectorseek.com/wp-content/uploads/2023/11/SPX-Express-Indonesia-white-Logo-Vector.svg-.png",
    layout="wide",
    initial_sidebar_state="collapsed",
)

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# teams and login
# ---------------------------------------------------------------------------
# Each team has its own password so access can be revoked per team.
# Passwords live in Streamlit Cloud -> Settings -> Secrets, never in this file.

TEAMS = {
    "General": {"map": "general"},
    "SOC":     {"map": "soc", "label": "Sorting Center"},
}


def check_password(team: str, entered: str) -> bool:
    try:
        expected = st.secrets["passwords"][team]
    except (KeyError, FileNotFoundError):
        return False
    return bool(expected) and entered == expected


def login_screen():
    st.markdown("""
    <style>
        .block-container { padding-top: 4rem !important; max-width: 460px !important; }
        footer, header { visibility: hidden; }
        .stAppDeployButton { display: none; }
        .login-title { font-size: 26px; font-weight: 700; margin-bottom: 2px; }
        .login-sub { color: #8aa; font-size: 14px; margin-bottom: 26px; }
        .login-note { color: #667; font-size: 12px; margin-top: 22px; line-height: 1.5; }
    </style>
    """, unsafe_allow_html=True)

    st.markdown('<div class="login-title">SPX - Geospatial Analysis</div>',
                unsafe_allow_html=True)
    st.markdown('<div class="login-sub">Sign in with your team credentials.</div>',
                unsafe_allow_html=True)

    team = st.selectbox("Team", list(TEAMS.keys()),
                        format_func=lambda t: f"{t} Map")
    pwd = st.text_input("Password", type="password")

    if st.button("Sign in", use_container_width=True, type="primary"):
        if check_password(team, pwd):
            st.session_state.team = team
            st.session_state.map_view = TEAMS[team]["map"]
            st.rerun()
        else:
            st.error("Wrong password for that team.")

    st.markdown(
        '<div class="login-note">Contact L&D if you need access.</div>',
        unsafe_allow_html=True)


if "team" not in st.session_state:
    login_screen()
    st.stop()

TEAM = st.session_state.team
VIEW = st.session_state.map_view
VIEW_NAME = "General Map" if VIEW == "general" else "SOC Map"

# ---------------------------------------------------------------------------
# styling
# ---------------------------------------------------------------------------

st.markdown("""
<style>
    .block-container, .stMainBlockContainer {
        padding: 0 !important; margin: 0 !important; max-width: 100% !important;
    }
    footer, header, #MainMenu, .stAppDeployButton { display: none !important; }
    [data-testid="stSidebar"] { display: none !important; }
    .stMain { overflow: hidden; background: #0c1723; }
    .stElementContainer, [data-testid="element-container"] {
        padding: 0 !important; margin: 0 !important;
    }
    [data-testid="stVerticalBlock"] { gap: 0 !important; }
    [data-testid="stHorizontalBlock"] {
        min-height: 48px; height: 48px; align-items: center;
        flex-wrap: nowrap !important; padding: 5px 16px;
        background: #101d2b; border-bottom: 1px solid #283a4b;
    }
    [data-testid="stHorizontalBlock"] [data-testid="stColumn"] {
        min-width: 0 !important;
    }
    [data-testid="stHorizontalBlock"] [data-testid="stCaptionContainer"] p {
        color: #a5b8c8; font-size: 11px; margin: 0;
    }
    [data-testid="stPopover"] { display: flex; justify-content: flex-end; }
    [data-testid="stPopover"] > button {
        min-height: 30px; padding: 3px 12px; border: 1px solid #344b60;
        background: #172839; color: #dce8f1; border-radius: 6px;
    }
    [data-testid="stPopover"] > button p { font-size: 12px; }
    [data-testid="stPopoverBody"] { background: #122132; color: #dce8f1; }
    [data-testid="stPopoverBody"] [data-testid="stVerticalBlock"] { gap: 10px !important; }
    iframe[title="st.iframe"], iframe[title$=".soc_map"], iframe[title$=".general_map"] {
        display: block; width: 100%; height: calc(100dvh - 48px) !important;
        min-height: 0 !important; border: none; margin: 0;
    }
</style>
""", unsafe_allow_html=True)


def ensure_deps():
    try:
        import yaml  # noqa: F401
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyyaml", "--quiet"])


def run_ingest() -> dict:
    ensure_deps()
    script = HERE / "ingest.py"
    if not script.exists():
        return {"ok": False, "stdout": "", "stderr": "ingest.py not found", "code": 1}
    try:
        result = subprocess.run(
            [sys.executable, str(script), "--config", str(HERE / "config.yaml")],
            capture_output=True, text=True, timeout=180)
        return {"ok": result.returncode == 0, "stdout": result.stdout,
                "stderr": result.stderr, "code": result.returncode}
    except subprocess.TimeoutExpired:
        return {"ok": False, "stdout": "",
                "stderr": "Ingestion timed out (180s). MAGMA is likely unreachable.", "code": -1}


def build_map_html(view: str) -> str:
    """
    General Map and SOC Map are built from the same template but different
    data. The network chain is only passed for SOC, so the General Map's HTML
    contains no network data at all rather than hiding it client-side.
    """
    script = HERE / "build_map.py"
    if not script.exists():
        return ""

    out_name = "map_soc.html" if view == "soc" else "map.html"
    cmd = [sys.executable, str(script),
           "--template", str(HERE / "map_template.html"),
           "--stations", str(HERE / "latlong.csv"),
           "--airports", str(HERE / "airports.csv"),
           "--events", str(HERE / "events.json"),
           "--embed", "--out", str(HERE / out_name)]

    if view == "soc":
        net = HERE / "network.csv"
        if net.exists():
            cmd += ["--network", str(net)]
        prof = HERE / "soc_profile.csv"
        if prof.exists():
            cmd += ["--profile", str(prof)]

    subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    p = HERE / out_name
    return p.read_text(encoding="utf-8") if p.exists() else ""


def load_events() -> dict | None:
    p = HERE / "events.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def load_csv() -> bytes | None:
    p = HERE / "impacted_facilities.csv"
    return p.read_bytes() if p.exists() else None


@st.cache_data(ttl=600, show_spinner=False)
def cached_ingest(ts: int) -> dict:
    return run_ingest()


@st.cache_data(ttl=600, show_spinner=False)
def cached_map(ts: int, view: str, revision: tuple) -> str:
    return build_map_html(view)


@st.cache_resource
def tracker_store(parser_revision):
    return SnapshotStore()


def cached_tracker(settings, credential_revision, station_revision, parser_revision, _service_info, force=False):
    stations = load_stations(HERE / "latlong.csv")
    key = (settings["spreadsheet_id"], settings["worksheet_gid"], credential_revision, station_revision)
    return tracker_store(parser_revision).refresh(key, settings, _service_info, stations, force=force)


def load_tracker():
    try:
        settings = dict(st.secrets["stuck_tracker"])
        if settings.get("service_account_json"):
            service_info = json.loads(settings["service_account_json"])
        else:
            service_info = dict(st.secrets["gcp_service_account"])
        if not isinstance(service_info, dict):
            raise ValueError("Expected service account JSON")
        settings = {"spreadsheet_id": str(settings["spreadsheet_id"]),
                    "worksheet_gid": int(settings["worksheet_gid"])}
    except (KeyError, FileNotFoundError, ValueError, TypeError):
        return {"status": "unconfigured", "rows": {},
                "message": "A read-only Google Sheets connection needs to be configured by the app owner. No tracker values have been loaded."}
    # Cache identity changes on key rotation, without retaining a key in output.
    revision = hashlib.sha256(json.dumps(service_info, sort_keys=True).encode()).hexdigest()
    return cached_tracker(settings, revision,
                          (HERE / "latlong.csv").stat().st_mtime_ns,
                          hashlib.sha256((HERE / "stuck_tracker.py").read_bytes()).hexdigest(),
                          service_info, force=st.session_state.pop("tracker_force_refresh", False))


@st.cache_resource
def planning_store(revision):
    return PlanningStore()


def load_planning():
    try:
        settings = dict(st.secrets["stuck_tracker"])
        service_info = (json.loads(settings["service_account_json"]) if settings.get("service_account_json")
                        else dict(st.secrets["gcp_service_account"]))
        if not isinstance(service_info, dict):
            raise ValueError("Expected service account JSON")
    except (KeyError, FileNotFoundError, ValueError, TypeError):
        return {kind:{"status":"unconfigured","rows":[],"message":"Connect the app's read-only service account to the planning workbook to load this menu."}
                for kind in ("campaign","capacity")}
    credential_revision = hashlib.sha256(json.dumps(service_info, sort_keys=True).encode()).hexdigest()
    revision = tuple(hashlib.sha256((HERE / name).read_bytes()).hexdigest()
                     for name in ("capacity_planning.py", "stuck_tracker.py"))
    station_revision = hashlib.sha256((HERE / "latlong.csv").read_bytes()).hexdigest()
    stations = load_stations(HERE / "latlong.csv")
    force = st.session_state.pop("planning_force_refresh", False)
    store = planning_store(revision)
    return {kind:store.get(kind,(credential_revision,station_revision),service_info,stations,force=force)
            for kind in ("campaign","capacity")}


@st.cache_resource
def response_store():
    return ResponseStore()


def response_credentials():
    try:
        settings = dict(st.secrets["stuck_tracker"])
        value = (json.loads(settings["service_account_json"]) if settings.get("service_account_json")
                 else dict(st.secrets["gcp_service_account"]))
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (KeyError, FileNotFoundError, ValueError, TypeError):
        raise ResponseError("The app's Google Sheets connection is not configured. Contact the app owner.") from None


def close_response_form():
    st.session_state.pop("pending_plan", None)


@st.dialog("Campaign tactical plan", width="large", on_dismiss=close_response_form)
def response_form():
    pending = st.session_state.get("pending_plan")
    if VIEW != "soc" or not pending:
        return
    row = pending["row"]
    st.subheader(row["name"])
    st.caption(f"Campaign {pending['campaign']} · {row.get('judgment') or 'Judgment unavailable'}")
    if pending.get("saved"):
        st.success("Response saved to Google Sheets.")
        st.caption("Reference: " + pending["submission_id"])
        st.caption("It is included in the responses CSV under Account. The planning source is unchanged.")
        if st.button("Done", key="plan_done"):
            close_response_form()
            st.rerun()
        return
    st.write("Add your office email and the actions planned for this facility.")
    with st.form("campaign_response_" + pending["submission_id"]):
        email = st.text_input("Office email", max_chars=254, placeholder="name@company.com")
        plan = st.text_area("Tactical plan", max_chars=4000, height=170,
                            placeholder="Describe the actions, resources needed, and next steps.")
        target = st.date_input("Target completion date (optional)", value=None)
        st.caption("Your email and response will be saved in the campaign response workbook and included in its CSV export. Email addresses are recorded as entered.")
        submitted = st.form_submit_button("Submit response", type="primary")
    if submitted:
        try:
            record = make_response(pending, email, plan, target)
            with st.spinner("Saving response…"):
                response_store().save(response_credentials(), record)
            pending["saved"] = True
            st.session_state.pop("planning_response_csv", None)
            st.rerun(scope="fragment")
        except ResponseError as error:
            st.error(str(error))
    if st.button("Cancel", key="plan_cancel"):
        close_response_form()
        st.rerun()


def time_bucket():
    return int(time.time()) // 600


def open_history():
    st.session_state['history_open'] = True


def close_history():
    st.session_state.pop('history_open', None)


@st.dialog('Force majeure history', width='large', on_dismiss=close_history)
def history_dialog():
    st.markdown('''<span id="fm-history-dialog" hidden></span><style>
      div:has(>[role="dialog"] #fm-history-dialog){width:min(960px,calc(100vw - 48px))!important;max-width:calc(100vw - 48px)!important}
      [role="dialog"]:has(#fm-history-dialog){position:relative!important;width:100%!important;box-sizing:border-box!important;max-height:calc(100dvh - 64px)!important;overflow-y:auto!important}
      [role="dialog"] [data-testid="stVerticalBlock"]{gap:12px!important}
      [role="dialog"] [data-testid="stHorizontalBlock"]{height:auto!important;min-height:0!important;padding:0!important;border:0!important;background:transparent!important;align-items:start!important}
    </style>''', unsafe_allow_html=True)
    render_history(HERE / DB_NAME)
    if st.button('Close history'):
        close_history()
        st.rerun()


def source_time(value):
    from zoneinfo import ZoneInfo
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        age = int((datetime.now(timezone.utc) - stamp).total_seconds() / 60)
        relative = f"{age} min ago" if age >= 0 else f"in {-age} min"
        return stamp.astimezone(ZoneInfo("Asia/Jakarta")).strftime("%d %b %H:%M WIB") + f" ({relative})"
    except (ValueError, AttributeError, TypeError):
        return "not recorded"


def visible_event(ev):
    if ev.get("assessment") != "official_warning":
        return True
    from weather_cap import active_warning
    return active_warning(ev)


@st.cache_resource
def forecast_store(revision):
    return ForecastStore()


def load_forecast_request(event=None):
    revision=hashlib.sha256((HERE / "weather_forecast.py").read_bytes()).hexdigest()
    snapshot=st.session_state.get("forecast_snapshot", {"rows":[]})
    try:
        if event is not None:
            codes, selection=request_codes(event,load_stations(HERE / "latlong.csv"))
        else:
            codes=[r["code"] for r in snapshot.get("rows",[])][:12]
            selection=snapshot.get("selection",{})
        if not codes:
            return snapshot
        with st.spinner("Loading BMKG forecasts…"):
            rows=forecast_store(revision).get_many(codes)
        if selection.get("facility"):
            selection={**selection,"code":codes[0]}
            if rows and rows[0].get("lat") is not None:
                km=distance([selection["facility_lat"],selection["facility_lon"]],[rows[0]["lat"],rows[0]["lon"]])
                if km>25:
                    raise ForecastError("The BMKG forecast point is more than 25 km from this facility. Load a local map area to review nearby villages.")
                selection["distance_km"]=round(km,2)
        ok=sum(r.get("status")=="ok" for r in rows)
        return {"rows":rows,"selection":selection,"message":f"{ok} of {len(rows)} locations checked successfully. Select a point or village for the 3-day timeline."}
    except ForecastError as error:
        return {**snapshot,"message":str(error)}


# Keep account controls outside the map; the map owns all filters and analysis.
ts = time_bucket()
incoming_plan = st.session_state.get("soc_map")
response_busy = VIEW == "soc" and (bool(st.session_state.get("pending_plan")) or
    (isinstance(incoming_plan, dict) and incoming_plan.get("type") == "planning_input" and
     incoming_plan.get("nonce") != st.session_state.get("last_plan_event")))
incoming_forecast=st.session_state.get("general_map")
forecast_busy=VIEW=="general" and isinstance(incoming_forecast,dict) and incoming_forecast.get("type") in ("forecast_facility","forecast_area") and incoming_forecast.get("nonce")!=st.session_state.get("last_forecast_event")
report = st.session_state.get("last_ingest_report") if response_busy or forecast_busy or st.session_state.get('history_open') else None
if report is None:
    with st.spinner("Updating the map…"):
        report = cached_ingest(ts)
st.session_state["last_ingest_report"] = report
events = load_events()
tracker = load_tracker() if VIEW == "general" else None
planning = load_planning() if VIEW == "soc" else None
forecast = None
if VIEW == "general":
    if forecast_busy:
        st.session_state["last_forecast_event"]=incoming_forecast.get("nonce")
        st.session_state["forecast_snapshot"]=load_forecast_request(incoming_forecast)
    elif st.session_state.pop("forecast_check_due",False):
        st.session_state["forecast_snapshot"]=load_forecast_request()
    forecast=st.session_state.get("forecast_snapshot", {"rows":[]})

identity, account = st.columns([4, 1])
identity.caption(f"{VIEW_NAME} · Indonesia")
if st.session_state.get('history_open'):
    account.button('Account', disabled=True, use_container_width=True)
else:
    with account.popover("Account"):
        st.markdown(f"**{VIEW_NAME}**")
        st.caption(f"Signed in as {TEAM}")
        st.button('Force majeure history', on_click=open_history, use_container_width=True)
        if events:
            st.caption("Snapshot: " + source_time(events.get("generated_at")))
        if tracker:
            if tracker.get("fetched_at"):
                st.caption("L&D tracker read: " + source_time(tracker["fetched_at"]))
            if tracker["status"] != "ok":
                st.warning(tracker["message"])
        if planning:
            for kind, snapshot in planning.items():
                label = "Campaign preparation" if kind == "campaign" else "Long-term capacity"
                if snapshot.get("fetched_at"):
                    st.caption(label + " read: " + source_time(snapshot["fetched_at"]))
                if snapshot["status"] != "ok":
                    st.warning(label + ": " + snapshot["message"])
            st.markdown("**Campaign responses**")
            st.link_button("Open responses workbook", RESPONSES_URL, use_container_width=True)
            if st.button("Prepare responses CSV", use_container_width=True):
                try:
                    st.session_state["planning_response_csv"] = response_store().export(response_credentials())
                except ResponseError as error:
                    st.session_state.pop("planning_response_csv", None)
                    st.error(str(error))
            if st.session_state.get("planning_response_csv") is not None:
                st.download_button("Download responses CSV", st.session_state["planning_response_csv"],
                                   file_name="spx-campaign-responses.csv", mime="text/csv", use_container_width=True)
                st.caption("Prepared on request. Prepare again to include newer submissions.")
        if st.button("Refresh data", use_container_width=True):
            st.session_state["tracker_force_refresh"] = True
            if VIEW == "soc":
                st.session_state["planning_force_refresh"] = True
            st.cache_data.clear()
            st.rerun()
        csv_data = load_csv()
        if csv_data:
            st.download_button("Download impact CSV", data=csv_data,
                               file_name="spx-impacted-facilities.csv", mime="text/csv",
                               use_container_width=True)
        if not report["ok"]:
            st.warning("The latest refresh could not finish. Check source freshness in Layers.")
            with st.expander("Refresh diagnostics"):
                st.code(report["stderr"] or report["stdout"] or "No output", language="text")
        st.caption("Use Updates to review events, Facilities to search, Navigate for directions, and Layers for overlays and source freshness.")
        if st.button("Sign out", use_container_width=True):
            for key in ("team", "map_view", "pending_plan", "last_plan_event", "planning_response_csv", "last_ingest_report", "forecast_snapshot", "last_forecast_event", "forecast_check_due", 'history_open'):
                st.session_state.pop(key, None)
            st.rerun()

map_revision = tuple((name, (HERE / name).stat().st_mtime_ns)
                     for name in ("events.json", "map_template.html", "build_map.py", "turf.min.js", "navigation.js", "facility_insights.js", "stuck_tracker.js", "stuck_tracker.py", "capacity_planning.js", "capacity_planning.py", "latlong.csv", "weather_forecast.py", "weather_forecast.js", "forecast_locations.json.gz", "rainfall14.py", "rainfall14.js", "rainfall_14d.json.gz", "rainfall_status.json")
                     if (HERE / name).exists())
html = embed_snapshot(cached_map(ts, VIEW, map_revision), tracker, VIEW)
html = embed_planning(html, planning, VIEW)
html = embed_forecasts(html, forecast, VIEW)
html = embed_rainfall(html, VIEW)
if html:
    if VIEW == "soc":
        soc_map = declare_component("soc_map", path=str(HERE / "soc_map_component"))
        event = soc_map(html=html, key="soc_map", default=None)
        if isinstance(event, dict) and event.get("nonce") != st.session_state.get("last_plan_event"):
            row = campaign_row((planning or {}).get("campaign"), event)
            st.session_state["last_plan_event"] = event.get("nonce")
            if row:
                st.session_state["pending_plan"] = {"submission_id":str(uuid4()), "row":row,
                    "campaign":planning["campaign"].get("campaign") or planning["campaign"].get("sheet_title"),
                    "fetched_at":planning["campaign"].get("fetched_at")}
        if st.session_state.get("pending_plan"):
            response_form()
    else:
        general_map=declare_component("general_map",path=str(HERE / "soc_map_component"))
        general_map(html=html,key="general_map",default=None)
else:
    st.error("Map could not be built.")

if st.session_state.get('history_open'):
    history_dialog()


# A running session checks for a new ingestion bucket or repository snapshot.
# The iframe also expires CAP polygons every 30 seconds between app reruns.
st.session_state["map_refresh_checkpoint"] = (ts, map_revision)


@st.fragment(run_every="60s")
def watch_snapshot():
    # A form draft must not be interrupted by an unrelated news/timer rerun.
    if st.session_state.get('history_open') or (VIEW == "soc" and st.session_state.get("pending_plan")):
        return
    revision = tuple((name, (HERE / name).stat().st_mtime_ns)
                     for name in ("events.json", "map_template.html", "build_map.py", "turf.min.js", "navigation.js", "facility_insights.js", "stuck_tracker.js", "stuck_tracker.py", "capacity_planning.js", "capacity_planning.py", "latlong.csv", "weather_forecast.py", "weather_forecast.js", "forecast_locations.json.gz", "rainfall14.py", "rainfall14.js", "rainfall_14d.json.gz", "rainfall_status.json")
                     if (HERE / name).exists())
    if (time_bucket(), revision) != st.session_state.get("map_refresh_checkpoint"):
        st.rerun()
    if VIEW == "general" and refresh_due(tracker):
        st.rerun()
    if VIEW == "general" and forecast_due(st.session_state.get("forecast_snapshot")):
        st.session_state["forecast_check_due"]=True
        st.rerun()
    if VIEW == "soc" and planning and any(refresh_due(s) for s in planning.values()):
        st.rerun()


watch_snapshot()
