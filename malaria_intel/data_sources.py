"""Open-data connectors. No credentials or paid API keys are required."""
from __future__ import annotations
import time
import xml.etree.ElementTree as ET
from io import StringIO
from typing import Any
from urllib.parse import urljoin, urlsplit
import pandas as pd
import requests
from .config import INDICATORS, OWID_DATASETS, REQUEST_TIMEOUT, USER_AGENT

WB_BASE = "https://api.worldbank.org/v2"
WHO_GHO_BASE = "https://ghoapi.azureedge.net/api"

class DataSourceError(RuntimeError):
    """Raised when a public source cannot provide a usable response."""


def _get_json(url: str, params: dict[str, Any] | None = None) -> Any:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    last_error = None
    for attempt in range(3):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
    raise DataSourceError(f"Unable to retrieve public data: {last_error}")



def _get_map_json(url: str, params: dict[str, Any] | None = None) -> Any:
    """Fetch MAP JSON while retaining bounded upstream HTTP diagnostics."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    last_error = None
    for attempt in range(3):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as exc:
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", None)
            body = " ".join(str(getattr(response, "text", "") or "").split())[:800]
            detail = f"HTTP {status}" if status is not None else str(exc)
            if body:
                detail = f"{detail}: {body}"
            last_error = detail
        except (requests.RequestException, ValueError) as exc:
            last_error = str(exc)
        if attempt < 2:
            time.sleep(0.6 * (attempt + 1))
    raise DataSourceError(f"Unable to retrieve MAP Trends data: {last_error}")



def _get_odata_rows(url: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Read WHO OData pages safely; reject malformed, off-host, or truncated results."""
    expected_host = urlsplit(WHO_GHO_BASE).hostname
    initial = urlsplit(url)
    try:
        initial_port = initial.port
    except ValueError as exc:
        raise DataSourceError("WHO OData request has an invalid API port.") from exc
    if (
        initial.scheme != "https"
        or initial.hostname != expected_host
        or initial_port not in (None, 443)
        or initial.username
        or initial.password
    ):
        raise DataSourceError("WHO OData request must use the official HTTPS API host and port.")

    def read_page(payload: Any) -> tuple[list[dict[str, Any]], str | None]:
        if not isinstance(payload, dict):
            raise DataSourceError("WHO OData returned an unexpected response schema.")
        values = payload.get("value")
        if not isinstance(values, list) or any(not isinstance(item, dict) for item in values):
            raise DataSourceError("WHO OData response is missing a valid records list.")
        next_link = payload.get("@odata.nextLink") or payload.get("odata.nextLink")
        if next_link is not None and not isinstance(next_link, str):
            raise DataSourceError("WHO OData returned an invalid pagination link.")
        return values, next_link

    payload = _get_json(url, params)
    page_rows, next_link = read_page(payload)
    output = list(page_rows)
    current_url = url
    pages_read = 1
    max_pages = 100

    while next_link:
        if pages_read >= max_pages:
            raise DataSourceError(
                f"WHO OData pagination exceeded the {max_pages}-page safety limit; results may be incomplete."
            )
        next_url = urljoin(current_url, next_link)
        parsed = urlsplit(next_url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != expected_host
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
        ):
            raise DataSourceError("WHO OData supplied a pagination link outside the official HTTPS API host.")
        payload = _get_json(next_url)
        page_rows, next_link = read_page(payload)
        output.extend(page_rows)
        current_url = next_url
        pages_read += 1

    return output


# ISO3 codes for the 54 sovereign African countries. Use geography rather than
# exact World Bank region labels, which can change or classify North Africa
# under a separate regional grouping.
AFRICAN_COUNTRY_ISO3 = frozenset({
    "AGO", "BEN", "BWA", "BFA", "BDI", "CPV", "CMR", "CAF", "TCD",
    "COM", "COD", "COG", "CIV", "DJI", "EGY", "GNQ", "ERI", "SWZ",
    "ETH", "GAB", "GMB", "GHA", "GIN", "GNB", "KEN", "LSO", "LBR",
    "LBY", "MDG", "MWI", "MLI", "MRT", "MUS", "MAR", "MOZ", "NAM",
    "NER", "NGA", "RWA", "STP", "SEN", "SYC", "SLE", "SOM", "ZAF",
    "SSD", "SDN", "TZA", "TGO", "TUN", "UGA", "ZMB", "ZWE", "DZA",
})


def fetch_african_countries() -> list[dict[str, str]]:
    """Return World Bank metadata for the 54 sovereign African countries."""
    payload = _get_json(f"{WB_BASE}/country", {"format": "json", "per_page": 400})
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
        raise DataSourceError("World Bank country metadata returned an unexpected format.")
    countries = []
    for row in payload[1]:
        iso3 = str(row.get("id") or "").upper()
        iso2 = row.get("iso2Code")
        if iso3 in AFRICAN_COUNTRY_ISO3 and iso2 and iso2 != "ZH":
            countries.append({
                "iso3": iso3,
                "iso2": iso2,
                "name": row.get("name", iso3),
                "region": (row.get("region") or {}).get("value", ""),
            })
    return sorted(countries, key=lambda item: item["name"])


def fetch_world_bank_indicator(code: str, start_year: int = 1960, end_year: int | None = None) -> list[dict[str, Any]]:
    """Fetch an indicator for all countries; null observations are retained as missing."""
    if end_year is None:
        from datetime import datetime, timezone
        end_year = datetime.now(timezone.utc).year
    if not code or not code.replace(".", "").replace("_", "").isalnum():
        raise ValueError("Invalid World Bank indicator code.")
    page = 1
    rows: list[dict[str, Any]] = []
    while True:
        payload = _get_json(
            f"{WB_BASE}/country/all/indicator/{code}",
            {"format": "json", "per_page": 20000, "page": page, "date": f"{start_year}:{end_year}"},
        )
        if not isinstance(payload, list) or len(payload) < 2:
            raise DataSourceError(f"World Bank returned an unexpected response for {code}.")
        metadata, observations = payload[0], payload[1]
        for item in observations or []:
            country = item.get("country") or {}
            iso3 = (item.get("countryiso3code") or "").strip()
            value = item.get("value")
            if iso3 and item.get("date"):
                rows.append({
                    "iso3": iso3,
                    "country": country.get("value", iso3),
                    "year": int(item["date"]),
                    "indicator_code": code,
                    "value": float(value) if value is not None else None,
                    "source": "World Bank",
                    "source_url": f"https://data.worldbank.org/indicator/{code}",
                    "last_updated": item.get("obs_status") or None,
                })
        if not metadata or page >= int(metadata.get("pages", 1)):
            break
        page += 1
    return rows


