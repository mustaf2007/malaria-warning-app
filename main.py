"""Africa Malaria Intelligence — complete Streamlit workspace."""
from __future__ import annotations
from io import BytesIO
from datetime import datetime, timezone
import pandas as pd
import plotly.express as px
import json
import streamlit as st
from malaria_intel.analytics import answer_data_question, available_countries, build_data_quality_tables, compact_observations, filter_observations, forecast_linear, latest_country_values, prepare_who_observations, validate_observations, year_over_year
from malaria_intel.config import APP_NAME, DEFAULT_START_YEAR, DEFAULT_END_YEAR, INDICATORS, SOURCE_LINKS, EXTERNAL_INDICATOR_LABELS, year_range_bounds
from malaria_intel.data_sources import DataSourceError, fetch_dashboard_bundle, discover_who_malaria_indicators, fetch_who_gho_indicator, MAP_METRICS, fetch_map_releases, fetch_map_admin1, fetch_map_admin1_version_coverage, fetch_map_admin1_wfs_reconciliation, fetch_map_series, diagnose_map_country_availability
from malaria_intel.spatial import fetch_country_boundary, fetch_admin1_boundaries, join_admin1_estimates_to_geojson, admin1_year_coverage, prepare_admin1_export
from malaria_intel.reports import build_country_report_pdf, build_africa_report_pdf
from malaria_intel.benchmarking import country_benchmark, benchmark_coverage

st.set_page_config(page_title=APP_NAME, page_icon="🦟", layout="wide", initial_sidebar_state="expanded")
THEMES = {
 "Emerald": ("#071B18","#102A25","#38D9A9","#E8F4F0","#9CB8AE"),
 "Navy": ("#0B1424","#14233A","#69B7FF","#EEF4FF","#A7B6CC"),
 "Light": ("#F4F7F8","#FFFFFF","#087F69","#172B2A","#617472"),
 "Dark": ("#101418","#1B242B","#5ED6C0","#F1F5F4","#AAB8B5"),
}
@st.cache_data(ttl=900, max_entries=2, show_spinner=False)
def load_data(start, end):
    # Each provider is isolated: a temporary outage must not discard data from other sources.
    return fetch_dashboard_bundle(start, end)
@st.cache_data(ttl=86400, max_entries=1, show_spinner=False)
def who_catalogue():
    return discover_who_malaria_indicators()
@st.cache_data(ttl=86400, max_entries=1, show_spinner=False)
def map_releases():
    return fetch_map_releases()
@st.cache_data(ttl=86400, max_entries=2, show_spinner=False)
def map_admin_units(iso3, admin_version):
    diagnostics = {}
    units = fetch_map_admin1(iso3, admin_version, diagnostics=diagnostics)
    return units, diagnostics
@st.cache_data(ttl=86400, max_entries=2, show_spinner=False)
def map_admin1_version_coverage(iso3, current_version):
    return fetch_map_admin1_version_coverage(iso3, current_version)
@st.cache_data(ttl=86400, max_entries=2, show_spinner=False)
def map_admin1_wfs_reconciliation(iso3, boundary_version):
    return fetch_map_admin1_wfs_reconciliation(iso3, boundary_version)
@st.cache_data(ttl=86400, max_entries=2, show_spinner=False)
def map_series(metric, version, level, iso3, admin_id, stat):
    return fetch_map_series(metric, version, level, iso3=iso3, admin_unit_id=admin_id, stat=stat)
@st.cache_data(ttl=86400, max_entries=2, show_spinner=False)
def map_country_boundary(iso3):
    return fetch_country_boundary(iso3)
@st.cache_data(ttl=86400, max_entries=1, show_spinner=False)
def map_admin1_boundary(iso3):
    return fetch_admin1_boundaries(iso3)
def label(code):
    x = next((i for i in INDICATORS if i.code == code), None)
    return f"{x.name} · {x.unit}" if x else EXTERNAL_INDICATOR_LABELS.get(code, code)
def line_chart(df, title, unit):
    if df.empty:
        st.info("No non-missing observations are available for this selection. Try another indicator, country or period.")
        return
    fig = px.line(df, x="year", y="value", color="country", markers=True, title=title,
                  labels={"year":"Reference year","value":unit,"country":"Country"})
    fig.update_layout(hovermode="x unified", legend_title_text="", margin=dict(l=8,r=8,t=55,b=8))
    st.plotly_chart(fig, use_container_width=True)
def excel_bytes(df):
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Observations")
    return buf.getvalue()

with st.sidebar:
    st.markdown("## 🦟 Africa Malaria Intelligence")
    st.caption("Open-data epidemiological intelligence")
    theme_name = st.selectbox("Appearance", list(THEMES))
    bg,panel,accent,fg,muted = THEMES[theme_name]
    if st.button("↻ Refresh public data", use_container_width=True):
        load_data.clear(); who_catalogue.clear(); map_releases.clear(); map_admin_units.clear(); map_admin1_version_coverage.clear(); map_admin1_wfs_reconciliation.clear(); map_series.clear(); map_country_boundary.clear(); map_admin1_boundary.clear(); st.rerun()
    st.caption("Cache policy: short-lived core observations and bounded entries for larger reference/spatial datasets.")
st.markdown(f"""<style>
.stApp{{background:{bg};color:{fg}}}
[data-testid="stSidebar"]{{background:{panel};border-right:1px solid rgba(130,170,160,.18)}}
[data-testid="stMetric"]{{background:{panel};border:1px solid rgba(130,170,160,.24);padding:16px 17px;border-radius:15px;box-shadow:0 5px 18px rgba(0,0,0,.06)}}
[data-testid="stMetricLabel"] p{{color:{muted}!important;font-size:.82rem}}
[data-testid="stMetricValue"]{{color:{fg}!important;font-weight:700}}
[data-testid="stButton"] button,[data-testid="stDownloadButton"] button{{border-radius:10px;font-weight:600;min-height:2.55rem}}
[data-testid="stDataFrame"]{{border:1px solid rgba(130,170,160,.18);border-radius:12px;overflow:hidden}}
[data-testid="stPlotlyChart"]{{border:1px solid rgba(130,170,160,.14);border-radius:14px;padding:5px;background:{panel}}}
.ami-hero{{position:relative;overflow:hidden;padding:30px 32px;border-radius:20px;background:linear-gradient(118deg,{panel} 0%,rgba(20,85,70,.52) 72%,rgba(20,85,70,.2) 100%);border:1px solid rgba(130,170,160,.25);margin:4px 0 20px;box-shadow:0 12px 32px rgba(0,0,0,.10)}}
.ami-eyebrow{{color:{accent};text-transform:uppercase;letter-spacing:.16em;font-size:.72rem;font-weight:800;margin-bottom:8px}}
.ami-hero h1{{font-size:clamp(1.8rem,3.4vw,2.65rem);line-height:1.12;margin:0 0 10px;color:{fg}}}
.ami-lede{{color:{muted};font-size:1.02rem;max-width:850px;line-height:1.55}}
.ami-pill-row{{display:flex;flex-wrap:wrap;gap:8px;margin-top:18px}}
.ami-pill{{display:inline-block;padding:6px 11px;border:1px solid rgba(150,190,180,.28);border-radius:999px;color:{fg};font-size:.78rem;background:rgba(120,160,150,.09)}}
.ami-section-note{{color:{muted};font-size:.9rem;margin-top:-5px;margin-bottom:14px}}
[data-testid="stSidebar"] [role="radiogroup"]{{gap:3px}}
[data-testid="stSidebar"] [role="radiogroup"] label{{padding:5px 8px;border-radius:8px}}
@media(max-width:700px){{.ami-hero{{padding:22px 20px}}}}
</style>""", unsafe_allow_html=True)

