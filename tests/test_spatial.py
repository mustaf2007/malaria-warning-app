import pytest
from malaria_intel import spatial


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
    def raise_for_status(self):
        pass
    def json(self):
        return self.payload


def _geojson():
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [40.0, -2.0], [42.0, -2.0], [42.0, 1.0],
                    [40.0, 1.0], [40.0, -2.0]
                ]]
            }
        }]
    }


def test_fetch_country_boundary_returns_valid_geojson_and_leaflet_bounds(monkeypatch):
    calls = []
    def fake_get(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return FakeResponse([{
                "boundaryName": "Kenya",
                "simplifiedGeometryGeoJSON": "https://www.geoboundaries.org/files/kenya.geojson",
                "license": "CC BY 4.0",
            }])
        return FakeResponse(_geojson())
    monkeypatch.setattr(spatial.requests, "get", fake_get)

    result = spatial.fetch_country_boundary("ken")

    assert result["iso3"] == "KEN"
    assert result["name"] == "Kenya"
    assert result["bounds"] == [[-2.0, 40.0], [1.0, 42.0]]
    assert result["bbox"] == [40.0, -2.0, 42.0, 1.0]
    assert len(calls) == 2


@pytest.mark.parametrize("code", ["", "SO", "SOM1", "S0M"])
def test_fetch_country_boundary_rejects_invalid_iso3(code):
    with pytest.raises(ValueError, match="ISO3"):
        spatial.fetch_country_boundary(code)


def test_fetch_country_boundary_rejects_untrusted_download_host(monkeypatch):
    monkeypatch.setattr(
        spatial.requests,
        "get",
        lambda *args, **kwargs: FakeResponse([{
            "gjDownloadURL": "https://attacker.example/boundary.geojson"
        }]),
    )
    with pytest.raises(spatial.BoundaryDataError, match="untrusted"):
        spatial.fetch_country_boundary("SOM")


def test_fetch_country_boundary_rejects_non_polygon_geojson(monkeypatch):
    responses = iter([
        FakeResponse([{"gjDownloadURL": "https://www.geoboundaries.org/files/som.geojson"}]),
        FakeResponse({"type": "FeatureCollection", "features": []}),
    ])
    monkeypatch.setattr(spatial.requests, "get", lambda *args, **kwargs: next(responses))
    with pytest.raises(spatial.BoundaryDataError, match="no features"):
        spatial.fetch_country_boundary("SOM")



def test_fetch_admin1_boundaries_uses_geo_boundaries_metadata_and_validates_geometry(monkeypatch):
    responses = iter([
        FakeResponse({
            "boundaryName": "Kenya",
            "boundaryYearRepresented": "2022",
            "boundarySource": "Survey of Kenya",
            "boundaryLicense": "CC BY 4.0",
            "simplifiedGeometryGeoJSON": "https://www.geoboundaries.org/files/ken_adm1.geojson",
        }),
        FakeResponse({
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"shapeName": "Nairobi"},
                "geometry": _geojson()["features"][0]["geometry"],
            }],
        }),
    ])
    monkeypatch.setattr(spatial.requests, "get", lambda *args, **kwargs: next(responses))

    result = spatial.fetch_admin1_boundaries("ken")

    assert result["iso3"] == "KEN"
    assert result["boundary_year"] == "2022"
    assert len(result["geojson"]["features"]) == 1
    assert result["license"] == "CC BY 4.0"


def test_fetch_admin1_boundaries_rejects_untrusted_download_url(monkeypatch):
    monkeypatch.setattr(
        spatial.requests,
        "get",
        lambda *args, **kwargs: FakeResponse({
            "gjDownloadURL": "https://attacker.example/kenya.geojson"
        }),
    )
    with pytest.raises(spatial.BoundaryDataError, match="untrusted"):
        spatial.fetch_admin1_boundaries("KEN")


def test_join_admin1_estimates_matches_unique_normalised_names():
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"shapeName": "Nairobi City"}, "geometry": _geojson()["features"][0]["geometry"]},
            {"type": "Feature", "properties": {"shapeName": "Mombasa"}, "geometry": _geojson()["features"][0]["geometry"]},
            {"type": "Feature", "properties": {"shapeName": "Unknown County"}, "geometry": _geojson()["features"][0]["geometry"]},
        ],
    }
    units = [{"id": 1, "name": "Nairobi City"}, {"id": 2, "name": "Mombasa"}]
    estimates = [
        {"admin1_id": "1", "year": 2022, "value": 10.0},
        {"admin1_id": "2", "year": 2022, "value": 20.0},
        {"admin1_id": "3", "year": 2022, "value": 30.0},
    ]

    result = spatial.join_admin1_estimates_to_geojson(geojson, units, estimates)

    assert result["matched_units"] == 2
    assert result["total_map_units"] == 2
    assert {row["map_admin1_id"] for row in result["rows"]} == {"1", "2"}
    assert result["unmatched_map_names"] == []
    assert result["unmatched_boundary_names"] == ["Unknown County"]
    assert result["total_boundary_units"] == 3
    assert result["map_unit_match_pct"] == 100.0
    assert result["boundary_unit_match_pct"] == pytest.approx(200 / 3)