def discover_who_malaria_indicators() -> list[dict[str, str]]:
    """Discover malaria-related indicator codes from the WHO GHO OData catalogue."""
    # GHO is OData and returns JSON by default. Some Azure API front doors reject
    # the explicit $format=json parameter and oversized $top values. Follow the
    # server-provided @odata.nextLink rather than requesting thousands at once.
    values = _get_odata_rows(f"{WHO_GHO_BASE}/Indicator", {"$top": 1000})
    matches = []
    for item in values:
        name = str(item.get("IndicatorName") or "")
        code = str(item.get("IndicatorCode") or "")
        if code and "malaria" in name.lower():
            matches.append({"code": code, "name": name, "source": "WHO Global Health Observatory"})
    return sorted(matches, key=lambda item: item["name"])


def fetch_who_gho_indicator(code: str) -> list[dict[str, Any]]:
    """Fetch a selected WHO GHO indicator code; source fields are preserved."""
    if not code or not code.replace("_", "").isalnum():
        raise ValueError("Invalid WHO GHO indicator code.")
    # Use OData default JSON and bounded pages, matching the discovery endpoint.
    # _get_odata_rows follows the server-provided @odata.nextLink.
    values = _get_odata_rows(f"{WHO_GHO_BASE}/{code}", {"$top": 1000})
    output = []
    for item in values:
        year = item.get("TimeDim")
        country = item.get("SpatialDim")
        value = item.get("NumericValue")
        if year and country:
            try:
                output.append({
                    "iso3": str(country), "country": str(country), "year": int(year),
                    "indicator_code": code, "value": float(value) if value is not None else None,
                    "source": "WHO Global Health Observatory",
                    "source_url": f"https://www.who.int/data/gho/data/indicators/indicator-details/GHO/{code}",
                    "last_updated": item.get("TimeDimensionValue"),
                })
            except (TypeError, ValueError):
                continue
    return output


