import pytest
from malaria_intel import data_sources

class FakeResponse:
    def __init__(self, text):
        self.text = text
    def raise_for_status(self):
        return None

def test_owid_grapher_normalizes_country_rows(monkeypatch):
    csv = "Entity,Code,Year,Death rate from malaria\nSomalia,SOM,2020,12.5\nKenya,KEN,2021,8.2\nAfrica,,2021,14.0\n"
    monkeypatch.setattr(data_sources.requests, "get", lambda *args, **kwargs: FakeResponse(csv))
    rows = data_sources.fetch_owid_grapher("death-rate-from-malaria", 2020, 2021)
    assert len(rows) == 2
    assert rows[0]["iso3"] == "SOM"
    assert rows[0]["indicator_code"] == "OWID:death-rate-from-malaria"
    assert rows[1]["value"] == 8.2

def test_owid_grapher_rejects_unapproved_slug():
    with pytest.raises(ValueError, match="not in the approved catalogue"):
        data_sources.fetch_owid_grapher("unknown-malaria-series")


def test_dashboard_bundle_keeps_indicator_data_when_country_metadata_fails(monkeypatch):
    expected_rows = [{"iso3": "SOM", "country": "Somalia", "year": 2022, "indicator_code": "TEST", "value": 1.0, "source": "test"}]
    monkeypatch.setattr(data_sources, "fetch_african_countries", lambda: (_ for _ in ()).throw(RuntimeError("metadata timeout")))
    monkeypatch.setattr(data_sources, "fetch_indicator_bundle", lambda start, end: (expected_rows, [{"code": "TEST", "status": "loaded", "records": "1", "non_missing": "1", "source": "World Bank"}]))
    monkeypatch.setattr(data_sources, "fetch_owid_bundle", lambda start, end: ([], []))

    countries, rows, statuses = data_sources.fetch_dashboard_bundle(2000, 2024)

    assert countries == []
    assert rows == expected_rows
    assert any(item["code"] == "COUNTRY_METADATA" and item["status"] == "unavailable" for item in statuses)
    assert any(item["code"] == "TEST" and item["status"] == "loaded" for item in statuses)


def test_dashboard_bundle_keeps_world_bank_rows_when_owid_fails(monkeypatch):
    expected_rows = [{"iso3": "SOM", "country": "Somalia", "year": 2022, "indicator_code": "TEST", "value": 1.0, "source": "test"}]
    monkeypatch.setattr(data_sources, "fetch_african_countries", lambda: [{"iso3": "SOM", "name": "Somalia"}])
    monkeypatch.setattr(data_sources, "fetch_indicator_bundle", lambda start, end: (expected_rows, []))
    monkeypatch.setattr(data_sources, "fetch_owid_bundle", lambda start, end: (_ for _ in ()).throw(RuntimeError("OWID unavailable")))

    countries, rows, statuses = data_sources.fetch_dashboard_bundle(2000, 2024)

    assert countries[0]["iso3"] == "SOM"
    assert rows == expected_rows
    assert any(item["code"] == "OWID_BUNDLE" and item["status"] == "unavailable" for item in statuses)


def test_dashboard_bundle_returns_status_when_all_sources_fail(monkeypatch):
    monkeypatch.setattr(data_sources, "fetch_african_countries", lambda: (_ for _ in ()).throw(RuntimeError("metadata offline")))
    monkeypatch.setattr(data_sources, "fetch_indicator_bundle", lambda start, end: (_ for _ in ()).throw(RuntimeError("World Bank offline")))
    monkeypatch.setattr(data_sources, "fetch_owid_bundle", lambda start, end: (_ for _ in ()).throw(RuntimeError("OWID offline")))

    countries, rows, statuses = data_sources.fetch_dashboard_bundle(2000, 2024)

    assert countries == []
    assert rows == []
    assert len(statuses) == 3
    assert all(item["status"] == "unavailable" for item in statuses)


