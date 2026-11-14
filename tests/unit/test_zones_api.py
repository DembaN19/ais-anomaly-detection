import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.src.ais_api.zones import DEFAULT_ZONE_ID, ZoneCatalog, build_zone_router

GEO_DIR = Path(__file__).resolve().parents[2] / "config/geo"


def _square(zone_id: str, name: str, x: float) -> dict:
    """GeoJSON feature of a 1° square whose lower-left corner is (x, 0).

    Args:
        zone_id: Feature id.
        name: Feature name.
        x: Longitude of the lower-left corner.

    Returns:
        The feature.
    """
    ring = [[x, 0], [x + 1, 0], [x + 1, 1], [x, 1], [x, 0]]
    return {
        "type": "Feature",
        "properties": {"id": zone_id, "name": name},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


@pytest.fixture
def geo_dir(tmp_path: Path) -> Path:
    for filename, features in [
        ("horn_of_africa.geojson", [_square("hoa-operational-area", "HoA", 40)]),
        ("zones.geojson", [_square("red-sea", "Mer Rouge", 38)]),
    ]:
        payload = {"type": "FeatureCollection", "features": features}
        (tmp_path / filename).write_text(json.dumps(payload), encoding="utf-8")
    return tmp_path


@pytest.fixture
def client(geo_dir: Path) -> TestClient:
    app = FastAPI()
    app.include_router(build_zone_router(str(geo_dir)))
    return TestClient(app)


def test_catalog_lists_zones_with_kind_and_bbox_without_geometry(client: TestClient) -> None:
    # Given an operational area and a business zone (no world EEZ file)
    # When listing the zones
    body = client.get("/api/v1/zones").json()

    # Then each zone carries its kind and envelope, and the default is the operational area
    assert body["default"] == DEFAULT_ZONE_ID
    assert body["items"] == [
        {
            "id": "hoa-operational-area",
            "name": "HoA",
            "kind": "operational",
            "sovereign": None,
            "bbox": [40, 0, 41, 1],
        },
        {
            "id": "red-sea",
            "name": "Mer Rouge",
            "kind": "business",
            "sovereign": None,
            "bbox": [38, 0, 39, 1],
        },
    ]


def test_zone_returns_its_geojson_feature(client: TestClient) -> None:
    response = client.get("/api/v1/zones/red-sea")

    assert response.status_code == 200
    assert response.json()["geometry"]["type"] == "Polygon"


def test_unknown_zone_is_a_404(client: TestClient) -> None:
    assert client.get("/api/v1/zones/nowhere").status_code == 404


def test_repository_catalog_includes_the_world_eez() -> None:
    # Given the committed config/geo files
    catalog = ZoneCatalog.from_dir(GEO_DIR)

    # When looking up the EEZ around Bab-el-Mandeb
    eez = [z for z in catalog.summaries() if z["kind"] == "eez"]

    # Then the world EEZ are selectable next to the operational area
    assert DEFAULT_ZONE_ID in catalog.features
    assert len(eez) > 250
    assert any(z["name"] == "Djiboutian Exclusive Economic Zone" for z in eez)