def fetch_indicator_bundle(start_year: int = 1960, end_year: int | None = None, codes: list[str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Fetch available catalogue indicators independently; failures are reported, not hidden."""
    if end_year is None:
        from datetime import datetime, timezone
        end_year = datetime.now(timezone.utc).year
    selected = codes or [item.code for item in INDICATORS]
    all_rows: list[dict[str, Any]] = []
    statuses: list[dict[str, str]] = []
    for code in selected:
        try:
            rows = fetch_world_bank_indicator(code, start_year, end_year)
            all_rows.extend(rows)
            valid = sum(row["value"] is not None for row in rows)
            statuses.append({"code": code, "status": "loaded" if valid else "no observations", "records": str(len(rows)), "non_missing": str(valid), "source": "World Bank"})
        except Exception as exc:
            statuses.append({"code": code, "status": "unavailable", "records": "0", "non_missing": "0", "source": f"World Bank: {exc}"})
    return all_rows, statuses


def fetch_owid_grapher(slug: str, start_year: int = 1960, end_year: int | None = None) -> list[dict[str, Any]]:
    """Fetch a documented Our World in Data Grapher CSV and normalize country rows."""
    if end_year is None:
        from datetime import datetime, timezone
        end_year = datetime.now(timezone.utc).year
    if slug not in OWID_DATASETS:
        raise ValueError("The requested Our World in Data series is not in the approved catalogue.")
    url = f"https://ourworldindata.org/grapher/{slug}.csv?v=1&csvType=full&useColumnShortNames=false"
    try:
        response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        frame = pd.read_csv(StringIO(response.text))
    except Exception as exc:
        raise DataSourceError(f"Our World in Data series {slug} could not be retrieved: {exc}") from exc
    required = {"Entity", "Code", "Year"}
    if not required.issubset(frame.columns):
        raise DataSourceError(f"Unexpected Our World in Data CSV schema for {slug}.")
    value_columns = [column for column in frame.columns if column not in required]
    if len(value_columns) != 1:
        raise DataSourceError(f"Expected one value column in Our World in Data series {slug}.")
    value_column = value_columns[0]
    frame["Year"] = pd.to_numeric(frame["Year"], errors="coerce")
    frame[value_column] = pd.to_numeric(frame[value_column], errors="coerce")
    frame = frame[(frame["Year"] >= start_year) & (frame["Year"] <= end_year)]
    output = []
    for item in frame.to_dict(orient="records"):
        iso3 = str(item.get("Code") or "").strip()
        if len(iso3) != 3 or iso3.lower() == "nan":
            continue
        output.append({
            "iso3": iso3.upper(), "country": str(item.get("Entity") or iso3),
            "year": int(item["Year"]), "indicator_code": f"OWID:{slug}",
            "value": float(item[value_column]) if pd.notna(item[value_column]) else None,
            "source": "Our World in Data (original source noted in dataset metadata)",
            "source_url": url, "last_updated": None,
        })
    return output


def fetch_owid_bundle(start_year: int = 1960, end_year: int | None = None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Fetch each approved OWID malaria series independently and report connector status."""
    if end_year is None:
        from datetime import datetime, timezone
        end_year = datetime.now(timezone.utc).year
    rows: list[dict[str, Any]] = []
    statuses: list[dict[str, str]] = []
    for slug in OWID_DATASETS:
        try:
            current = fetch_owid_grapher(slug, start_year, end_year)
            rows.extend(current)
            statuses.append({"code": f"OWID:{slug}", "status": "loaded" if current else "no observations", "records": str(len(current)), "non_missing": str(sum(r["value"] is not None for r in current)), "source": "Our World in Data"})
        except Exception as exc:
            statuses.append({"code": f"OWID:{slug}", "status": "unavailable", "records": "0", "non_missing": "0", "source": f"Our World in Data: {exc}"})
    return rows, statuses


# Malaria Atlas Project public Trends API. Metric path tokens are case-sensitive.
MAP_BASE = "https://data.malariaatlas.org/map-platform-app-backend/api/v1"
MAP_METRICS = {
    "Pf_incidence-count": {"name": "P. falciparum clinical cases", "group": "Burden", "unit": "estimated cases", "availability_key": "pfIncidenceRate"},
    "Pf_incidence-rate": {"name": "P. falciparum clinical incidence", "group": "Burden", "unit": "cases per 1,000 population per year", "availability_key": "pfIncidenceRate"},
    "Pf_PR-rate": {"name": "P. falciparum parasite prevalence (PfPR2-10)", "group": "Burden", "unit": "proportion", "availability_key": "pfpr"},
    "Pf_mortality-count": {"name": "P. falciparum deaths", "group": "Burden", "unit": "estimated deaths", "availability_key": "pfMortalityRate"},
    "Pf_mortality-rate": {"name": "P. falciparum mortality rate", "group": "Burden", "unit": "deaths per 100,000 population per year", "availability_key": "pfMortalityRate"},
    "Pv_incidence-count": {"name": "P. vivax clinical cases", "group": "Burden", "unit": "estimated cases", "availability_key": "pvIncidenceRate"},
    "Pv_incidence-rate": {"name": "P. vivax clinical incidence", "group": "Burden", "unit": "cases per 1,000 population per year", "availability_key": "pvIncidenceRate"},
    "Pv_PR-rate": {"name": "P. vivax parasite prevalence", "group": "Burden", "unit": "proportion", "availability_key": "pvpr"},
    "Antimalarial_EFT-rate": {"name": "Effective antimalarial treatment", "group": "Interventions", "unit": "proportion", "availability_key": "effectiveTreatment"},
    "IRS_coverage-rate": {"name": "Indoor residual spraying coverage", "group": "Interventions", "unit": "proportion", "availability_key": "irsCoverage"},
    "ITN_use-rate": {"name": "Population sleeping under insecticide-treated nets", "group": "Interventions", "unit": "proportion", "availability_key": "itnUse"},
    "ITN_access-rate": {"name": "Population with access to insecticide-treated nets", "group": "Interventions", "unit": "proportion", "availability_key": "itnAccess"},
    "ITN_use_rate-rate": {"name": "ITN use among people with household access", "group": "Interventions", "unit": "proportion", "availability_key": "itnUseRate"},
}


def fetch_map_releases() -> list[dict[str, Any]]:
    """Fetch MAP release metadata; callers must choose an explicit release."""
    payload = _get_json(f"{MAP_BASE}/trends/metadata")
    if not isinstance(payload, list):
        raise DataSourceError("MAP release metadata returned an unexpected schema.")
    releases = []
    for item in payload:
        if not isinstance(item, dict) or not item.get("version"):
            continue
        version = item["version"]
        if not isinstance(version, (str, int)) or isinstance(version, bool) or not str(version).strip():
            raise DataSourceError("MAP release metadata contains an invalid release version.")
        raw_end_year = item.get("dataEndYear")
        if raw_end_year in (None, ""):
            data_end_year = 0
        elif isinstance(raw_end_year, int) and not isinstance(raw_end_year, bool):
            data_end_year = raw_end_year
        elif isinstance(raw_end_year, str) and raw_end_year.isdigit():
            data_end_year = int(raw_end_year)
        else:
            raise DataSourceError(f"MAP release {version} has an invalid data end year.")
        if data_end_year and not 1900 <= data_end_year <= 2100:
            raise DataSourceError(f"MAP release {version} has an out-of-range data end year.")
        provisional = item.get("provisional", False)
        if not isinstance(provisional, bool):
            raise DataSourceError(f"MAP release {version} has an invalid provisional flag.")
        geo_refs = item.get("geoServerRefs")
        if geo_refs is None:
            geo_refs = {}
        if not isinstance(geo_refs, dict):
            raise DataSourceError(f"MAP release {version} has invalid GeoServer references.")
        admin_version = geo_refs.get("mapAdminVersion", "")
        if not isinstance(admin_version, str):
            raise DataSourceError(f"MAP release {version} has an invalid administrative boundary version.")
        releases.append({
            "version": str(version),
            "data_end_year": data_end_year,
            "provisional": provisional,
            "admin_version": admin_version,
            "geo_server_refs": geo_refs,
        })
    return releases


def _map_admin1_feature_detail(feature: dict[str, Any], target_iso3: str) -> dict[str, Any]:
    """Inspect MAP feature attributes and polygon structure without claiming coverage."""
    import json
    import math

    props = feature.get("properties")
    if not isinstance(props, dict):
        props = {}
    aliases = {
        "iso3": ("iso", "iso3", "ISO3", "ISO"),
        "unit_id": ("id_1", "id", "ID", "admin1_id", "admin1Id", "gaul_code"),
        "unit_name": ("name_1", "name", "NAME_1", "admin1_name", "admin1Name"),
        "admin_level": ("admn_level", "admin_level", "level"),
    }
    selected = {
        key: next((props.get(alias) for alias in keys if props.get(alias) not in (None, "")), None)
        for key, keys in aliases.items()
    }
    iso3 = str(selected["iso3"] or "").strip().upper()
    unit_id = selected["unit_id"]
    name = selected["unit_name"]
    level = selected["admin_level"]
    # MAP may return a country-matched placeholder in an admin-1 layer.
    # Such a row is not an administrative unit even when admn_level is 1.
    placeholder_names = {"administrative unit not available", "not available", "unknown", "n/a", "na", "none"}
    normalized_name = str(name).strip().casefold() if name is not None else ""
    placeholder_name = normalized_name in placeholder_names
    try:
        identifier_is_zero = unit_id is not None and float(unit_id) == 0
    except (TypeError, ValueError):
        identifier_is_zero = False
    admin1_identity_usable = (
        level in (1, "1") and unit_id not in (None, "") and not identifier_is_zero
        and name not in (None, "") and not placeholder_name
    )
    geometry = feature.get("geometry")
    geometry_type = geometry.get("type") if isinstance(geometry, dict) else None
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None

    positions = []
    def collect_positions(value):
        if isinstance(value, (list, tuple)):
            if len(value) >= 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value[:2]):
                positions.append(value)
                return
            for child in value:
                collect_positions(child)
    collect_positions(coordinates)

    finite_positions = [
        point for point in positions
        if all(math.isfinite(float(v)) for v in point[:2])
    ]
    coordinate_values_valid = len(finite_positions) == len(positions) and bool(positions)
    coordinates_in_wgs84_range = bool(finite_positions) and all(
        -180 <= float(point[0]) <= 180 and -90 <= float(point[1]) <= 90
        for point in finite_positions
    )
    polygon_rings = []
    def collect_rings(value, depth=0):
        if not isinstance(value, (list, tuple)):
            return
        if value and all(
            isinstance(point, (list, tuple)) and len(point) >= 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in point[:2])
            for point in value
        ):
            polygon_rings.append(value)
            return
        for child in value:
            collect_rings(child, depth + 1)
    if geometry_type in ("Polygon", "MultiPolygon"):
        collect_rings(coordinates)

    ring_checks = []
    for ring in polygon_rings:
        distinct = {(float(p[0]), float(p[1])) for p in ring if len(p) >= 2}
        closed = len(ring) >= 4 and list(ring[0][:2]) == list(ring[-1][:2])
        ring_checks.append({"closed": closed, "minimum_positions": len(ring) >= 4, "distinct_vertices": len(distinct) >= 3})
    polygon_structure_valid = bool(ring_checks) and all(
        item["closed"] and item["minimum_positions"] and item["distinct_vertices"] for item in ring_checks
    )
    issues = []
    if iso3 != target_iso3:
        issues.append("ISO3 does not match requested country or is missing")
    if unit_id is None or unit_id == "":
        issues.append("missing administrative identifier")
    elif identifier_is_zero:
        issues.append("placeholder administrative identifier (zero)")
    if name is None or name == "":
        issues.append("missing administrative name")
    elif placeholder_name:
        issues.append("placeholder administrative name")
    if level not in (None, "", 1, "1"):
        issues.append("feature is not identified as admin-1")
    if geometry_type not in ("Polygon", "MultiPolygon"):
        issues.append("missing or non-polygon geometry")
    if not coordinate_values_valid:
        issues.append("coordinates missing, malformed, or non-finite")
    if coordinate_values_valid and not coordinates_in_wgs84_range:
        issues.append("coordinates fall outside longitude/latitude ranges")
    if geometry_type in ("Polygon", "MultiPolygon") and not polygon_structure_valid:
        issues.append("polygon rings are not demonstrably closed with at least four positions and three distinct vertices")

    # Retain actual source properties in a compact, inspectable representation.
    safe_properties = {}
    for key, value in props.items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            safe_properties[str(key)] = value
        else:
            safe_properties[str(key)] = str(value)[:240]
    properties_preview = json.dumps(safe_properties, ensure_ascii=False, sort_keys=True)[:3000]
    bbox = None
    if finite_positions:
        bbox = [
            min(float(point[0]) for point in finite_positions),
            min(float(point[1]) for point in finite_positions),
            max(float(point[0]) for point in finite_positions),
            max(float(point[1]) for point in finite_positions),
        ]
    return {
        "iso3": iso3 or None,
        "unit_id": str(unit_id) if unit_id is not None else None,
        "unit_name": str(name) if name is not None else None,
        "admin_level": str(level) if level is not None else None,
        "admin_level_verified": level in (1, "1"),
        "admin1_identity_usable": admin1_identity_usable,
        "identity_classification": (
            "usable admin-1 identity" if admin1_identity_usable else
            "country-matched placeholder; not a usable admin-1 unit"
            if placeholder_name or identifier_is_zero else
            "admin-1 identity incomplete or unverified"
        ),
        "admin_level_note": None if level in (1, "1") else (
            "admin-level property not supplied; WFS feature type is admin-1"
            if level in (None, "") else "admin-level property is not admin-1"
        ),
        "source_property_keys": ", ".join(sorted(str(key) for key in props)),
        "source_properties_preview": properties_preview,
        "geometry_type": geometry_type,
        "geometry_present": bool(coordinates),
        "coordinate_positions": len(positions),
        "finite_coordinates": coordinate_values_valid,
        "coordinates_in_lon_lat_range": coordinates_in_wgs84_range,
        "polygon_ring_count": len(polygon_rings),
        "polygon_rings_valid": polygon_structure_valid if geometry_type in ("Polygon", "MultiPolygon") else False,
        "geometry_bbox_lon_lat": json.dumps(bbox) if bbox is not None else None,
        "valid_feature": not issues,
        "issues": "; ".join(issues) if issues else None,
    }