with st.spinner("Connecting to public open-data sources…"):
    try:
        countries, rows, statuses = load_data(DEFAULT_START_YEAR, DEFAULT_END_YEAR)
        load_error = None
    except Exception as exc:
        countries, rows, statuses, load_error = [], [], [], str(exc)
country_names = {c["iso3"]:c["name"] for c in countries}
raw = pd.DataFrame(rows) if rows else pd.DataFrame(columns=["iso3","country","year","indicator_code","value","source","source_url"])
# If country metadata is temporarily unavailable, preserve names already carried by observations.
if not country_names and not raw.empty:
    country_names = (raw.dropna(subset=["iso3"]).drop_duplicates("iso3").set_index("iso3")["country"].astype(str).to_dict())
if countries and not raw.empty and not raw["iso3"].isin(country_names).all():
    # Avoid duplicating the full observations table when all rows already belong to
    # the supported African country set (the normal production case).
    raw = raw.loc[raw["iso3"].isin(country_names)]
if st.session_state.get("who_rows"):
    raw = pd.concat([raw, pd.DataFrame(st.session_state.who_rows)], ignore_index=True)
st.sidebar.markdown("### Explore the platform")
st.sidebar.caption("Move from the continental overview to country evidence, spatial analysis and reports.")
nav = st.sidebar.radio("WORKSPACES", [
 "Executive Overview",
 "Country Intelligence",
 "Country Benchmarking",
 "Surveillance & Trends",
 "Spatial Intelligence",
 "Prevention & Health Systems",
 "MAP Subnational Intelligence",
 "Exploratory Forecasts",
 "AI Malaria Analyst",
 "Reports & Downloads",
 "Data Quality & Sources"
], label_visibility="collapsed")

with st.sidebar:
    with st.expander("Analysis filters", expanded=False):
        iso_options = [c["iso3"] for c in countries] or sorted(raw.get("iso3",pd.Series(dtype=str)).dropna().unique())
        # Start with the complete African country set; users can narrow it in the multiselect.
        selected_iso = st.multiselect("Countries", iso_options, default=iso_options)
        years = sorted(raw["year"].dropna().unique().tolist()) if not raw.empty else []
        year_min, year_max = year_range_bounds(years)
        # Keep the full requested analysis window selectable even when sources have gaps.
        year_range = st.slider(
            "Reference period",
            int(year_min),
            int(year_max),
            (int(DEFAULT_START_YEAR), int(DEFAULT_END_YEAR)),
            step=1,
            help="The filter spans 1960 through the current year. Sources contribute only the years they actually publish.",
        )
    with st.expander("Supplementary data", expanded=False):
        upload = st.file_uploader("Upload CSV", type=["csv"], max_upload_size=25, help="Maximum 25 MB. Required columns: iso3,country,year,indicator_code,value,source. Session-only.")
        st.caption("Files are used for this session only.")
if upload is not None:
    try:
        extra = pd.read_csv(upload)
        if "source" not in extra: extra["source"] = "User-uploaded dataset"
        if "source_url" not in extra: extra["source_url"] = "User-provided file"
        extra,_ = validate_observations(extra)
        raw = pd.concat([raw,extra],ignore_index=True)
        st.sidebar.success(f"Added {len(extra):,} session rows.")
    except Exception as exc:
        st.sidebar.error(f"Upload rejected: {exc}")
if not raw.empty:
    raw, quality = validate_observations(raw)
    raw = compact_observations(raw)
else:
    quality = {"rows":0,"missing_values":0,"invalid_rows_removed":0,"duplicate_keys_removed":0,"conflicting_keys_excluded":0,"conflicting_rows_excluded":0,"countries":0,"indicators":0,"years":0}
if load_error:
    st.warning(f"Some public data could not be loaded: {load_error}. The dashboard will continue with any available sources.")
elif not countries:
    st.warning("Country metadata is temporarily unavailable. Country filters are using country codes/names present in the loaded observations.")
if not raw.empty and not any(status.get("status") == "loaded" for status in statuses):
    st.warning("No source currently reports a successful load. Try Refresh public data in the sidebar.")
view = filter_observations(raw,countries=selected_iso or None,start_year=year_range[0],end_year=year_range[1]) if not raw.empty else raw

if nav == "Executive Overview":
    st.markdown(f'<section class="ami-hero"><div class="ami-eyebrow">AFRICA-WIDE · OPEN DATA · EVIDENCE-LED</div><h1>🦟 {APP_NAME}</h1><div class="ami-lede">Open-data intelligence for understanding malaria burden, monitoring long-term trends, comparing countries and exploring prevention evidence across Africa.</div><div class="ami-pill-row"><span class="ami-pill">Country profiles & comparisons</span><span class="ami-pill">Spatial & subnational evidence</span><span class="ami-pill">Prevention & health systems</span><span class="ami-pill">Reports & downloads</span></div></section>', unsafe_allow_html=True)

codes = sorted(raw["indicator_code"].dropna().unique()) if not raw.empty else []
malaria_codes = [c for c in codes if c.startswith("SH.MLR") or c == "SH.STA.MALR" or c.startswith("OWID:")]
default_code = next((c for c in ["SH.MLR.INCD.P3","SH.MLR.CASES","SH.MLR.DEATHS","SH.MLR.MORT"] if c in codes), codes[0] if codes else None)

if nav == "Executive Overview":
    st.subheader("Continental malaria situation")
    st.caption("Latest available observations. Reference years can differ by indicator and country.")
    if raw.empty: st.info("No observations loaded. Check public-source connectivity or upload a compatible dataset.")
    else:
        latest_year = int(raw.loc[raw.value.notna(),"year"].max()) if raw.value.notna().any() else "—"
        a,b,c,d = st.columns(4)
        a.metric("Countries represented",f"{raw.iso3.nunique():,}")
        b.metric("Indicators loaded",f"{raw.indicator_code.nunique():,}")
        c.metric("Observations",f"{len(raw):,}")
        d.metric("Latest reference year",str(latest_year))
        if default_code:
            st.markdown("#### Latest country observations")
            latest = latest_country_values(view,default_code)
            st.dataframe(latest[["country","iso3","year","value","source"]].rename(columns={"country":"Country","iso3":"ISO3","year":"Year","value":"Value","source":"Source"}),use_container_width=True,hide_index=True)
        if malaria_codes:
            code = st.selectbox("Featured malaria indicator",malaria_codes,format_func=label)
            line_chart(filter_observations(view,indicator=code),f"{label(code)} over time",label(code))
        else: st.info("No malaria-specific indicator observations were returned. Context indicators are not substituted for malaria burden.")

