from __future__ import annotations

import json
from pathlib import Path

from shapely.geometry import Point, shape


class ZoneCatalog:
    def __init__(self, geojson_path: str):
        payload = json.loads(Path(geojson_path).read_text(encoding="utf-8"))
        self.zones = [(f["properties"]["id"], shape(f["geometry"])) for f in payload["features"]]

    def classify(self, latitude: float, longitude: float) -> str | None:
        point = Point(longitude, latitude)
        for zone_id, geometry in self.zones:
            if geometry.covers(point):
                return zone_id
        return None