def fetch_map_admin1_version_coverage(country_iso3: str, current_version: str | None = None) -> dict[str, Any]:
    """Audit MAP admin-1 availability and inspect returned feature quality.

    Feature presence and basic GeoJSON validity are diagnostic only; they do
    not prove complete national coverage or compatibility with an estimates release.
    """
    if not isinstance(country_iso3, str) or len(country_iso3) != 3 or not country_iso3.isalpha():
        raise ValueError("Country must be a three-letter ISO3 code.")
    target = country_iso3.upper()
    base_url = "https://data.malariaatlas.org/geoserver/Admin_Units/ows"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/xml, application/json"}
    try:
        response = requests.get(
            base_url,
            params={"service": "WFS", "version": "2.0.0", "request": "GetCapabilities"},
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        root = ET.fromstring(response.content)
    except (requests.RequestException, ET.ParseError) as exc:
        raise DataSourceError(f"MAP admin-boundary version catalogue is unavailable: {exc}") from exc

    feature_names = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "Name" and element.text:
            name = element.text.strip()
            if name.startswith("Admin_Units:") and name.endswith("_Global_Admin_1"):
                feature_names.append(name)
    versions = sorted(
        {name.split(":", 1)[1].removesuffix("_Global_Admin_1") for name in feature_names},
        reverse=True,
    )
    if not versions:
        raise DataSourceError("MAP WFS did not advertise any admin-1 boundary versions.")

    checked = []
    for version in versions:
        type_name = f"Admin_Units:{version}_Global_Admin_1"
        page_size = 500
        max_pages = 20
        features = []
        number_matched = None
        pagination_complete = False
        pagination_note = None
        page_count = 0
        try:
            for page_index in range(max_pages):
                offset = page_index * page_size
                feature_response = requests.get(
                    base_url,
                    params={
                        "service": "WFS",
                        "version": "2.0.0",
                        "request": "GetFeature",
                        "typeNames": type_name,
                        "outputFormat": "application/json",
                        "CQL_FILTER": f"iso='{target}'",
                        "count": page_size,
                        "startIndex": offset,
                    },
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                )
                try:
                    feature_response.raise_for_status()
                except requests.HTTPError as exc:
                    # Some MAP GeoServer layers reject WFS 2.0 paging parameters.
                    # Retry once without paging, but never label an unknown-size
                    # legacy response as complete.
                    if page_index == 0 and getattr(exc.response, "status_code", None) == 400:
                        error_body = (getattr(exc.response, "text", "") or "")[:1200]
                        fallback_response = requests.get(
                            base_url,
                            params={
                                "service": "WFS",
                                "version": "2.0.0",
                                "request": "GetFeature",
                                "typeNames": type_name,
                                "outputFormat": "application/json",
                                "CQL_FILTER": f"iso='{target}'",
                            },
                            headers=headers,
                            timeout=REQUEST_TIMEOUT,
                        )
                        fallback_response.raise_for_status()
                        payload = fallback_response.json()
                        page_features = payload.get("features") if isinstance(payload, dict) else None
                        if not isinstance(page_features, list) or any(not isinstance(item, dict) for item in page_features):
                            raise ValueError("Unexpected WFS feature response schema")
                        features = page_features
                        page_count = 1
                        raw_matched = payload.get("numberMatched", payload.get("totalFeatures"))
                        try:
                            number_matched = int(raw_matched) if raw_matched not in (None, "", "unknown", "Unknown") else None
                        except (TypeError, ValueError):
                            number_matched = None
                        raw_returned = payload.get("numberReturned")
                        try:
                            number_returned = int(raw_returned) if raw_returned not in (None, "") else len(features)
                        except (TypeError, ValueError):
                            number_returned = len(features)
                        pagination_complete = (
                            number_matched is not None
                            and number_returned == number_matched
                            and len(features) == number_matched
                        )
                        pagination_note = (
                            "WFS 2.0 paging parameters were rejected (HTTP 400); "
                            "retried without paging. " + (
                                "The fallback response reports a complete result set."
                                if pagination_complete else
                                f"Fallback response may be incomplete (returned {len(features)} features; "
                                f"matched count {number_matched!r}). " + error_body
                            )
                        )
                        break
                    raise
                payload = feature_response.json()
                page_features = payload.get("features") if isinstance(payload, dict) else None
                if not isinstance(page_features, list) or any(not isinstance(item, dict) for item in page_features):
                    raise ValueError("Unexpected WFS feature response schema")
                page_count += 1
                raw_matched = payload.get("numberMatched", payload.get("totalFeatures"))
                if raw_matched not in (None, "", "unknown", "Unknown"):
                    try:
                        parsed_matched = int(raw_matched)
                    except (TypeError, ValueError):
                        parsed_matched = None
                    if parsed_matched is not None and parsed_matched >= 0:
                        if number_matched is not None and number_matched != parsed_matched:
                            pagination_note = "WFS matching-feature count changed during pagination."
                        number_matched = parsed_matched
                features.extend(page_features)
                if number_matched is not None and len(features) >= number_matched:
                    pagination_complete = True
                    break
                if not page_features:
                    pagination_complete = True
                    break
                if len(page_features) < page_size:
                    pagination_complete = True
                    break
            if not pagination_complete and not pagination_note:
                pagination_note = f"Pagination safety limit reached ({max_pages} pages); result may be incomplete."
            if number_matched is not None and len(features) < number_matched:
                pagination_complete = False
                pagination_note = pagination_note or "Fewer features were retrieved than the WFS matching-feature count."
        except (requests.RequestException, ValueError) as exc:
            response = getattr(exc, "response", None)
            error_body = (getattr(response, "text", "") or "")[:1200]
            checked.append({
                "version": version, "status": "unavailable" if isinstance(exc, requests.RequestException) else "invalid response",
                "units": None, "features_returned": len(features), "features_matched": number_matched,
                "pagination_complete": False, "pages_retrieved": page_count,
                "feature_quality": "not assessed", "feature_details": [],
                "error": f"{exc}" + (f" | WFS response: {error_body}" if error_body else ""),
            })
            continue

        details = [_map_admin1_feature_detail(item, target) for item in features]
        valid_count = sum(bool(item["valid_feature"]) for item in details)
        if not features:
            quality = "no features"
        elif valid_count == len(features):
            quality = "basic feature checks passed"
        else:
            quality = "review required"
        note_parts = []
        if len(features) == 1:
            note_parts.append("A single feature was returned; national admin-1 completeness is not established.")
        if any(item.get("admin_level_note") for item in details):
            note_parts.append("Some features do not expose an explicit admin-level property.")
        if not pagination_complete:
            note_parts.append(pagination_note or "WFS result completeness could not be established.")
        checked.append({
            "version": version,
            "status": "available" if features else "no country units",
            "units": len(features),
            "features_returned": len(features),
            "features_matched": number_matched,
            "pagination_complete": pagination_complete,
            "pages_retrieved": page_count,
            "feature_quality": quality,
            "feature_details": details,
            "coverage_note": " ".join(note_parts) or None,
            "pagination_note": pagination_note,
            "error": None,
        })

    return {
        "country_iso3": target,
        "current_version": current_version,
        "versions_advertised": len(versions),
        "versions_checked": len(checked),
        "current_version_result": next((item for item in checked if item["version"] == current_version), None),
        "historical_versions_with_units": [
            item for item in checked
            if item["status"] == "available" and item["version"] != current_version
        ],
        "results": checked,
        "warning": "Feature presence and basic geometry checks do not establish complete national coverage or compatibility with estimates from the currently selected MAP release.",
    }


def fetch_map_admin1_wfs_reconciliation(country_iso3: str, boundary_version: str, sample_limit: int = 100) -> dict[str, Any]:
    """Compare bounded WFS samples using an actually advertised MAP admin-1 feature type."""
    if not isinstance(country_iso3, str) or len(country_iso3) != 3 or not country_iso3.isalpha():
        raise ValueError("Country must be a three-letter ISO3 code.")
    if not isinstance(boundary_version, str) or not boundary_version or not all(ch.isalnum() or ch in "._-" for ch in boundary_version):
        raise ValueError("Invalid MAP administrative boundary version.")
    if not isinstance(sample_limit, int) or isinstance(sample_limit, bool) or not 1 <= sample_limit <= 250:
        raise ValueError("Sample limit must be between 1 and 250.")
    target = country_iso3.upper()
    base_url = "https://data.malariaatlas.org/geoserver/Admin_Units/ows"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/xml, application/json"}
    try:
        capabilities = requests.get(base_url, params={"service": "WFS", "version": "2.0.0", "request": "GetCapabilities"}, headers=headers, timeout=REQUEST_TIMEOUT)
        capabilities.raise_for_status()
        root = ET.fromstring(capabilities.content)
    except (requests.RequestException, ET.ParseError) as exc:
        raise DataSourceError(f"MAP WFS capabilities could not be read: {exc}") from exc
    feature_names = sorted({
        element.text.strip() for element in root.iter()
        if element.tag.rsplit("}", 1)[-1] == "Name" and element.text
        and element.text.strip().startswith("Admin_Units:")
        and element.text.strip().endswith("_Global_Admin_1")
    }, reverse=True)
    if not feature_names:
        raise DataSourceError("MAP WFS capabilities did not advertise any admin-1 feature types.")
    feature_type = feature_names[0]
    advertised_versions = [name.split(":", 1)[1].removesuffix("_Global_Admin_1") for name in feature_names]

    def read_sample(label: str, params: dict[str, Any]) -> dict[str, Any]:
        response = requests.get(base_url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("features"), list):
            raise DataSourceError(f"MAP WFS {label} sample returned an unexpected GeoJSON schema.")
        features = payload["features"]
        if any(not isinstance(item, dict) for item in features):
            raise DataSourceError(f"MAP WFS {label} sample contains malformed features.")
        properties = [item.get("properties") if isinstance(item.get("properties"), dict) else {} for item in features]
        iso_fields = ("iso", "iso3", "ISO3", "ISO", "country_id", "countryISO3")
        counts: dict[str, int] = {}
        keys: set[str] = set()
        for props in properties:
            keys.update(str(key) for key in props)
            raw_iso = next((props.get(key) for key in iso_fields if props.get(key) not in (None, "")), None)
            value = str(raw_iso).strip().upper() if raw_iso is not None else "<missing>"
            counts[value] = counts.get(value, 0) + 1
        raw_matched = payload.get("numberMatched", payload.get("totalFeatures"))
        try:
            matched = int(raw_matched) if raw_matched not in (None, "", "unknown", "Unknown") else None
        except (TypeError, ValueError):
            matched = None
        raw_returned = payload.get("numberReturned")
        try:
            returned = int(raw_returned) if raw_returned not in (None, "") else len(features)
        except (TypeError, ValueError):
            returned = len(features)
        return {
            "query": label, "features_received": len(features), "number_returned": returned,
            "number_matched": matched, "property_keys": sorted(keys), "iso3_sample_counts": counts,
            "sample_properties": [
                {str(k): (v if isinstance(v, (str, int, float, bool)) or v is None else str(v)[:160]) for k, v in props.items()}
                for props in properties[:10]
            ],
            "feature_identity_diagnostics": [
                _map_admin1_feature_detail(feature, target) for feature in features[:10]
            ],
        }

    common = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": feature_type,
              "outputFormat": "application/json", "count": sample_limit}
    try:
        filtered = read_sample("country-filtered (iso)", {**common, "CQL_FILTER": f"iso='{target}'"})
        unfiltered = read_sample("unfiltered layer sample", common)
    except (requests.RequestException, ValueError) as exc:
        response = getattr(exc, "response", None)
        body = (getattr(response, "text", "") or "")[:1000]
        raise DataSourceError(f"MAP WFS reconciliation request failed for {feature_type}: {exc}" + (f" | WFS response: {body}" if body else "")) from exc
    mapping_note = (
        f"The selected release boundary identifier '{boundary_version}' is not an advertised WFS feature-type version. "
        f"The audit therefore uses the latest advertised admin-1 feature type, '{feature_type}', for diagnosis only."
        if boundary_version not in advertised_versions else
        f"The selected boundary identifier maps to the advertised WFS feature type '{feature_type}'."
    )
    return {
        "country_iso3": target, "boundary_version": boundary_version, "feature_type": feature_type,
        "advertised_feature_types": feature_names, "sample_limit": sample_limit,
        "filtered": filtered, "unfiltered": unfiltered, "mapping_note": mapping_note,
        "interpretation_note": (
            "Samples are bounded diagnostics, not a complete catalogue or proof of national coverage. "
            "A sample with no target-country features cannot establish that the country is absent from the full layer. "
            "Country-matched placeholder rows, zero identifiers, and unavailable unit names are not usable admin-1 units."
        ),
    }