def test_dashboard_bundle_defaults_to_1960_through_current_year(monkeypatch):
    from datetime import datetime, timezone
    from malaria_intel import config

    expected_end = datetime.now(timezone.utc).year
    assert config.DEFAULT_START_YEAR == 1960
    assert config.DEFAULT_END_YEAR == expected_end


def test_african_country_catalogue_uses_iso3_not_region_labels(monkeypatch):
    payload = [
        {"id": "header"},
        [
            {"id": "SOM", "iso2Code": "SO", "name": "Somalia", "region": {"value": "Sub-Saharan Africa (excluding high income)"}},
            {"id": "KEN", "iso2Code": "KE", "name": "Kenya", "region": {"value": "Sub-Saharan Africa"}},
            {"id": "NGA", "iso2Code": "NG", "name": "Nigeria", "region": {"value": "Africa Eastern and Southern"}},
            {"id": "ZAF", "iso2Code": "ZA", "name": "South Africa", "region": {"value": "Sub-Saharan Africa"}},
            {"id": "DZA", "iso2Code": "DZ", "name": "Algeria", "region": {"value": "Middle East & North Africa"}},
            {"id": "EGY", "iso2Code": "EG", "name": "Egypt", "region": {"value": "Middle East & North Africa"}},
            {"id": "FRA", "iso2Code": "FR", "name": "France", "region": {"value": "Europe & Central Asia"}},
        ],
    ]
    monkeypatch.setattr(data_sources, "_get_json", lambda *args, **kwargs: payload)
    countries = data_sources.fetch_african_countries()
    codes = {country["iso3"] for country in countries}
    assert {"SOM", "KEN", "NGA", "ZAF", "DZA", "EGY"}.issubset(codes)
    assert "FRA" not in codes


def test_african_country_iso3_catalogue_has_54_countries():
    assert len(data_sources.AFRICAN_COUNTRY_ISO3) == 54
    assert {"SOM", "KEN", "NGA", "ZAF", "DZA", "EGY"}.issubset(data_sources.AFRICAN_COUNTRY_ISO3)



def test_year_range_bounds_always_exposes_full_default_period():
    from datetime import datetime, timezone
    from malaria_intel.config import DEFAULT_END_YEAR, year_range_bounds

    assert year_range_bounds([]) == (1960, datetime.now(timezone.utc).year)
    assert year_range_bounds([2000, 2024]) == (1960, DEFAULT_END_YEAR)


def test_year_range_bounds_preserves_observations_outside_default_period():
    from malaria_intel.config import DEFAULT_END_YEAR, year_range_bounds

    assert year_range_bounds([1950, DEFAULT_END_YEAR + 2]) == (1950, DEFAULT_END_YEAR + 2)



def test_map_admin1_version_coverage_reports_country_units_by_version(monkeypatch):
    from xml.etree.ElementTree import fromstring

    class FakeWFSResponse:
        def __init__(self, content=None, payload=None):
            self.content = content
            self.payload = payload
        def raise_for_status(self):
            return None
        def json(self):
            return self.payload

    capabilities = b"""<WFS_Capabilities xmlns='http://www.opengis.net/wfs/2.0'><FeatureTypeList>
      <FeatureType><Name>Admin_Units:2023_mg_5k_Global_Admin_1</Name></FeatureType>
      <FeatureType><Name>Admin_Units:2020_mg_5k_Global_Admin_1</Name></FeatureType>
      <FeatureType><Name>Admin_Units:2023_mg_5k_Global_Admin_0</Name></FeatureType>
    </FeatureTypeList></WFS_Capabilities>"""
    calls = []
    def fake_get(url, params=None, **kwargs):
        calls.append(params)
        if params["request"] == "GetCapabilities":
            return FakeWFSResponse(content=capabilities)
        if "2023_mg_5k" in params["typeNames"]:
            return FakeWFSResponse(payload={"type": "FeatureCollection", "features": []})
        return FakeWFSResponse(payload={"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"iso": "EGY", "name_1": "Cairo", "id_1": 1}}
        ]})
    monkeypatch.setattr(data_sources.requests, "get", fake_get)

    result = data_sources.fetch_map_admin1_version_coverage("EGY", "2023_mg_5k")

    assert result["versions_advertised"] == 2
    assert result["current_version_result"]["status"] == "no country units"
    assert result["historical_versions_with_units"][0]["version"] == "2020_mg_5k"
    assert result["historical_versions_with_units"][0]["units"] == 1
    assert all("Global_Admin_1" in call.get("typeNames", "") for call in calls[1:])