def test_join_admin1_estimates_does_not_guess_ambiguous_names():
    geojson = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {"shapeName": "Central"},
            "geometry": _geojson()["features"][0]["geometry"],
        }],
    }
    units = [{"id": 1, "name": "Central"}, {"id": 2, "name": "Central"}]
    result = spatial.join_admin1_estimates_to_geojson(geojson, units, [
        {"admin1_id": "1", "year": 2020, "value": 1}
    ])
    assert result["matched_units"] == 0
    assert result["rows"] == []
    assert len(result["unmatched_map_names"]) == 2



def test_join_admin1_estimates_excludes_duplicate_boundary_names():
    feature = {
        "type": "Feature",
        "properties": {"shapeName": "Central"},
        "geometry": _geojson()["features"][0]["geometry"],
    }
    geojson = {"type": "FeatureCollection", "features":[feature, dict(feature)]}
    units = [{"id": "10", "name": "Central"}]
    result = spatial.join_admin1_estimates_to_geojson(
        geojson, units, [{"admin1_id":"10","year":2021,"value":4.0}]
    )
    assert result["matched_units"] == 0
    assert result["rows"] == []
    assert result["unmatched_map_names"] == ["Central"]
    assert result["unmatched_boundary_names"] == ["Central", "Central"]


def test_join_admin1_estimates_excludes_non_finite_values():
    geojson = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {"shapeName": "Nairobi"},
            "geometry": _geojson()["features"][0]["geometry"],
        }],
    }
    result = spatial.join_admin1_estimates_to_geojson(
        geojson, [{"id":"1","name":"Nairobi"}],
        [{"admin1_id":"1","year":2022,"value":float("nan")}],
    )
    assert result["matched_units"] == 1
    assert result["rows"] == []


def test_admin1_year_coverage_counts_distinct_units_and_computes_percentage():
    rows = [
        {"year": 2024, "map_admin1_id": "1", "value": 10},
        {"year": 2024, "map_admin1_id": "1", "value": 11},
        {"year": 2024, "map_admin1_id": "2", "value": 20},
        {"year": 2025, "map_admin1_id": "1", "value": 12},
        {"year": 2025, "map_admin1_id": "3", "value": None},
    ]
    result = spatial.admin1_year_coverage(rows, total_matched_units=4)
    assert result == [
        {"year": 2024, "observed_units": 2, "total_matched_units": 4, "coverage_pct": 50.0},
        {"year": 2025, "observed_units": 1, "total_matched_units": 4, "coverage_pct": 25.0},
    ]


def test_admin1_year_coverage_ignores_invalid_year_ids_and_non_finite_values():
    rows = [
        {"year": "bad", "map_admin1_id": "1", "value": 1},
        {"year": 2024, "map_admin1_id": "", "value": 1},
        {"year": 2024, "map_admin1_id": "2", "value": float("nan")},
        {"year": 2024, "map_admin1_id": "3", "value": float("inf")},
    ]
    assert spatial.admin1_year_coverage(rows, 4) == []


def test_admin1_year_coverage_rejects_negative_boundary_count():
    with pytest.raises(ValueError, match="cannot be negative"):
        spatial.admin1_year_coverage([], -1)



def test_prepare_admin1_export_adds_country_identity_and_preserves_unit_metadata():
    import pandas as pd

    source = pd.DataFrame([{
        "country": "Bakool",
        "admin1_id": "17",
        "map_admin1_id": "17",
        "admin1_name": "Bakool",
        "year": 2025,
        "value": 123.4,
        "source": "Malaria Atlas Project Â· mean",
    }])
    result = spatial.prepare_admin1_export(
        source, country_name="Somalia", iso3="som", provisional=False
    )

    assert result.loc[0, "iso3"] == "SOM"
    assert result.loc[0, "country"] == "Somalia"
    assert result.loc[0, "admin1_name"] == "Bakool"
    assert result.loc[0, "admin1_id"] == "17"
    assert result.loc[0, "map_admin1_id"] == "17"
    assert result.loc[0, "map_provisional"] == False
    assert result.loc[0, "source"] == "Malaria Atlas Project · mean"
    assert result.loc[0, "value"] == 123.4
    assert source.loc[0, "country"] == "Bakool"


def test_prepare_admin1_export_rejects_invalid_country_identity():
    import pandas as pd

    with pytest.raises(ValueError, match="ISO3"):
        spatial.prepare_admin1_export(pd.DataFrame(), "Somalia", "SO", False)
    with pytest.raises(ValueError, match="country name"):
        spatial.prepare_admin1_export(pd.DataFrame(), "", "SOM", False)
