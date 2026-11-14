"""Zone catalog: operational area, business zones and the world EEZ (config/geo)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from shapely.geometry import shape

# (file, kind), in the order of the catalog; a missing file is skipped.
SOURCES: tuple[tuple[str, str], ...] = (
    ("horn_of_africa.geojson", "operational"),
    ("zones.geojson", "business"),
    ("world_eez.geojson", "eez"),
)
DEFAULT_ZONE_ID = "hoa-operational-area"


@dataclass(frozen=True)
class ZoneCatalog:
    """Every selectable zone, with its GeoJSON feature indexed by id."""

    features: dict[str, dict[str, Any]]

    @classmethod
    def from_dir(cls, geo_dir: str | Path) -> ZoneCatalog:
        """Load the zone files of a config/geo directory.

        Args:
            geo_dir: Directory holding the GeoJSON files listed in SOURCES.

        Returns:
            The catalog; ids repeated in a later file are ignored.
        """
        features: dict[str, dict[str, Any]] = {}
        for filename, kind in SOURCES:
            path = Path(geo_dir) / filename
            if not path.exists():
                continue
            for feature in json.loads(path.read_text(encoding="utf-8"))["features"]:
                props = feature["properties"]
                props.setdefault("kind", kind)
                props.setdefault("bbox", [round(v, 3) for v in shape(feature["geometry"]).bounds])
                features.setdefault(props["id"], feature)
        return cls(features)

    def summaries(self) -> list[dict[str, Any]]:
        """List the zones without their geometry, for the zone selector.

        Returns:
            id, name, kind, sovereign and bbox of each zone.
        """
        keys = ("id", "name", "kind", "sovereign", "bbox")
        return [{k: f["properties"].get(k) for k in keys} for f in self.features.values()]


@cache
def load_catalog(geo_dir: str) -> ZoneCatalog:
    """Load the zone catalog of a directory once, shared by the zone and analytics routers.

    Args:
        geo_dir: Directory holding the zone GeoJSON files.

    Returns:
        The catalog.
    """
    return ZoneCatalog.from_dir(geo_dir)


def build_zone_router(geo_dir: str) -> APIRouter:
    """Build the zones router, loading the catalog on first use.

    Args:
        geo_dir: Directory holding the zone GeoJSON files.

    Returns:
        The router, mounted under /api/v1/zones.
    """
    router = APIRouter(prefix="/api/v1/zones", tags=["zones"])

    def catalog() -> ZoneCatalog:
        """Return the shared catalog of geo_dir."""
        return load_catalog(geo_dir)

    @router.get("")
    async def list_zones() -> dict[str, Any]:
        """Catalogue des zones sélectionnables (sans géométrie)."""
        return {"default": DEFAULT_ZONE_ID, "items": catalog().summaries()}

    @router.get("/{zone_id}")
    async def zone(zone_id: str) -> dict[str, Any]:
        """Feature GeoJSON d'une zone."""
        feature = catalog().features.get(zone_id)
        if feature is None:
            raise HTTPException(status_code=404, detail="zone not found")
        return feature

    return router