def test_map_admin1_version_coverage_rejects_invalid_country():
    with pytest.raises(ValueError, match="three-letter ISO3"):
        data_sources.fetch_map_admin1_version_coverage("EGYPT")


def test_map_admin1_version_coverage_reports_wfs_failure(monkeypatch):
    def fail(*args, **kwargs):
        raise data_sources.requests.RequestException("offline")
    monkeypatch.setattr(data_sources.requests, "get", fail)
    with pytest.raises(data_sources.DataSourceError, match="version catalogue is unavailable"):
        data_sources.fetch_map_admin1_version_coverage("EGY")


def test_map_admin1_feature_detail_checks_identity_and_polygon_geometry():
    valid = {
        "type": "Feature",
        "properties": {"iso": "EGY", "id_1": 7, "name_1": "Cairo", "admn_level": 1},
        "geometry": {"type": "Polygon", "coordinates": [[[31.0, 29.0], [32.0, 29.0], [32.0, 30.0], [31.0, 29.0]]]},
    }
    detail = data_sources._map_admin1_feature_detail(valid, "EGY")
    assert detail["valid_feature"] is True
    assert detail["unit_id"] == "7"
    assert detail["unit_name"] == "Cairo"
    assert detail["geometry_type"] == "Polygon"

    invalid = {
        "type": "Feature",
        "properties": {"iso": "EGY", "id_1": 7, "name_1": "Egypt"},
        "geometry": {"type": "Point", "coordinates": [31.0, 29.0]},
    }
    detail = data_sources._map_admin1_feature_detail(invalid, "EGY")
    assert detail["valid_feature"] is False
    assert "missing or non-polygon geometry" in detail["issues"]


def test_map_admin1_feature_detail_flags_wrong_country_and_missing_metadata():
    feature = {"type": "Feature", "properties": {"iso": "SDN"}, "geometry": None}
    detail = data_sources._map_admin1_feature_detail(feature, "EGY")
    assert detail["valid_feature"] is False
    assert "ISO3 does not match requested country" in detail["issues"]
    assert "missing administrative identifier" in detail["issues"]
    assert "missing administrative name" in detail["issues"]


def test_map_admin1_version_coverage_paginates_and_reports_wfs_counts(monkeypatch):
    class FakeWFSResponse:
        def __init__(self, content=None, payload=None):
            self.content = content
            self.payload = payload
        def raise_for_status(self):
            return None
        def json(self):
            return self.payload

    capabilities = b"""<WFS_Capabilities xmlns='http://www.opengis.net/wfs/2.0'><FeatureTypeList>
      <FeatureType><Name>Admin_Units:2023_mg_5k_Global_Admin_1</Name></FeatureType>
    </FeatureTypeList></WFS_Capabilities>"""
    calls = []

    def feature(name):
        return {
            "type": "Feature",
            "properties": {"iso": "EGY", "id_1": name + 1, "name_1": f"Unit {name + 1}", "admn_level": 1},
            "geometry": {"type": "Polygon", "coordinates": [[[31, 29], [32, 29], [32, 30], [31, 29]]]},
        }

    def fake_get(url, params=None, **kwargs):
        if params["request"] == "GetCapabilities":
            return FakeWFSResponse(content=capabilities)
        calls.append(params)
        if params["startIndex"] == 0:
            return FakeWFSResponse(payload={
                "type": "FeatureCollection", "numberMatched": 501, "numberReturned": 500,
                "features": [feature(index) for index in range(500)],
            })
        return FakeWFSResponse(payload={
            "type": "FeatureCollection", "numberMatched": 501, "numberReturned": 1,
            "features": [feature(500)],
        })

    monkeypatch.setattr(data_sources.requests, "get", fake_get)
    result = data_sources.fetch_map_admin1_version_coverage("EGY", "2023_mg_5k")
    row = result["current_version_result"]

    assert len(calls) == 2
    assert [call["startIndex"] for call in calls] == [0, 500]
    assert all(call["count"] == 500 for call in calls)
    assert row["features_returned"] == 501
    assert row["features_matched"] == 501
    assert row["pages_retrieved"] == 2
    assert row["pagination_complete"] is True
    assert row["feature_quality"] == "basic feature checks passed"