elif nav == "Country Intelligence":
    st.subheader("Country intelligence profiles")
    if not codes: st.info("Load data or upload a compatible CSV.")
    else:
        iso = st.selectbox("Country",sorted(raw.iso3.unique()),format_func=lambda x:f"{country_names.get(x,x)} ({x})")
        prof = raw[(raw.iso3==iso)&raw.value.notna()].sort_values("year")
        st.markdown(f"### {country_names.get(iso,iso)}")
        for code in codes:
            series = prof[prof.indicator_code==code]
            if not series.empty:
                latest_year = int(series["year"].max())
                latest_rows = series[series["year"] == latest_year].sort_values(["source", "value"])
                if len(latest_rows) == 1:
                    latest = latest_rows.iloc[0]
                    st.metric(label(code), f"{latest.value:,.3g}", f"Reference year {latest_year} · {latest.source}")
                else:
                    st.markdown(f"**{label(code)} · latest reference year {latest_year}**")
                    st.warning("Multiple source records are available for this indicator and year. Values are shown separately; no source is silently selected or averaged.")
                    st.dataframe(latest_rows[["value", "source", "source_url"]].rename(columns={"value":"Value","source":"Source","source_url":"Source URL"}), use_container_width=True, hide_index=True)
        code = st.selectbox("Historical indicator",codes,format_func=label,key="profile_code")
        line_chart(prof[prof.indicator_code==code],f"{country_names.get(iso,iso)} · {label(code)}",label(code))
        st.dataframe(prof[["year","indicator_code","value","source","source_url"]],use_container_width=True,hide_index=True)

elif nav == "Country Benchmarking":
    st.subheader("Comparable-year country benchmarking")
    st.caption("Compare countries using the same indicator and exact reference year. This avoids misleading comparisons between countries whose latest observations come from different years.")
    if not codes:
        st.info("Load data or upload a compatible dataset to begin benchmarking.")
    else:
        benchmark_code = st.selectbox("Benchmark indicator", codes, format_func=label, key="benchmark_indicator")
        coverage = benchmark_coverage(raw, benchmark_code)
        if coverage.empty:
            st.info("No non-missing country observations are available for this indicator.")
        else:
            coverage["year"] = coverage["year"].astype(int)
            st.markdown("#### Choose a comparable reference year")
            st.dataframe(
                coverage.rename(columns={"year":"Reference year","countries":"Countries with data","observations":"Source observations","sources":"Distinct sources"}),
                use_container_width=True, hide_index=True,
            )
            benchmark_years = coverage["year"].tolist()
            preferred_year = int(coverage.sort_values(["countries","year"], ascending=[False,False]).iloc[0]["year"])
            benchmark_year = st.selectbox(
                "Reference year (exact match)", benchmark_years,
                index=benchmark_years.index(preferred_year),
                key="benchmark_year",
                help="The default is the year with the greatest country coverage; all included countries must have an observation in this exact year.",
            )
            benchmark_countries = st.multiselect(
                "Optional country filter", sorted(raw["iso3"].dropna().astype(str).unique()),
                default=[], format_func=lambda x: f"{country_names.get(x,x)} ({x})",
                key="benchmark_countries",
            )
            try:
                result = country_benchmark(raw, benchmark_code, benchmark_year, benchmark_countries or None)
                first, second, third = st.columns(3)
                first.metric("Countries compared", f"{len(result):,}")
                second.metric("Reference year", str(benchmark_year))
                third.metric("Indicator", label(benchmark_code))
                st.markdown("#### Country comparison")
                st.dataframe(
                    result[["numerical_order","country","iso3","value","percentile","observation_count","source_count","sources"]].rename(columns={
                        "numerical_order":"Value order (high to low)","country":"Country","iso3":"ISO3","value":"Value",
                        "percentile":"Percentile","observation_count":"Source rows","source_count":"Distinct sources","sources":"Sources",
                    }),
                    use_container_width=True, hide_index=True,
                )
                st.download_button(
                    "Download benchmark results · CSV",
                    result.to_csv(index=False).encode("utf-8"),
                    f"{benchmark_code.lower().replace('.','_')}_{benchmark_year}_country_benchmark.csv",
                    "text/csv", use_container_width=True, key="download_country_benchmark",
                )
                fig = px.bar(
                    result.head(20).sort_values("value", ascending=True),
                    x="value", y="country", orientation="h",
                    title=f"Highest numerical values · {label(benchmark_code)} · {benchmark_year}",
                    labels={"value":"Indicator value","country":"Country"},
                )
                fig.update_layout(margin=dict(l=0,r=0,t=55,b=0), yaxis_title=None)
                st.plotly_chart(fig, use_container_width=True)
                st.caption("Value order is strictly numerical, high to low. It is not a judgement of better/worse performance: interpretation depends on the indicator definition, units and direction. Multiple source rows within a country-year are summarised by their median.")
            except ValueError as exc:
                st.warning(str(exc))

elif nav == "Surveillance & Trends":
    st.subheader("Trends and year-on-year analysis")
    if not codes: st.info("No indicator series are loaded.")
    else:
        code=st.selectbox("Indicator",codes,format_func=label)
        countries_pick=st.multiselect("Compare countries",sorted(raw.iso3.dropna().astype(str).unique()),default=(selected_iso[:5] if selected_iso else sorted(raw.iso3.dropna().astype(str).unique())[:5]),key="trend_countries")
        trend=filter_observations(raw,indicator=code,countries=countries_pick or None,start_year=year_range[0],end_year=year_range[1])
        line_chart(trend,f"{label(code)} · country trends",label(code))

        # Keep the year-on-year selector independent from the chart's country selection.
        yoy_countries=available_countries(raw,code)
        if yoy_countries:
            preferred_yoy_country = selected_iso if selected_iso in yoy_countries else yoy_countries[0]
            iso=st.selectbox(
                "Country for year-on-year analysis",
                yoy_countries,
                index=yoy_countries.index(preferred_yoy_country),
                format_func=lambda x: f"{country_names.get(x,x)} ({x})",
                key="trend_yoy_country",
                help="Includes every country with non-missing observations for the selected indicator, independently of the countries shown in the trend chart.",
            )
            changes=year_over_year(raw,code,iso)
            st.caption("Year-on-year changes are calculated only when observations are available for consecutive calendar years. Larger gaps are shown without a one-year change.")
            st.dataframe(changes[["year","value","year_gap","absolute_change","percent_change","change_status","source"]].rename(columns={"year":"Year","value":"Value","year_gap":"Years since prior observation","absolute_change":"Change vs prior year","percent_change":"Change (%)","change_status":"Comparison status","source":"Source"}),use_container_width=True,hide_index=True)
        else:
            st.info("No countries with non-missing observations are available for this indicator.")

elif nav == "Spatial Intelligence":
    st.subheader("Country-level malaria geography")
    if not codes: st.info("No spatial observations are loaded.")
    else:
        code=st.selectbox("Map indicator",codes,format_func=label)
        latest=latest_country_values(raw,code)
        if latest.empty: st.info("No country observations available for this indicator.")
        else:
            latest["country_label"]=latest.iso3.map(lambda x:country_names.get(x,x))
            fig=px.choropleth(latest,locations="iso3",locationmode="ISO-3",color="value",hover_name="country_label",
                hover_data={"iso3":True,"year":True,"value":":,.3g"},color_continuous_scale="YlOrRd",title=f"Latest available · {label(code)}")
            fig.update_geos(showframe=False,showcoastlines=True,showcountries=True,projection_type="natural earth")
            fig.update_layout(margin=dict(l=0,r=0,t=55,b=0))
            st.plotly_chart(fig,use_container_width=True)
            st.caption("Country-level choropleth, not a subnational transmission-risk map. Reference years may differ.")
            st.dataframe(latest[["country_label","iso3","year","value","source"]],use_container_width=True,hide_index=True)