def fetch_map_admin1(country_iso3: str, admin_version: str, diagnostics: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Resolve admin-1 IDs across MAP catalogue attribute schemas.

    MAP shapefile attributes document iso, id_1 and name_1; API responses
    may expose equivalent normalized aliases.
    """
    if not isinstance(country_iso3, str) or len(country_iso3) != 3 or not country_iso3.isalpha():
        raise ValueError("Country must be a three-letter ISO3 code.")
    if not isinstance(admin_version, str) or not admin_version or not all(ch.isalnum() or ch in "._-" for ch in admin_version):
        raise ValueError("Invalid MAP administrative boundary version.")
    payload = _get_json(
        "https://data.malariaatlas.org/admin-unit-metadata/admin-units/ADMIN1",
        {"mapAdmin": admin_version},
    )
    if isinstance(payload, dict):
        records = next((payload[key] for key in ("features", "data", "results") if key in payload), None)
        if records is None and payload.get("type") == "Feature" and "properties" in payload:
            records = [payload]
    elif isinstance(payload, list):
        records = payload
    else:
        records = None
    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
        raise DataSourceError("MAP administrative-unit catalogue returned an unexpected records schema.")

    target_iso3 = country_iso3.upper()
    output = []
    property_keys: set[str] = set()
    iso_values: set[str] = set()
    matching_country_records = 0
    matching_admin1_records = 0
    iso_fields = ("iso3", "ISO3", "iso", "ISO", "country_id", "countryISO3")
    id_fields = ("id", "ID", "id_1", "admin1_id", "admin1Id", "gaul_code")
    name_fields = ("name", "NAME_1", "name_1", "admin1Name", "admin1_name")
    for item in records:
        props = item.get("properties", item)
        if not isinstance(props, dict):
            raise DataSourceError("MAP administrative-unit catalogue contains malformed feature properties.")
        property_keys.update(str(key) for key in props)
        raw_iso3 = next((props.get(key) for key in iso_fields if props.get(key) not in (None, "")), None)
        if raw_iso3 is None:
            raise DataSourceError("MAP administrative-unit catalogue is missing a recognized ISO3 attribute.")
        iso3 = str(raw_iso3).strip().upper()
        if iso3:
            iso_values.add(iso3)
        if iso3 != target_iso3:
            continue
        matching_country_records += 1
        if props.get("admn_level") not in (None, "", 1, "1"):
            continue
        matching_admin1_records += 1
        raw_id = next((props.get(key) for key in id_fields if props.get(key) not in (None, "")), None)
        raw_name = next((props.get(key) for key in name_fields if props.get(key) not in (None, "")), None)
        if raw_id is None or raw_name is None:
            raise DataSourceError(f"MAP admin-1 catalogue records for {target_iso3} are missing an administrative ID or name.")
        country_name = next((props.get(key) for key in ("countryName", "country", "name_0", "name0") if props.get(key) not in (None, "")), target_iso3)
        output.append({"id": str(raw_id), "name": str(raw_name), "country": str(country_name), "iso3": iso3})
    if diagnostics is not None:
        diagnostics.update({
            "boundary_version": admin_version,
            "catalogue_record_count": len(records),
            "property_keys": sorted(property_keys),
            "iso3_values": sorted(iso_values),
            "target_iso3": target_iso3,
            "matching_country_records": matching_country_records,
            "matching_admin1_records": matching_admin1_records,
            "returned_admin1_units": len(output),
        })
    return sorted(output, key=lambda item: item["name"])

def _jsonstat_rows(payload: dict[str, Any], geography_level: str, metric: str, stat: str, source_url: str) -> list[dict[str, Any]]:
    """Decode MAP JSON-stat data using category indexes, not assumed positional order."""
    if not isinstance(payload, dict):
        raise DataSourceError("MAP JSON-stat response must be an object.")
    dimension = payload.get("dimension")
    if not isinstance(dimension, dict):
        raise DataSourceError("MAP JSON-stat response is missing dimension metadata.")
    geo_key = "ISO" if geography_level == "admin0" else "ID"
    geo_dim = dimension.get(geo_key)
    year_dim = dimension.get("Year")
    if not isinstance(geo_dim, dict) or not isinstance(year_dim, dict):
        raise DataSourceError("MAP JSON-stat response is missing geography or year dimensions.")
    geo_category = geo_dim.get("category") or {}
    year_category = year_dim.get("category") or {}
    if not isinstance(geo_category, dict) or not isinstance(year_category, dict):
        raise DataSourceError("MAP JSON-stat category metadata is malformed.")
    geo_index = geo_category.get("index")
    year_index = year_category.get("index")
    geo_labels = geo_category.get("label") or {}
    if isinstance(geo_index, list):
        geo_index = {code: index for index, code in enumerate(geo_index)}
    if isinstance(year_index, list):
        year_index = {year: index for index, year in enumerate(year_index)}
    if not isinstance(geo_index, dict) or not isinstance(year_index, dict) or not geo_index or not year_index:
        raise DataSourceError("MAP JSON-stat category indexes have an unsupported or empty format.")
    try:
        geo_positions = [int(index) for index in geo_index.values()]
        year_positions = [int(index) for index in year_index.values()]
        years = [(int(year), int(index)) for year, index in year_index.items()]
        geos = [(str(code), int(index)) for code, index in geo_index.items()]
    except (TypeError, ValueError) as exc:
        raise DataSourceError("MAP JSON-stat category indexes contain invalid positions or years.") from exc
    if (
        sorted(geo_positions) != list(range(len(geo_positions)))
        or sorted(year_positions) != list(range(len(year_positions)))
        or len(set(year for year, _ in years)) != len(years)
        or any(not code for code, _ in geos)
    ):
        raise DataSourceError("MAP JSON-stat category indexes must be unique and contiguous from zero.")
    years.sort(key=lambda item: item[1])
    geos.sort(key=lambda item: item[1])
    values = payload.get("value")
    if isinstance(values, dict):
        value_at = lambda index: values.get(str(index))
        received = len(values)
    elif isinstance(values, list):
        value_at = lambda index: values[index]
        received = len(values)
    else:
        raise DataSourceError("MAP JSON-stat values must be an array or indexed object.")
    expected = len(geos) * len(years)
    if received < expected:
        raise DataSourceError(f"MAP JSON-stat values are incomplete: expected {expected}, received {received}.")
    output = []
    for geo_code, geo_pos in geos:
        for year, year_pos in years:
            raw_value = value_at(geo_pos * len(years) + year_pos)
            try:
                value = float(raw_value) if raw_value is not None else None
            except (TypeError, ValueError):
                value = None
            # MAP documents zero as a possible missing-estimate sentinel.
            # Preserve it but mark it explicitly for downstream interpretation.
            output.append({
                "iso3": geo_code if geography_level == "admin0" else "",
                "admin1_id": geo_code if geography_level == "admin1" else "",
                "country": geo_labels.get(geo_code, geo_code),
                "year": year, "indicator_code": f"MAP:{metric}",
                "value": value, "source": f"Malaria Atlas Project · {stat}",
                "source_url": source_url, "map_release": payload.get("version"),
                "map_stat": stat, "possible_missing_zero": value == 0,
            })
    return output


def fetch_map_series(metric: str, version: str, geography_level: str = "admin0",
                     iso3: str | None = None, admin_unit_id: str | None = None,
                     stat: str = "mean") -> list[dict[str, Any]]:
    """Fetch a filtered MAP national or subnational time series from one explicit release."""
    if metric not in MAP_METRICS:
        raise ValueError("Unsupported MAP metric.")
    if stat not in {"mean", "lci", "uci"}:
        raise ValueError("Statistic must be mean, lci or uci.")
    if geography_level not in {"admin0", "admin1"}:
        raise ValueError("Geography level must be admin0 or admin1.")
    if not version or not version.isdigit():
        raise ValueError("Select a valid explicit MAP release.")
    if bool(iso3) == bool(admin_unit_id):
        raise ValueError("Provide exactly one geography filter: ISO3 or administrative-unit ID.")
    if iso3 and (geography_level != "admin0" and geography_level != "admin1"):
        raise ValueError("Invalid geography filter.")
    if admin_unit_id and not admin_unit_id.isdigit():
        raise ValueError("Invalid administrative-unit ID.")
    params = {"version": version, "iso3": iso3} if iso3 else {"version": version, "adminUnitId": admin_unit_id}
    url = f"{MAP_BASE}/trends/{'malaria' if MAP_METRICS[metric]['group'] == 'Burden' else 'interventions'}/{metric}/{geography_level}/{stat}"
    request_filter = f"iso3={iso3}" if iso3 else f"adminUnitId={admin_unit_id}"
    try:
        payload = _get_map_json(url, params)
    except DataSourceError as exc:
        raise DataSourceError(
            f"MAP Trends request failed (release={version}, metric={metric}, "
            f"geography={geography_level}, statistic={stat}, {request_filter}): {exc}"
        ) from exc
    if not isinstance(payload, dict) or "dimension" not in payload or "value" not in payload:
        raise DataSourceError(
            f"MAP Trends API returned an unexpected JSON-stat response "
            f"(release={version}, metric={metric}, geography={geography_level}, {request_filter})."
        )
    rows = _jsonstat_rows(payload, geography_level, metric, stat, url)
    for row in rows:
        row["source_url"] = f"{url}?version={version}&" + (f"iso3={iso3}" if iso3 else f"adminUnitId={admin_unit_id}")
        row["map_release"] = version
        row["map_provisional"] = None
    return rows


def diagnose_map_country_availability(
    metric: str, version: str, iso3: str, stat: str = "mean"
) -> dict[str, Any]:
    """Check whether an ISO3 appears in the unfiltered MAP national series.

    This is an explicit diagnostic fallback, not part of normal data loading.
    It inspects JSON-stat country dimensions only and never interprets values
    or missing observations as zero.
    """
    if metric not in MAP_METRICS:
        raise ValueError("Unsupported MAP metric.")
    if stat not in {"mean", "lci", "uci"}:
        raise ValueError("Statistic must be mean, lci or uci.")
    if not version or not version.isdigit():
        raise ValueError("Select a valid explicit MAP release.")
    if not isinstance(iso3, str) or len(iso3.strip()) != 3 or not iso3.strip().isalpha():
        raise ValueError("Provide a valid three-letter ISO3 country code.")

    iso3 = iso3.strip().upper()
    endpoint = (
        f"{MAP_BASE}/trends/"
        f"{'malaria' if MAP_METRICS[metric]['group'] == 'Burden' else 'interventions'}"
        f"/{metric}/admin0/{stat}"
    )
    try:
        payload = _get_map_json(endpoint, {"version": version})
    except DataSourceError as exc:
        raise DataSourceError(
            f"MAP national coverage diagnostic failed "
            f"(release={version}, metric={metric}, statistic={stat}): {exc}"
        ) from exc

    try:
        iso_dimension = payload["dimension"]["ISO"]["category"]
        index = iso_dimension["index"]
    except (TypeError, KeyError):
        raise DataSourceError(
            "MAP national coverage diagnostic returned no valid JSON-stat ISO dimension."
        ) from None

    if isinstance(index, dict):
        countries = {str(code).strip().upper() for code in index}
    elif isinstance(index, list):
        countries = {str(code).strip().upper() for code in index}
    else:
        raise DataSourceError(
            "MAP national coverage diagnostic returned an unsupported ISO category index."
        )

    return {
        "release": version,
        "metric": metric,
        "statistic": stat,
        "geography": "admin0",
        "iso3": iso3,
        "country_present": iso3 in countries,
        "country_count": len(countries),
        "diagnostic_scope": "unfiltered national JSON-stat country dimension",
    }


# MAP high-resolution WMS raster layers. The layer reference is read from the
# selected release metadata; no layer names or release IDs are guessed.
MAP_WMS_BASE = "https://data.malariaatlas.org/geoserver"


def resolve_map_wms_layer(layer_ref: str) -> dict[str, Any]:
    """Resolve a release raster and its published temporal dimension from WMS capabilities."""
    import re
    import xml.etree.ElementTree as ET

    if not isinstance(layer_ref, str) or not layer_ref.strip():
        raise ValueError("The selected MAP release does not advertise this raster layer.")
    layer_ref = layer_ref.strip()
    if not re.fullmatch(r"[A-Za-z0-9_:.\-]+", layer_ref):
        raise ValueError("MAP raster reference contains unsupported characters.")
    workspace = layer_ref.split("__", 1)[0] if "__" in layer_ref else layer_ref.split(":", 1)[0]
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", workspace):
        raise ValueError("Invalid MAP GeoServer workspace.")
    endpoint = f"{MAP_WMS_BASE}/{workspace}/ows"
    response = requests.get(
        endpoint,
        params={"service": "WMS", "request": "GetCapabilities", "version": "1.1.1"},
        headers={"User-Agent": USER_AGENT, "Accept": "application/xml,text/xml"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as exc:
        raise DataSourceError("MAP WMS capabilities returned invalid XML.") from exc
    if root.tag.rsplit("}", 1)[-1] not in {"WMS_Capabilities", "WMT_MS_Capabilities"}:
        raise DataSourceError("MAP WMS capabilities endpoint returned an unexpected XML document.")
    candidates = {layer_ref}
    if "__" in layer_ref:
        prefix, suffix = layer_ref.split("__", 1)
        candidates.add(f"{prefix}:{suffix}")
    if ":" in layer_ref:
        prefix, suffix = layer_ref.split(":", 1)
        candidates.add(f"{prefix}__{suffix}")

    matched = None
    time_values = None
    for layer in root.iter():
        if layer.tag.rsplit("}", 1)[-1] != "Layer":
            continue
        direct = {
            child.tag.rsplit("}", 1)[-1]: child
            for child in list(layer)
        }
        name_node = direct.get("Name")
        if name_node is None or not name_node.text or name_node.text.strip() not in candidates:
            continue
        matched = name_node.text.strip()
        for child in list(layer):
            if child.tag.rsplit("}", 1)[-1] in {"Dimension", "Extent"} and child.attrib.get("name", "").lower() == "time":
                time_values = (child.text or "").strip() or None
                break
        break

    if not matched:
        raise DataSourceError(
            f"MAP WMS did not advertise the release layer '{layer_ref}'. "
            "The release may not expose this layer through WMS."
        )

    years = sorted({int(value) for value in re.findall(r"(?<!\d)(?:19|20|21)\d{2}(?!\d)", time_values or "")})
    if time_values and "/" in time_values and len(years) >= 2:
        available_years = list(range(years[0], years[-1] + 1))
    else:
        available_years = years
    return {
        "workspace": workspace,
        "endpoint": endpoint,
        "layer": matched,
        "time_values": time_values,
        "available_years": available_years,
        "min_year": min(available_years) if available_years else None,
        "max_year": max(available_years) if available_years else None,
    }


def map_wms_time_for_year(layer_info: dict[str, Any], year: int | None) -> str | None:
    """Return a WMS TIME value that is valid for the selected layer and year."""
    import re

    values = layer_info.get("time_values")
    if not values:
        if year is not None:
            raise ValueError("This MAP raster is static and does not accept a reference year.")
        return None
    if not isinstance(year, int):
        raise ValueError("Select a year for this time-varying MAP raster.")
    if year not in layer_info.get("available_years", []):
        raise ValueError(f"Year {year} is not available for this MAP raster layer.")
    # GeoServer may advertise a compact interval or a comma-separated list
    # of exact timestamps. Preserve the exact advertised timestamp when listed.
    if "/" not in values:
        matches = [
            item.strip() for item in values.split(",")
            if re.search(rf"(?<!\d){year}(?!\d)", item)
        ]
        if matches:
            return matches[0]
        raise DataSourceError(f"MAP WMS does not advertise a timestamp for {year}.")
    return f"{year}-01-01T00:00:00.000Z"

def fetch_map_wms_preview(layer_ref: str, year: int | None, width: int = 1600, height: int = 900) -> bytes:
    """Fetch a bounded Africa-wide WMS preview of a selected MAP 5 km raster."""
    if year is not None and (not isinstance(year, int) or year < 1900 or year > 2100):
        raise ValueError("Select a valid raster year.")
    if not (400 <= width <= 2000 and 300 <= height <= 1400):
        raise ValueError("Raster preview dimensions are outside the allowed limits.")
    resolved = resolve_map_wms_layer(layer_ref)
    time_value = map_wms_time_for_year(resolved, year)
    params = {
        "service": "WMS", "version": "1.1.1", "request": "GetMap",
        "layers": resolved["layer"], "styles": "", "srs": "EPSG:4326",
        "bbox": "-18,-36,52,38", "width": str(width), "height": str(height),
        "format": "image/png", "transparent": "true",
    }
    if time_value:
        params["time"] = time_value
    response = requests.get(
        resolved["endpoint"], params=params,
        headers={"User-Agent": USER_AGENT, "Accept": "image/png"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "").lower()
    content = response.content
    if "image/png" not in content_type or not content.startswith(b"\x89PNG\r\n\x1a\n"):
        message = response.text[:240] if "text" in content_type or "xml" in content_type else "non-PNG response"
        raise DataSourceError(f"MAP WMS did not return a PNG raster image: {message}")
    # Check the PNG IHDR before passing bytes to the UI.
    if len(content) < 24 or content[8:12] != b"\x00\x00\x00\r" or content[12:16] != b"IHDR":
        raise DataSourceError("MAP WMS returned a truncated or invalid PNG header.")
    import struct
    image_width, image_height = struct.unpack(">II", content[16:24])
    if image_width != width or image_height != height:
        raise DataSourceError(
            f"MAP WMS PNG dimensions do not match the request: expected {width}x{height}, "
            f"received {image_width}x{image_height}."
        )
    return content



def fetch_dashboard_bundle(start_year: int = 1960, end_year: int | None = None) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, str]]]:
    """Load dashboard sources independently so one outage cannot blank the whole app."""
    if end_year is None:
        from datetime import datetime, timezone
        end_year = datetime.now(timezone.utc).year
    countries: list[dict[str, str]] = []
    rows: list[dict[str, Any]] = []
    statuses: list[dict[str, str]] = []

    try:
        countries = fetch_african_countries()
        statuses.append({"code": "COUNTRY_METADATA", "status": "loaded", "records": str(len(countries)), "non_missing": str(len(countries)), "source": "World Bank"})
    except Exception as exc:
        statuses.append({"code": "COUNTRY_METADATA", "status": "unavailable", "records": "0", "non_missing": "0", "source": f"World Bank country metadata: {exc}"})

    try:
        wb_rows, wb_status = fetch_indicator_bundle(start_year, end_year)
        rows.extend(wb_rows)
        statuses.extend(wb_status)
    except Exception as exc:
        statuses.append({"code": "WORLD_BANK_BUNDLE", "status": "unavailable", "records": "0", "non_missing": "0", "source": f"World Bank indicators: {exc}"})

    try:
        owid_rows, owid_status = fetch_owid_bundle(start_year, end_year)
        rows.extend(owid_rows)
        statuses.extend(owid_status)
    except Exception as exc:
        statuses.append({"code": "OWID_BUNDLE", "status": "unavailable", "records": "0", "non_missing": "0", "source": f"Our World in Data: {exc}"})

    return countries, rows, statuses