def test_map_admin1_version_coverage_flags_incomplete_wfs_result(monkeypatch):
    class FakeWFSResponse:
        def __init__(self, content=None, payload=None):
            self.content = content
            self.payload = payload
        def raise_for_status(self):
            return None
        def json(self):
            return self.payload

    capabilities = b"""<WFS_Capabilities xmlns='http://www.opengis.net/wfs/2.0'><FeatureTypeList>
      <FeatureType><Name>Admin_Units:2023_mg_5k_Global_Admin_1</Name></FeatureType>
    </FeatureTypeList></WFS_Capabilities>"""

    def fake_get(url, params=None, **kwargs):
        if params["request"] == "GetCapabilities":
            return FakeWFSResponse(content=capabilities)
        return FakeWFSResponse(payload={
            "type": "FeatureCollection", "numberMatched": 2, "numberReturned": 1,
            "features": [{
                "type": "Feature",
                "properties": {"iso": "EGY", "id_1": 1, "name_1": "Unit 1"},
                "geometry": {"type": "Polygon", "coordinates": [[[31, 29], [32, 29], [32, 30], [31, 29]]]},
            }],
        })

    monkeypatch.setattr(data_sources.requests, "get", fake_get)
    result = data_sources.fetch_map_admin1_version_coverage("EGY", "2023_mg_5k")
    row = result["current_version_result"]

    assert row["features_returned"] == 1
    assert row["features_matched"] == 2
    assert row["pagination_complete"] is False
    assert "Fewer features were retrieved" in row["pagination_note"]
    assert row["feature_details"][0]["admin_level_verified"] is False
    assert row["feature_details"][0]["admin_level_note"] is not None


def test_map_admin1_version_coverage_falls_back_when_geo_server_rejects_paging(monkeypatch):
    class FakeResponse:
        def __init__(self, payload=None, content=None, status=200, text=""):
            self.payload = payload
            self.content = content
            self.status_code = status
            self.text = text
        def raise_for_status(self):
            if self.status_code >= 400:
                error = data_sources.requests.HTTPError(f"{self.status_code} Client Error")
                error.response = self
                raise error
        def json(self):
            return self.payload

    capabilities = b"""<WFS_Capabilities xmlns='http://www.opengis.net/wfs/2.0'><FeatureTypeList>
      <FeatureType><Name>Admin_Units:202403_Global_Admin_1</Name></FeatureType>
    </FeatureTypeList></WFS_Capabilities>"""
    calls = []

    def fake_get(url, params=None, **kwargs):
        calls.append(params)
        if params["request"] == "GetCapabilities":
            return FakeResponse(content=capabilities)
        if "count" in params:
            return FakeResponse(status=400, text="Paging is not enabled for this layer")
        feature = {
            "type": "Feature",
            "properties": {"iso": "EGY", "id_1": 1, "name_1": "Test governorate", "admn_level": 1},
            "geometry": {"type": "Polygon", "coordinates": [[[31, 29], [32, 29], [32, 30], [31, 29]]]},
        }
        return FakeResponse(payload={
            "type": "FeatureCollection", "numberMatched": 1, "numberReturned": 1,
            "features": [feature],
        })

    monkeypatch.setattr(data_sources.requests, "get", fake_get)
    result = data_sources.fetch_map_admin1_version_coverage("EGY", "202403")
    row = result["current_version_result"]

    assert len(calls) == 3
    assert "count" in calls[1] and "startIndex" in calls[1]
    assert "count" not in calls[2] and "startIndex" not in calls[2]
    assert row["status"] == "available"
    assert row["features_returned"] == 1
    assert row["features_matched"] == 1
    assert row["pagination_complete"] is True
    assert "retried without paging" in row["pagination_note"]