elif nav == "Prevention & Health Systems":
    st.subheader("Prevention, vulnerability and health systems")
    groups={"Treatment & prevention":["SH.MLR.TRET.ZS"],"Population & vulnerability":["SP.POP.TOTL","SP.POP.0014.TO.ZS","SH.DYN.MORT"],"Health systems & financing":["SH.XPD.CHEX.GD.ZS","SH.XPD.CHEX.PC.CD"]}
    for group,items in groups.items():
        st.markdown(f"#### {group}")
        available=[x for x in items if x in codes]
        if not available: st.caption("No observations currently available. This does not mean zero coverage.")
        for code in available: line_chart(filter_observations(view,indicator=code),label(code),label(code))
    st.info("These are contextual programme measures, not direct measures of current transmission, diagnosis quality or treatment effectiveness.")


elif nav == "MAP Subnational Intelligence":
    st.subheader("Malaria Atlas Project · national and subnational estimates")
    st.caption("Published modelled estimates from an explicitly selected MAP release. These are not individual case reports or real-time surveillance.")
    st.markdown("#### 1. Select release and geography")
    if not countries:
        st.error("African country metadata is unavailable. Retry after restoring the World Bank country connector.")
    else:
        try:
            releases = map_releases()
            if not releases:
                st.warning("MAP release metadata is currently unavailable.")
            else:
                release_by_label = {
                    f"{r['version']} · through {r['data_end_year']}{' · provisional' if r['provisional'] else ''}": r
                    for r in releases
                }
                release_label = st.selectbox("MAP data release", list(release_by_label))
                release = release_by_label[release_label]
                country_iso = st.selectbox("Country", sorted(country_names), format_func=lambda x: f"{country_names.get(x,x)} ({x})", key="map_country")
                geography = st.radio("Geographic level", ["National","Subnational (admin-1)"], horizontal=True)
                level = "admin0" if geography == "National" else "admin1"
                refs = release.get("geo_server_refs", {})
                available_metrics = []
                for token, meta in MAP_METRICS.items():
                    if refs.get(meta["availability_key"]):
                        available_metrics.append(token)
                metric = None
                if not available_metrics:
                    st.warning("This release does not advertise any of the supported malaria or intervention metrics.")
                else:
                    metric = st.selectbox("Malaria indicator", available_metrics, format_func=lambda x: f"{MAP_METRICS[x]['name']} · {MAP_METRICS[x]['unit']}")
                    admin_choices = []
                    if level == "admin1":
                        if not release.get("admin_version"):
                            st.error("This MAP release does not provide an administrative boundary version.")
                        else:
                            admin_choices, admin_diagnostics = map_admin_units(country_iso, release["admin_version"])
                            if not admin_choices:
                                st.warning("No admin-1 units were returned for this country and boundary release.")
                                with st.expander("MAP catalogue diagnostics"):
                                    st.caption("Read-only diagnostics from the selected boundary catalogue; no estimates or identifiers are modified.")
                                    st.write({
                                        "Boundary version": admin_diagnostics.get("boundary_version"),
                                        "Catalogue records received": admin_diagnostics.get("catalogue_record_count"),
                                        "Requested ISO3": admin_diagnostics.get("target_iso3"),
                                        "Distinct ISO3 values found": admin_diagnostics.get("iso3_values", []),
                                        "Records matching country": admin_diagnostics.get("matching_country_records"),
                                        "Records matching admin-1": admin_diagnostics.get("matching_admin1_records"),
                                        "Admin-1 units returned": admin_diagnostics.get("returned_admin1_units"),
                                        "Catalogue property fields": admin_diagnostics.get("property_keys", []),
                                    })
                                audit_key = (country_iso, release["admin_version"])
                                if st.button("Check historical MAP boundary versions", key="map_admin1_version_audit"):
                                    try:
                                        with st.spinner("Checking MAP's published admin-1 boundary catalogue…"):
                                            st.session_state["map_admin1_version_audit_result"] = {
                                                "key": audit_key,
                                                "result": map_admin1_version_coverage(country_iso, release["admin_version"]),
                                            }
                                    except DataSourceError as exc:
                                        st.session_state["map_admin1_version_audit_error"] = str(exc)
                                audit_state = st.session_state.get("map_admin1_version_audit_result", {})
                                if audit_state.get("key") == audit_key:
                                    audit = audit_state["result"]
                                    st.caption(
                                        f"Checked {audit['versions_checked']} of {audit['versions_advertised']} "
                                        "MAP-published admin-1 boundary versions."
                                    )
                                    summary_rows = [
                                        {key: value for key, value in item.items() if key != "feature_details"}
                                        for item in audit["results"]
                                    ]
                                    st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)
                                    detailed_features = [
                                        {"Boundary version": item["version"], **feature}
                                        for item in audit["results"]
                                        for feature in item.get("feature_details", [])
                                    ]
                                    if detailed_features:
                                        with st.expander("Inspect returned admin-1 feature records"):
                                            st.caption(
                                                "Raw source properties are preserved in the preview. Geometry checks inspect coordinate "
                                                "structure, finite values, longitude/latitude ranges and polygon-ring closure. "
                                                "These checks do not prove topology validity, correct national extent, or full country coverage."
                                            )
                                            st.dataframe(pd.DataFrame(detailed_features), use_container_width=True, hide_index=True)
                                    st.info(audit["warning"])
                                    if st.button("Compare filtered and unfiltered MAP WFS samples", key="map_admin1_wfs_reconciliation"):
                                        try:
                                            with st.spinner("Comparing bounded MAP WFS samples…"):
                                                st.session_state["map_admin1_wfs_reconciliation_result"] = {
                                                    "key": audit_key,
                                                    "result": map_admin1_wfs_reconciliation(country_iso, release["admin_version"]),
                                                }
                                        except DataSourceError as exc:
                                            st.session_state["map_admin1_wfs_reconciliation_error"] = str(exc)
                                    reconcile_state = st.session_state.get("map_admin1_wfs_reconciliation_result", {})
                                    if reconcile_state.get("key") == audit_key:
                                        reconciliation = reconcile_state["result"]
                                        st.markdown("#### Filtered versus unfiltered WFS sample")
                                        st.caption(reconciliation["mapping_note"])
                                        st.caption(reconciliation["interpretation_note"])
                                        st.caption("Advertised admin-1 feature types: " + ", ".join(reconciliation["advertised_feature_types"]))
                                        for sample_key in ("filtered", "unfiltered"):
                                            sample = reconciliation[sample_key]
                                            st.markdown(f"**{sample['query']}**")
                                            st.write({
                                                "Features received": sample["features_received"],
                                                "WFS numberReturned": sample["number_returned"],
                                                "WFS numberMatched": sample["number_matched"],
                                                "Sample ISO3 distribution": sample["iso3_sample_counts"],
                                                "Property keys": sample["property_keys"],
                                            })
                                            if sample_key == "filtered" and sample.get("feature_identity_diagnostics"):
                                                identity_rows = sample["feature_identity_diagnostics"]
                                                unusable = [row for row in identity_rows if not row["admin1_identity_usable"]]
                                                usable = len(identity_rows) - len(unusable)
                                                st.caption(
                                                    f"Identity check for inspected features: {usable} usable admin-1 identity/identities; "
                                                    f"{len(unusable)} incomplete or placeholder record(s). This is not a national coverage assessment."
                                                )
                                                if unusable:
                                                    st.warning(
                                                        "At least one country-matched WFS feature is a placeholder or lacks a usable admin-1 identity. "
                                                        "Do not treat it as an administrative unit or use it to establish subnational coverage."
                                                    )
                                                with st.expander("Inspect interpreted country-filtered feature identity"):
                                                    st.dataframe(pd.DataFrame(identity_rows), use_container_width=True, hide_index=True)
                                            if sample["sample_properties"]:
                                                with st.expander(f"Inspect {sample['query']} source properties"):
                                                    st.dataframe(pd.DataFrame(sample["sample_properties"]), use_container_width=True, hide_index=True)
                                    reconcile_error = st.session_state.get("map_admin1_wfs_reconciliation_error")
                                    if reconcile_error:
                                        st.warning(f"MAP WFS reconciliation unavailable: {reconcile_error}")
                                audit_error = st.session_state.get("map_admin1_version_audit_error")
                                if audit_error:
                                    st.warning(f"Historical boundary audit unavailable: {audit_error}")
                    if level == "admin0" or admin_choices:
                        if st.button("Load MAP estimates", type="primary"):
                            try:
                                with st.spinner("Retrieving MAP estimates and uncertainty bounds…"):
                                    means = map_series(metric, release["version"], level, country_iso, None, "mean")
                                    result = pd.DataFrame(means)
                                    if level == "admin1":
                                        names = {u["id"]:u["name"] for u in admin_choices}
                                        result["country"] = result["admin1_id"].map(names).fillna(result["country"])
                                        result = result[result["admin1_id"].isin(names)]
                                    if metric not in {"Antimalarial_EFT-rate","IRS_coverage-rate"}:
                                        lower = pd.DataFrame(map_series(metric, release["version"], level, country_iso, None, "lci"))
                                        upper = pd.DataFrame(map_series(metric, release["version"], level, country_iso, None, "uci"))
                                        keys = ["year", "admin1_id"] if level == "admin1" else ["year", "iso3"]
                                        if not lower.empty and not upper.empty:
                                            result = result.merge(lower[keys+["value"]].rename(columns={"value":"lower_bound"}),on=keys,how="left")
                                            result = result.merge(upper[keys+["value"]].rename(columns={"value":"upper_bound"}),on=keys,how="left")
                                    result["country"] = result["country"].replace("", country_names.get(country_iso,country_iso))
                                    if level == "admin1":
                                        st.session_state.map_admin1_join = None
                                        st.session_state.map_admin1_boundary_meta = None
                                        try:
                                            boundary_data = map_admin1_boundary(country_iso)
                                            joined = join_admin1_estimates_to_geojson(
                                                boundary_data["geojson"], admin_choices, result.to_dict("records")
                                            )
                                            st.session_state.map_admin1_join = joined
                                            st.session_state.map_admin1_boundary_meta = boundary_data
                                        except Exception as boundary_exc:
                                            st.warning(f"Subnational boundary map unavailable; the MAP time series and table remain available. Details: {boundary_exc}")
                                    else:
                                        st.session_state.map_admin1_join = None
                                        st.session_state.map_admin1_boundary_meta = None
                                    st.session_state.map_result = result
                                    st.session_state.map_context = {
                                        "metric":metric,"version":release["version"],"level":level,
                                        "country":country_names.get(country_iso,country_iso),
                                        "iso3":country_iso,
                                        "provisional":release["provisional"],
                                    }
                            except Exception as exc:
                                request_key = (release["version"], metric, level, country_iso)
                                st.session_state["map_request_error"] = {
                                    "key": request_key,
                                    "message": str(exc),
                                }
                                st.error(f"MAP retrieval failed: {exc}")
                            else:
                                st.session_state.pop("map_request_error", None)
                                st.session_state.pop("map_country_availability_result", None)
                                st.session_state.pop("map_country_availability_error", None)

                    request_key = (release["version"], metric, level, country_iso) if metric else None
                    request_error = st.session_state.get("map_request_error", {})
                    if (
                        level == "admin0"
                        and metric
                        and request_error.get("key") == request_key
                    ):
                        st.markdown("#### National series availability check")
                        st.caption(
                            "Optional diagnostic: checks whether this country appears in the unfiltered "
                            "national MAP series for the selected release, indicator and mean statistic. "
                            "It does not reload estimates or interpret missing values as zero."
                        )
                        if st.button(
                            "Check country availability in this national series",
                            key="map_country_availability_check",
                        ):
                            try:
                                with st.spinner("Checking the published national country dimension…"):
                                    diagnostic = diagnose_map_country_availability(
                                        metric, release["version"], country_iso, "mean"
                                    )
                                    st.session_state["map_country_availability_result"] = {
                                        "key": request_key,
                                        "result": diagnostic,
                                    }
                                    st.session_state.pop("map_country_availability_error", None)
                            except Exception as diagnostic_exc:
                                st.session_state["map_country_availability_error"] = {
                                    "key": request_key,
                                    "message": str(diagnostic_exc),
                                }

                        diagnostic_state = st.session_state.get("map_country_availability_result", {})
                        if diagnostic_state.get("key") == request_key:
                            diagnostic = diagnostic_state["result"]
                            st.write({
                                "Selected release": diagnostic["release"],
                                "Indicator": MAP_METRICS[diagnostic["metric"]]["name"],
                                "Statistic": diagnostic["statistic"],
                                "Country ISO3": diagnostic["iso3"],
                                "Countries in returned national series": diagnostic["country_count"],
                            })
                            if diagnostic["country_present"]:
                                st.info(
                                    f"{country_names.get(country_iso, country_iso)} ({country_iso}) appears "
                                    "in the returned national country dimension. The original filtered "
                                    "request failure may have another upstream cause."
                                )
                            else:
                                st.warning(
                                    f"{country_names.get(country_iso, country_iso)} ({country_iso}) is not "
                                    "present in the returned national country dimension for this release, "
                                    "indicator and statistic. This indicates unavailable series coverage, "
                                    "not zero malaria cases."
                                )
                        diagnostic_error = st.session_state.get("map_country_availability_error", {})
                        if diagnostic_error.get("key") == request_key:
                            st.warning(
                                "The country-availability diagnostic could not be completed. "
                                f"The original MAP error remains: {diagnostic_error['message']}"
                            )
                result = st.session_state.get("map_result")
                context = st.session_state.get("map_context")
                context_matches = (
                    context is not None
                    and metric is not None
                    and context.get("version") == release["version"]
                    and context.get("iso3") == country_iso
                    and context.get("metric") == metric
                    and context.get("level") == level
                )
                if result is not None and context_matches:
                    if context["provisional"]:
                        st.warning("The selected MAP release is marked provisional.")
                    st.markdown("#### 2. Explore the estimates")
                    st.caption(f"{context['country']} · release {context['version']} · {MAP_METRICS[context['metric']]['name']}")
                    plot = result.copy()
                    fig = px.line(plot, x="year", y="value", color="country" if context["level"]=="admin1" else None,
                                  markers=True, title=MAP_METRICS[context["metric"]]["name"],
                                  labels={"year":"Year","value":MAP_METRICS[context["metric"]]["unit"],"country":"Admin-1 unit"})
                    if {"lower_bound","upper_bound"}.issubset(plot.columns) and context["level"]=="admin0":
                        fig.add_scatter(x=plot.year,y=plot.upper_bound,mode="lines",line=dict(width=0),showlegend=False,hoverinfo="skip")
                        fig.add_scatter(x=plot.year,y=plot.lower_bound,mode="lines",fill="tonexty",line=dict(width=0),name="Published uncertainty range",hoverinfo="skip")
                    fig.update_layout(hovermode="x unified",margin=dict(l=8,r=8,t=55,b=8))
                    st.plotly_chart(fig,use_container_width=True)
                    if context["level"] == "admin1":
                        joined = st.session_state.get("map_admin1_join")
                        boundary_meta = st.session_state.get("map_admin1_boundary_meta")
                        st.markdown("#### 3. Subnational spatial distribution")
                        if joined and boundary_meta and joined["matched_units"] > 0 and joined["rows"]:
                            joined_rows = pd.DataFrame(joined["rows"])
                            year_coverage = admin1_year_coverage(
                                joined_rows.to_dict("records"), joined["matched_units"]
                            )
                            coverage_by_year = {item["year"]: item for item in year_coverage}
                            map_years = [item["year"] for item in year_coverage]
                            best_coverage_year = max(
                                map_years,
                                key=lambda year: (coverage_by_year[year]["observed_units"], year),
                            )
                            selected_map_year = st.selectbox(
                                "Map reference year", map_years,
                                index=map_years.index(best_coverage_year),
                                format_func=lambda year: (
                                    f"{year} · {coverage_by_year[year]['observed_units']:,}/"
                                    f"{coverage_by_year[year]['total_matched_units']:,} units "
                                    f"({coverage_by_year[year]['coverage_pct']:.0f}% coverage)"
                                ),
                                key="map_admin1_spatial_year",
                            )
                            selected_coverage = coverage_by_year[selected_map_year]
                            st.caption(
                                f"Estimates available for {selected_coverage['observed_units']:,} of "
                                f"{selected_coverage['total_matched_units']:,} boundary-matched units "
                                f"({selected_coverage['coverage_pct']:.1f}%) in {selected_map_year}. "
                                "Unobserved units are left uncoloured; they are not treated as zero."
                            )
                            map_rows = joined_rows[joined_rows["year"].astype(int) == int(selected_map_year)].copy()
                            if not map_rows.empty:
                                spatial_fig = px.choropleth(
                                    map_rows,
                                    geojson=joined["geojson"],
                                    locations="map_admin1_id",
                                    featureidkey="properties.map_admin1_id",
                                    color="value",
                                    hover_name="admin1_name",
                                    hover_data={"map_admin1_id":True,"year":True,"value":":,.3g"},
                                    color_continuous_scale="YlOrRd",
                                    title=f"{MAP_METRICS[context['metric']]['name']} · {selected_map_year}",
                                    labels={"value":MAP_METRICS[context["metric"]]["unit"]},
                                )
                                spatial_fig.update_geos(fitbounds="locations", visible=False, showcountries=True)
                                spatial_fig.update_layout(margin=dict(l=0,r=0,t=55,b=0),height=560)
                                st.plotly_chart(spatial_fig,use_container_width=True)
                            a,b,c=st.columns(3)
                            a.metric("Boundary units matched",f"{joined['matched_units']:,}")
                            b.metric("MAP admin-1 units",f"{joined['total_map_units']:,}")
                            c.metric("MAP catalogue match",f"{joined['map_unit_match_pct']:.1f}%")
                            st.caption(
                                f"Boundary geometry match: {joined['matched_units']:,} of "
                                f"{joined['total_boundary_units']:,} boundary units "
                                f"({joined['boundary_unit_match_pct']:.1f}%). "
                                "The two percentages use different denominators."
                            )
                            st.caption(
                                f"Boundary year: {boundary_meta['boundary_year']} · "
                                f"Boundary source: {boundary_meta['boundary_source']} · "
                                f"Licence: {boundary_meta['license']}"
                            )
                            export_rows = prepare_admin1_export(
                                joined_rows,
                                country_name=context["country"],
                                iso3=context["iso3"],
                                provisional=context["provisional"],
                            )
                            st.download_button(
                                "Download mapped admin-1 estimates · CSV",
                                export_rows.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"),
                                f"{context['country'].lower().replace(' ','_')}_map_admin1_{context['metric']}.csv",
                                "text/csv",
                            )
                            if joined["unmatched_map_names"] or joined["unmatched_boundary_names"]:
                                with st.expander("Geographic coverage audit · unmatched units"):
                                    st.caption("Only unique exact name matches after conservative text normalisation are mapped. The two lists below identify unmatched MAP catalogue units and unmatched boundary polygons separately. Neither is assigned an estimate by guessing.")
                                    if joined["unmatched_map_names"]:
                                        st.markdown("**MAP catalogue units without a matched boundary**")
                                        st.write(", ".join(joined["unmatched_map_names"]))
                                    if joined["unmatched_boundary_names"]:
                                        st.markdown("**Boundary polygons without a matched MAP unit**")
                                        st.write(", ".join(joined["unmatched_boundary_names"]))
                        else:
                            st.warning("A subnational map could not be produced because no MAP admin-1 estimates could be safely matched to the available boundary geometry. The time-series chart and MAP estimate table remain available.")
                    if "possible_missing_zero" in result and result.possible_missing_zero.any():
                        st.warning("MAP documents that some zero values can indicate unavailable estimates. Review release availability and neighbouring years before interpreting zero as no burden.")
                    st.dataframe(result,use_container_width=True,hide_index=True)
                    st.download_button("Download MAP estimates · CSV",result.to_csv(index=False).encode("utf-8"),"map_malaria_estimates.csv","text/csv")
                    st.caption("MAP estimates are modelled. Lower/upper bounds are shown only where the source provides genuine uncertainty bounds; treatment effectiveness and IRS coverage are point estimates.")
        except Exception as exc:
            st.error(f"MAP services could not be loaded: {exc}")
    st.markdown("**Source and attribution:** Malaria Atlas Project, selected dataset and release. Reuse MAP maps under CC BY 3.0 with the dataset-specific citation and attribution. Third-party source data retains its own licence and citation.")


