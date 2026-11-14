import importlib.util
import sqlite3
import struct
import sys
from pathlib import Path
from types import ModuleType

import pytest
from shapely.geometry import Point, Polygon

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/build_world_eez.py"


def _load_script() -> ModuleType:
    """Import scripts/build_world_eez.py (scripts/ is not a package).

    Returns:
        The module.
    """
    spec = importlib.util.spec_from_file_location("build_world_eez", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclasses look the module up in sys.modules while it executes.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


eez = _load_script()


def _gpkg_blob(geometry: Polygon, envelope: bool = True) -> bytes:
    """Encode a geometry as a GeoPackage blob (little-endian, srs 4326).

    Args:
        geometry: Geometry to encode.
        envelope: Whether to write the optional XY envelope.

    Returns:
        The blob.
    """
    flags = 0b0000_0011 if envelope else 0b0000_0001  # envelope XY + little endian
    header = b"GP" + bytes([0, flags]) + struct.pack("<i", 4326)
    env = struct.pack("<4d", *geometry.bounds) if envelope else b""
    return header + env + geometry.wkb


@pytest.mark.parametrize("envelope", [True, False])
def test_gpkg_to_geometry_skips_header_and_envelope(envelope: bool) -> None:
    square = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])

    assert eez.gpkg_to_geometry(_gpkg_blob(square, envelope)).equals(square)


def test_gpkg_to_geometry_rejects_other_blobs() -> None:
    with pytest.raises(ValueError, match="GeoPackage"):
        eez.gpkg_to_geometry(b"\x01\x02\x03")


def test_small_island_holes_are_filled_and_large_ones_kept() -> None:
    # Given a zone with a small and a large island cut out
    small = [(1, 1), (1.1, 1), (1.1, 1.1), (1, 1.1)]
    large = [(3, 3), (6, 3), (6, 6), (3, 6)]
    zone = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)], [small, large])

    # When dropping holes under 1 square degree
    result = eez.drop_small_holes(zone, min_hole_area=1.0)

    # Then a vessel position on the small island's spot is inside, the large one is not
    assert result.contains(Point(1.05, 1.05))
    assert not result.contains(Point(4, 4))


def test_build_writes_one_valid_feature_per_eez(tmp_path: Path) -> None:
    # Given a GeoPackage with one EEZ
    source = tmp_path / "eez.gpkg"
    with sqlite3.connect(source) as connection:
        connection.execute(
            "CREATE TABLE eez_v12 (geom BLOB, MRGID INT, GEONAME TEXT, POL_TYPE TEXT,"
            " TERRITORY1 TEXT, SOVEREIGN1 TEXT, ISO_TER1 TEXT, ISO_SOV1 TEXT, AREA_KM2 INT)"
        )
        zone = Polygon([(43.0, 11.0), (44.0, 11.0), (44.0, 12.5), (43.0, 12.5)])
        connection.execute(
            "INSERT INTO eez_v12 VALUES (?, 8366, 'Djiboutian EEZ', '200NM', 'Djibouti',"
            " 'Djibouti', 'DJI', 'DJI', 7037)",
            (_gpkg_blob(zone),),
        )

    # When building the collection
    collection = eez.build(source, eez.Simplification())

    # Then the feature is identified by its MRGID and carries its envelope
    (feature,) = collection["features"]
    assert feature["properties"]["id"] == "eez-8366"
    assert feature["properties"]["kind"] == "eez"
    assert feature["properties"]["bbox"] == [43.0, 11.0, 44.0, 12.5]
    assert "CC-BY" in collection["attribution"]