def test_map_admin1_version_coverage_exposes_http_error_body(monkeypatch):
    capabilities = b"""<WFS_Capabilities xmlns='http://www.opengis.net/wfs/2.0'><FeatureTypeList>
      <FeatureType><Name>Admin_Units:202403_Global_Admin_1</Name></FeatureType>
    </FeatureTypeList></WFS_Capabilities>"""

    class FakeResponse:
        content = capabilities
        status_code = 400
        text = "Invalid parameter: startIndex"
        def raise_for_status(self):
            error = data_sources.requests.HTTPError("400 Client Error")
            error.response = self
            raise error

    def fake_get(url, params=None, **kwargs):
        if params["request"] == "GetCapabilities":
            return type("Capabilities", (), {
                "content": capabilities,
                "raise_for_status": lambda self: None,
            })()
        return FakeResponse()

    monkeypatch.setattr(data_sources.requests, "get", fake_get)
    result = data_sources.fetch_map_admin1_version_coverage("EGY", "202403")
    row = result["current_version_result"]

    assert row["status"] == "unavailable"
    assert "Invalid parameter: startIndex" in row["error"]


def test_map_admin1_feature_detail_exposes_raw_schema_and_geometry_checks():
    feature = {
        "type": "Feature",
        "properties": {
            "iso3": "EGY", "admin1Id": 7, "admin1Name": "Example governorate",
            "custom_source_field": "preserved",
        },
        "geometry": {
            "type": "MultiPolygon",
            "coordinates": [[[[31, 29], [32, 29], [32, 30], [31, 29]]]],
        },
    }

    detail = data_sources._map_admin1_feature_detail(feature, "EGY")

    assert detail["unit_id"] == "7"
    assert detail["unit_name"] == "Example governorate"
    assert "custom_source_field" in detail["source_property_keys"]
    assert '"custom_source_field": "preserved"' in detail["source_properties_preview"]
    assert detail["geometry_type"] == "MultiPolygon"
    assert detail["coordinate_positions"] == 4
    assert detail["finite_coordinates"] is True
    assert detail["coordinates_in_lon_lat_range"] is True
    assert detail["polygon_ring_count"] == 1
    assert detail["polygon_rings_valid"] is True
    assert detail["valid_feature"] is True


def test_map_admin1_feature_detail_rejects_open_or_out_of_range_polygon():
    feature = {
        "type": "Feature",
        "properties": {"iso": "EGY", "id_1": 1, "name_1": "Example"},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[31, 29], [32, 29], [32, 30], [31, 31]]],
        },
    }

    detail = data_sources._map_admin1_feature_detail(feature, "EGY")

    assert detail["polygon_rings_valid"] is False
    assert detail["valid_feature"] is False
    assert "polygon rings" in detail["issues"]