elif nav == "Exploratory Forecasts":
    st.subheader("Explore possible future trajectories")
    st.warning("Statistical extrapolations only—not outbreak predictions, operational alerts or clinical advice. Weather, vector ecology, interventions and reporting changes are not modelled.")
    if not codes: st.info("No time series available.")
    else:
        code=st.selectbox("Indicator",codes,format_func=label,key="forecast_code")
        candidates=sorted(raw[raw.indicator_code==code].iso3.unique())
        iso=st.selectbox("Country",candidates,format_func=lambda x:f"{country_names.get(x,x)} ({x})")
        horizon=st.slider("Extrapolation horizon",1,5,3)
        if st.button("Run exploratory trend",type="primary"):
            try:
                fc=forecast_linear(raw,code,iso,horizon)
                hist=raw[(raw.indicator_code==code)&(raw.iso3==iso)&raw.value.notna()][["year","value"]].copy()
                hist["series"]="Historical"; future=fc[["year","forecast"]].rename(columns={"forecast":"value"}); future["series"]="Linear extrapolation"
                fig=px.line(pd.concat([hist,future]),x="year",y="value",color="series",markers=True,title=f"{country_names.get(iso,iso)} · {label(code)}")
                st.plotly_chart(fig,use_container_width=True); st.metric("In-sample RMSE",f"{fc.rmse_in_sample.iloc[0]:,.3g}")
                st.dataframe(fc,use_container_width=True,hide_index=True)
            except Exception as exc: st.error(str(exc))

