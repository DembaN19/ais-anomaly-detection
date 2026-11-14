"""Build config/geo/world_eez.geojson from the Marine Regions World EEZ GeoPackage.

Source: Flanders Marine Institute (2023). Maritime Boundaries Geodatabase: Maritime
Boundaries and Exclusive Economic Zones (200NM), version 12. https://doi.org/10.14284/632
(CC-BY 4.0). Download "World_EEZ_v12_20231025_gpkg" from https://www.marineregions.org/.

The raw file is 160 MB; the geometries are simplified so the result can be served to the
web map and loaded by the services. Simplified boundaries are for display and filtering,
not for legal use.

Usage:
    uv run python scripts/build_world_eez.py ~/Downloads/World_EEZ_v12_20231025_gpkg/eez_v12.gpkg
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import shapely
from shapely import wkb
from shapely.geometry import MultiPolygon, Polygon, mapping
from shapely.geometry.base import BaseGeometry

DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "config/geo/world_eez.geojson"
ATTRIBUTION = (
    "Flanders Marine Institute (2023). Maritime Boundaries Geodatabase, version 12. "
    "https://www.marineregions.org/ https://doi.org/10.14284/632 (CC-BY 4.0)"
)
# Envelope size in bytes, by the 3-bit envelope indicator of the GeoPackage header.
_ENVELOPE_BYTES = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}


def gpkg_to_geometry(blob: bytes) -> BaseGeometry:
    """Decode a GeoPackage geometry blob (header + envelope + WKB).

    Args:
        blob: The value of a GeoPackage geometry column.

    Returns:
        The shapely geometry.

    Raises:
        ValueError: If the blob is not a GeoPackage geometry.
    """
    if blob[:2] != b"GP":
        raise ValueError("not a GeoPackage geometry blob")
    flags = blob[3]
    envelope = _ENVELOPE_BYTES[(flags >> 1) & 0b111]
    return wkb.loads(bytes(blob[8 + envelope :]))


def drop_small_holes(geometry: BaseGeometry, min_hole_area: float) -> BaseGeometry:
    """Remove the interior rings (islands cut out of the zone) smaller than a threshold.

    An EEZ excludes every island it surrounds; those rings make most of the file size and
    no vessel position falls on land, so small ones are filled for display and filtering.

    Args:
        geometry: A Polygon or MultiPolygon.
        min_hole_area: Smallest hole kept, in square degrees.

    Returns:
        The geometry without its small holes.
    """
    polygons = list(geometry.geoms) if isinstance(geometry, MultiPolygon) else [geometry]
    kept = [
        Polygon(p.exterior, [r for r in p.interiors if Polygon(r).area >= min_hole_area])
        for p in polygons
    ]
    return MultiPolygon(kept) if len(kept) > 1 else kept[0]


def _round_coords(value: Any, ndigits: int) -> Any:
    """Round every coordinate of nested GeoJSON coordinate lists (float noise only).

    Args:
        value: GeoJSON coordinates, at any nesting depth.
        ndigits: Decimals kept.

    Returns:
        The same structure with rounded numbers.
    """
    if isinstance(value, (list, tuple)):
        if value and isinstance(value[0], (int, float)):
            return [round(c, ndigits) for c in value]
        return [_round_coords(v, ndigits) for v in value]
    return value


@dataclass(frozen=True)
class Simplification:
    """How much detail is dropped from the source geometries."""

    tolerance: float = 0.02  # Douglas-Peucker, degrees (~2 km)
    ndigits: int = 3  # coordinate decimals (~100 m)
    min_hole_area: float = 0.05  # square degrees (~600 km2 at the equator)


def _polygonal(geometry: BaseGeometry) -> BaseGeometry:
    """Keep only the polygon parts of a geometry repaired by make_valid.

    Args:
        geometry: Any geometry.

    Returns:
        A Polygon or MultiPolygon (empty when nothing polygonal is left).
    """
    if isinstance(geometry, (Polygon, MultiPolygon)):
        return geometry
    parts: list[Polygon] = []
    for part in getattr(geometry, "geoms", []):
        if isinstance(part, Polygon):
            parts.append(part)
        elif isinstance(part, MultiPolygon):
            parts.extend(part.geoms)
    return MultiPolygon(parts)


def simplify_geometry(geometry: BaseGeometry, options: Simplification) -> BaseGeometry:
    """Lighten an EEZ geometry while keeping it valid.

    Snapping to the coordinate grid is done by GEOS, not by rounding the GeoJSON numbers:
    plain rounding makes thin parts self-intersect, which breaks point-in-polygon tests.

    Args:
        geometry: Source Polygon or MultiPolygon.
        options: Simplification settings.

    Returns:
        A valid Polygon or MultiPolygon.
    """
    geometry = drop_small_holes(geometry, options.min_hole_area)
    geometry = geometry.simplify(options.tolerance, preserve_topology=True)
    geometry = shapely.set_precision(shapely.make_valid(geometry), 10**-options.ndigits)
    return _polygonal(geometry)


def build_feature(row: sqlite3.Row, options: Simplification) -> dict[str, Any] | None:
    """Turn one EEZ row into a simplified GeoJSON feature.

    Args:
        row: A row of the eez_v12 table.
        options: Simplification settings.

    Returns:
        The feature, or None when the geometry vanishes after simplification.
    """
    geometry = simplify_geometry(gpkg_to_geometry(row["geom"]), options)
    if geometry.is_empty:
        return None
    minx, miny, maxx, maxy = geometry.bounds
    geojson = mapping(geometry)
    return {
        "type": "Feature",
        "properties": {
            "id": f"eez-{row['MRGID']}",
            "name": row["GEONAME"],
            "kind": "eez",
            "pol_type": row["POL_TYPE"],
            "territory": row["TERRITORY1"],
            "sovereign": row["SOVEREIGN1"],
            "iso_ter": row["ISO_TER1"],
            "iso_sov": row["ISO_SOV1"],
            "area_km2": row["AREA_KM2"],
            "bbox": [round(minx, 3), round(miny, 3), round(maxx, 3), round(maxy, 3)],
        },
        "geometry": {
            "type": geojson["type"],
            "coordinates": _round_coords(geojson["coordinates"], options.ndigits),
        },
    }


def build(source: Path, options: Simplification) -> dict[str, Any]:
    """Read every EEZ of the GeoPackage.

    Args:
        source: Path of eez_v12.gpkg.
        options: Simplification settings.

    Returns:
        A FeatureCollection sorted by zone name.
    """
    connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute("SELECT * FROM eez_v12").fetchall()
    finally:
        connection.close()
    features = [f for row in rows if (f := build_feature(row, options))]
    features.sort(key=lambda f: f["properties"]["name"])
    return {"type": "FeatureCollection", "attribution": ATTRIBUTION, "features": features}


def main() -> None:
    """Command-line entry point."""
    defaults = Simplification()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("source", type=Path, help="path to eez_v12.gpkg")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--tolerance", type=float, default=defaults.tolerance)
    parser.add_argument("--ndigits", type=int, default=defaults.ndigits)
    parser.add_argument("--min-hole-area", type=float, default=defaults.min_hole_area)
    args = parser.parse_args()

    options = Simplification(args.tolerance, args.ndigits, args.min_hole_area)
    collection = build(args.source, options)
    args.output.write_text(json.dumps(collection, separators=(",", ":")), encoding="utf-8")
    size_mb = args.output.stat().st_size / 1e6
    print(f"{len(collection['features'])} EEZ -> {args.output} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