def test_map_admin1_wfs_reconciliation_uses_advertised_feature_type(monkeypatch):
    calls = []
    class Capabilities:
        content = b'<WFS_Capabilities><FeatureTypeList><FeatureType><Name>Admin_Units:202403_Global_Admin_1</Name></FeatureType><FeatureType><Name>Admin_Units:202206_Global_Admin_1</Name></FeatureType></FeatureTypeList></WFS_Capabilities>'
        def raise_for_status(self): pass
    class Response:
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): pass
        def json(self): return self.payload
    def feature(iso, name):
        return {"type":"Feature","properties":{"iso":iso,"id_1":1,"name_1":name,"admn_level":1},
                "geometry":{"type":"Polygon","coordinates":[[[31,29],[32,29],[32,30],[31,29]]]}}
    def fake_get(url, params=None, **kwargs):
        calls.append(params)
        if params and params.get("request") == "GetCapabilities": return Capabilities()
        if "CQL_FILTER" in params:
            return Response({"type":"FeatureCollection","numberMatched":1,"numberReturned":1,"features":[feature("EGY","Cairo")]})
        return Response({"type":"FeatureCollection","numberMatched":300,"numberReturned":2,
                         "features":[feature("KEN","Nairobi"),feature("EGY","Cairo")]})
    monkeypatch.setattr(data_sources.requests,"get",fake_get)
    result = data_sources.fetch_map_admin1_wfs_reconciliation("EGY","2023_mg_5k",sample_limit=25)
    assert len(calls) == 3
    assert calls[0]["request"] == "GetCapabilities"
    assert calls[1]["typeNames"] == "Admin_Units:202403_Global_Admin_1"
    assert calls[2]["typeNames"] == "Admin_Units:202403_Global_Admin_1"
    assert result["feature_type"] == "Admin_Units:202403_Global_Admin_1"
    assert result["advertised_feature_types"] == ["Admin_Units:202403_Global_Admin_1","Admin_Units:202206_Global_Admin_1"]
    assert "not an advertised WFS" in result["mapping_note"]
    assert result["filtered"]["iso3_sample_counts"] == {"EGY":1}
    assert result["unfiltered"]["iso3_sample_counts"] == {"KEN":1,"EGY":1}
    assert result["unfiltered"]["number_matched"] == 300
    assert result["sample_limit"] == 25

def test_map_admin1_wfs_reconciliation_validates_inputs():
    with pytest.raises(ValueError, match="three-letter ISO3"):
        data_sources.fetch_map_admin1_wfs_reconciliation("EGYPT", "202403")
    with pytest.raises(ValueError, match="Sample limit"):
        data_sources.fetch_map_admin1_wfs_reconciliation("EGY", "202403", sample_limit=1000)



def test_map_admin1_feature_detail_classifies_country_placeholder_as_unusable():
    feature = {
        "type": "Feature",
        "properties": {
            "iso": "EGY", "admn_level": 1, "name_0": "Egypt",
            "id_0": 10000845, "code_0": "EGY", "type_0": "Country",
            "name_1": "Administrative unit not available", "id_1": 0,
            "code_1": None, "type_1": None, "source": "MAP Admin 2013", "iso2": "EG",
        },
        "geometry": None,
    }
    detail = data_sources._map_admin1_feature_detail(feature, "EGY")
    assert detail["iso3"] == "EGY"
    assert detail["admin_level_verified"] is True
    assert detail["admin1_identity_usable"] is False
    assert detail["identity_classification"] == "country-matched placeholder; not a usable admin-1 unit"
    assert "placeholder administrative identifier (zero)" in detail["issues"]
    assert "placeholder administrative name" in detail["issues"]


def test_map_admin1_feature_detail_accepts_real_admin1_identity():
    feature = {
        "type": "Feature",
        "properties": {"iso": "EGY", "admn_level": 1, "name_0": "Egypt", "name_1": "Cairo", "id_1": 12},
        "geometry": {"type": "Polygon", "coordinates": [[[31, 29], [32, 29], [32, 30], [31, 29]]]},
    }
    detail = data_sources._map_admin1_feature_detail(feature, "EGY")
    assert detail["admin1_identity_usable"] is True
    assert detail["identity_classification"] == "usable admin-1 identity"