elif nav == "AI Malaria Analyst":
    st.subheader("Model-free Malaria Analyst")
    st.caption("Calculates answers from loaded data. It does not invent unavailable facts or use a generative model.")
    if "ami_messages" not in st.session_state: st.session_state.ami_messages=[]
    for msg in st.session_state.ami_messages:
        with st.chat_message(msg["role"]): st.markdown(msg["content"])
    prompt=st.chat_input("Ask about incidence, cases, deaths, a country or a trend…")
    if prompt:
        st.session_state.ami_messages.append({"role":"user","content":prompt})
        st.session_state.ami_messages.append({"role":"assistant","content":answer_data_question(raw,prompt,country_names)})
        st.rerun()
    if st.button("Clear conversation"): st.session_state.ami_messages=[]; st.rerun()

elif nav == "Reports & Downloads":
    st.subheader("Reports and data exports")
    if raw.empty:
        st.info("No observations available to export.")
    else:
        st.markdown("#### Country intelligence report")
        st.caption("Generate a source-aware PDF from the currently loaded observations. The report includes indicator summaries, historical trend charts, source coverage and interpretation safeguards.")
        report_countries = sorted(raw["iso3"].dropna().astype(str).str.upper().unique())
        default_report_iso = "SOM" if "SOM" in report_countries else report_countries[0]
        report_iso = st.selectbox(
            "Report country", report_countries,
            index=report_countries.index(default_report_iso),
            format_func=lambda x: f"{country_names.get(x, x)} ({x})",
            key="country_report_iso",
        )
        country_years = pd.to_numeric(raw.loc[raw["iso3"].astype(str).str.upper() == report_iso, "year"], errors="coerce").dropna()
        if country_years.empty:
            st.warning("No usable reference years are available for this country.")
        else:
            report_min, report_max = int(country_years.min()), int(country_years.max())
            suggested_start = max(report_min, min(int(year_range[0]), report_max))
            suggested_end = max(suggested_start, min(int(year_range[1]), report_max))
            report_period = st.slider(
                "Report reference period", report_min, report_max,
                (suggested_start, suggested_end), key="country_report_period",
            ) if report_min < report_max else (report_min, report_max)
            report_key = (report_iso, report_period[0], report_period[1])
            if st.button("Generate country PDF report", type="primary", key="generate_country_report"):
                try:
                    with st.spinner("Building country report and trend charts…"):
                        country_data = raw[
                            raw["iso3"].astype(str).str.upper().eq(report_iso)
                            & pd.to_numeric(raw["year"], errors="coerce").between(report_period[0], report_period[1])
                        ].copy()
                        pdf = build_country_report_pdf(
                            country_data, report_iso, country_names.get(report_iso, report_iso),
                            report_period[0], report_period[1],
                        )
                        st.session_state["country_report_pdf"] = pdf
                        st.session_state["country_report_key"] = report_key
                    st.success("Country report generated.")
                except Exception as exc:
                    st.session_state.pop("country_report_pdf", None)
                    st.session_state.pop("country_report_key", None)
                    st.error(f"Country report could not be generated: {exc}")
            if st.session_state.get("country_report_key") == report_key and st.session_state.get("country_report_pdf"):
                st.download_button(
                    "Download country intelligence report · PDF",
                    st.session_state["country_report_pdf"],
                    f"{report_iso.lower()}_malaria_intelligence_{report_period[0]}_{report_period[1]}.pdf",
                    "application/pdf", use_container_width=True,
                )
        st.divider()
        st.markdown("#### Africa-wide annual intelligence report")
        st.caption("Compare country coverage and annual regional patterns across selected indicators. Regional medians are unweighted and are not continental totals or population-weighted rates.")
        africa_indicator_options = sorted(raw["indicator_code"].dropna().astype(str).unique())
        default_africa_indicators = [
            code for code in ["SH.MLR.INCD.P3", "SH.STA.MALR", "OWID:estimated-number-of-malaria-cases", "OWID:number-of-deaths-from-malaria-ghe"]
            if code in africa_indicator_options
        ][:4]
        africa_indicators = st.multiselect(
            "Continental report indicators",
            africa_indicator_options,
            default=default_africa_indicators,
            format_func=label,
            key="africa_report_indicators",
        )
        if len(africa_indicators) > 8:
            st.warning("Select no more than eight indicators for one report.")
        africa_years = pd.to_numeric(raw["year"], errors="coerce").dropna()
        if africa_years.empty:
            st.warning("No usable reference years are available for the continental report.")
        else:
            africa_min, africa_max = int(africa_years.min()), int(africa_years.max())
            africa_start = max(africa_min, min(int(year_range[0]), africa_max))
            africa_end = max(africa_start, min(int(year_range[1]), africa_max))
            africa_period = st.slider(
                "Continental report reference period", africa_min, africa_max,
                (africa_start, africa_end), key="africa_report_period",
            ) if africa_min < africa_max else (africa_min, africa_max)
            africa_report_key = (tuple(africa_indicators), africa_period[0], africa_period[1])
            if st.button("Generate Africa-wide PDF report", type="primary", key="generate_africa_report"):
                try:
                    with st.spinner("Building continental comparisons and annual summaries…"):
                        pdf = build_africa_report_pdf(
                            raw, africa_period[0], africa_period[1], africa_indicators,
                            indicator_labels={code: label(code) for code in africa_indicators},
                        )
                        st.session_state["africa_report_pdf"] = pdf
                        st.session_state["africa_report_key"] = africa_report_key
                    st.success("Africa-wide report generated.")
                except Exception as exc:
                    st.session_state.pop("africa_report_pdf", None)
                    st.session_state.pop("africa_report_key", None)
                    st.error(f"Africa-wide report could not be generated: {exc}")
            if st.session_state.get("africa_report_key") == africa_report_key and st.session_state.get("africa_report_pdf"):
                st.download_button(
                    "Download Africa-wide intelligence report · PDF",
                    st.session_state["africa_report_pdf"],
                    f"africa_malaria_intelligence_{africa_period[0]}_{africa_period[1]}.pdf",
                    "application/pdf", use_container_width=True, key="download_africa_report",
                )
        st.divider()
        st.markdown("#### Dataset exports")
        export=filter_observations(raw,countries=selected_iso or None,start_year=year_range[0],end_year=year_range[1])
        st.metric("Rows in current export",f"{len(export):,}")
        st.dataframe(export.head(1000),use_container_width=True,hide_index=True)
        st.download_button("Download filtered data · CSV",export.to_csv(index=False).encode("utf-8"),"africa_malaria_observations.csv","text/csv",use_container_width=True)
        try: st.download_button("Download filtered data · Excel",excel_bytes(export),"africa_malaria_observations.xlsx","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",use_container_width=True)
        except Exception as exc: st.warning(f"Excel export unavailable: {exc}")
        summary=export.groupby(["indicator_code","source"],dropna=False).agg(observations=("value","count"),countries=("iso3","nunique"),first_year=("year","min"),last_year=("year","max")).reset_index()
        st.markdown("#### Export summary"); st.dataframe(summary,use_container_width=True,hide_index=True)

elif nav == "Data Quality & Sources":
    st.subheader("Data quality, coverage and source freshness")
    st.caption("Quality indicators describe the records currently loaded. Missingness is calculated within received rows; absent country-year rows are not assumed to be zero or confirmed missing.")
    if raw.empty:
        st.info("No observations are available for quality assessment.")
    else:
        quality_tables = build_data_quality_tables(raw)
        overall = quality_tables["overall"].iloc[0]
        qa,qb,qc,qd,qe = st.columns(5)
        qa.metric("Rows received", f"{int(overall['rows_received']):,}")
        qb.metric("Non-missing values", f"{int(overall['non_missing_values']):,}")
        qc.metric("Missing values", f"{int(overall['missing_values']):,}", f"{overall['missing_pct']}% of received rows")
        qd.metric("Zero values", f"{int(overall['zero_values']):,}", help="Zero is flagged for review, not automatically treated as an error.")
        qe.metric("Latest observation", str(overall["latest_observation_year"]))
        st.markdown("#### Indicator-level coverage and observation recency")
        indicator_table = quality_tables["indicators"].rename(columns={
            "indicator_code":"Indicator", "rows_received":"Rows received",
            "non_missing_values":"Non-missing", "missing_values":"Missing",
            "missing_pct":"Missing (%)", "zero_values":"Zero values",
            "countries":"Countries with values", "first_observation_year":"First year",
            "latest_observation_year":"Latest year", "years_behind_current":"Years since latest observation",
        })
        st.dataframe(indicator_table, use_container_width=True, hide_index=True)
        st.download_button("Download indicator quality · CSV", quality_tables["indicators"].to_csv(index=False).encode("utf-8"), "malaria_indicator_quality.csv", "text/csv", key="download_indicator_quality")
        st.markdown("#### Country × indicator coverage matrix")
        st.caption("Cell values are counts of non-missing observations. A zero means no non-missing row was found for that country-indicator pair in the loaded data; it does not mean zero malaria burden.")
        if not quality_tables["coverage"].empty:
            st.dataframe(quality_tables["coverage"], use_container_width=True, hide_index=True)
            st.download_button("Download coverage matrix · CSV", quality_tables["coverage"].to_csv(index=False).encode("utf-8"), "malaria_country_indicator_coverage.csv", "text/csv", key="download_coverage_matrix")
        else:
            st.info("No non-missing country-indicator observations are available for the coverage matrix.")
        st.markdown("#### Source-level observation recency and missingness")
        st.caption("Years since latest observation measures the age of the newest data point, not when the provider last updated its catalogue or API. Connector status reflects the latest fetch attempt; provider publication dates are shown only when supplied by the source.")
        source_table = quality_tables["sources"].rename(columns={
            "source":"Source", "rows_received":"Rows received",
            "non_missing_values":"Non-missing", "missing_values":"Missing",
            "missing_pct":"Missing (%)", "zero_values":"Zero values",
            "countries":"Countries with values", "first_observation_year":"First year",
            "latest_observation_year":"Latest year", "years_behind_current":"Years behind current calendar year",
        })
        st.dataframe(source_table, use_container_width=True, hide_index=True)
        st.download_button("Download source quality · CSV", quality_tables["sources"].to_csv(index=False).encode("utf-8"), "malaria_source_quality.csv", "text/csv", key="download_source_quality")
    st.markdown("#### Validation and cleaning summary")
    a,b,c,d,e=st.columns(5)
    a.metric("Rows after validation",f"{quality['rows']:,}")
    b.metric("Missing values",f"{quality['missing_values']:,}")
    c.metric("Invalid rows removed",f"{quality['invalid_rows_removed']:,}")
    d.metric("Duplicate keys removed",f"{quality['duplicate_keys_removed']:,}")
    e.metric("Conflicting keys excluded",f"{quality['conflicting_keys_excluded']:,}",help=f"{quality['conflicting_rows_excluded']:,} rows excluded because the same source reported different values for the same country, year and indicator.")
    st.markdown("#### Connector status")
    if statuses: st.dataframe(pd.DataFrame(statuses),use_container_width=True,hide_index=True)
    else: st.info("No connector status returned.")
    st.markdown("#### Malaria Atlas Project release metadata")
    try:
        map_status = map_releases()
        if map_status:
            latest_map = map_status[0]
            st.write(f"Latest advertised MAP release: **{latest_map['version']}** · data through **{latest_map['data_end_year']}** · provisional: **{latest_map['provisional']}** · admin boundary: **{latest_map['admin_version'] or 'not specified'}**")
            st.dataframe(pd.DataFrame([{"release":r["version"],"data_end_year":r["data_end_year"],"provisional":r["provisional"],"admin_version":r["admin_version"]} for r in map_status]),use_container_width=True,hide_index=True)
        else:
            st.info("MAP did not return release metadata.")
    except Exception as exc:
        st.warning(f"MAP release metadata unavailable: {exc}")
    st.markdown("#### Open source catalogue")
    for name,url in SOURCE_LINKS.items(): st.markdown(f"- [{name}]({url})")
    st.markdown("#### WHO GHO malaria indicator discovery")
    if st.button("Discover WHO malaria indicators"):
        try:
            st.session_state.who_catalogue = who_catalogue()
        except DataSourceError as exc: st.error(f"WHO GHO unavailable: {exc}")
    catalogue = st.session_state.get("who_catalogue", [])
    if catalogue:
        st.dataframe(pd.DataFrame(catalogue),use_container_width=True,hide_index=True)
        chosen = st.selectbox("WHO GHO indicator to retrieve", catalogue, format_func=lambda x: f"{x['name']} ({x['code']})", key="who_indicator_choice")
        if st.button("Fetch selected WHO indicator observations"):
            try:
                fetched_rows = fetch_who_gho_indicator(chosen["code"])
                who_rows = prepare_who_observations(fetched_rows, country_names)
                if not who_rows:
                    st.session_state.who_rows = [
                        row for row in st.session_state.get("who_rows", [])
                        if row.get("indicator_code") != chosen["code"]
                    ]
                    st.warning(
                        f"WHO returned {len(fetched_rows):,} rows, but none matched the "
                        "African country catalogue with a valid whole-number reference year. "
                        "No observations were added for this indicator."
                    )
                else:
                    existing = [
                        row for row in st.session_state.get("who_rows", [])
                        if row.get("indicator_code") != chosen["code"]
                    ]
                    st.session_state.who_rows = existing + who_rows
                    numeric_count = sum(row.get("value") is not None for row in who_rows)
                    country_count = len({row["iso3"] for row in who_rows})
                    year_min = min(row["year"] for row in who_rows)
                    year_max = max(row["year"] for row in who_rows)
                    st.session_state.who_indicator_label = f"{chosen['name']} ({chosen['code']})"
                    st.success(
                        f"Added {len(who_rows):,} WHO observations for {country_count} African "
                        f"countries ({year_min}–{year_max}); {numeric_count:,} have numeric values."
                    )
                    st.caption(
                        "This selected WHO indicator is now included in the active dataset. "
                        "Fetching it again replaces its previous WHO rows rather than duplicating them."
                    )
            except Exception as exc: st.error(f"WHO indicator retrieval failed: {exc}")
    st.markdown("#### Interpretation safeguards")
    st.markdown("- Modelled estimates, reported counts and contextual health indicators are not interchangeable.\n- Latest years may differ across countries.\n- Missing values are not zero.\n- Country-level statistics do not establish subnational outbreak conditions.\n- This is a research and programme-intelligence tool, not a diagnostic or treatment system.")
    st.caption(f"Rendered {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. Cache duration varies by connector; observation reference years do not indicate provider update timestamps.")

st.divider()
st.caption("Africa Malaria Intelligence · Open-data research and programme intelligence · Modelled estimates and reported observations are labelled separately · Not a real-time case surveillance system.")