import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
import websockets
from pydantic import ValidationError

from libs.ais_common.schemas import AISPosition

logger = structlog.get_logger()

SOURCE = "aisstream"
POSITION_TYPES = ("PositionReport", "StandardClassBPositionReport")
STATIC_TYPE = "ShipStaticData"

# Sentinel values meaning "not available" in ITU-R M.1371.
SOG_UNAVAILABLE = 102.3
COG_UNAVAILABLE = 360.0
LAT_UNAVAILABLE = 91.0
LON_UNAVAILABLE = 181.0
NAV_STATUS_UNDEFINED = 15

# aisstream time_utc looks like "2024-05-01 12:00:00.123456789 +0000 UTC" (nanoseconds).
_TIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:\.(\d+))?")

BoundingBox = list[list[float]]


@dataclass(frozen=True)
class StaticInfo:
    """Voyage data from ShipStaticData, merged into later position reports."""

    imo: int | None
    vessel_name: str | None
    vessel_type: int | None
    destination: str | None
    eta: dict[str, int] | None
    draught_m: float | None


def bounding_box_from_geojson(path: str | Path) -> BoundingBox:
    """Compute the envelope of every feature in a GeoJSON file.

    Args:
        path: GeoJSON FeatureCollection path.

    Returns:
        The box as ``[[lat_min, lon_min], [lat_max, lon_max]]``, aisstream's format.
    """
    data = json.loads(Path(path).read_text())
    points: list[tuple[float, float]] = []
    for feature in data["features"]:
        _collect_points(feature["geometry"]["coordinates"], points)
    lons = [lon for lon, _ in points]
    lats = [lat for _, lat in points]
    return [[min(lats), min(lons)], [max(lats), max(lons)]]


def _collect_points(coords: Any, points: list[tuple[float, float]]) -> None:
    """Flatten nested GeoJSON coordinates into (lon, lat) points.

    Args:
        coords: A position or any nesting level of positions.
        points: Accumulator, extended in place.
    """
    if isinstance(coords[0], int | float):
        points.append((float(coords[0]), float(coords[1])))
        return
    for item in coords:
        _collect_points(item, points)


def parse_time_utc(value: str | None) -> datetime:
    """Parse aisstream's ``time_utc``, falling back to now when missing or malformed.

    Args:
        value: Raw ``MetaData.time_utc`` string.

    Returns:
        A timezone-aware UTC datetime, truncated to microseconds.
    """
    match = _TIME_RE.match(value or "")
    if not match:
        return datetime.now(UTC)
    base, fraction = match.groups()
    parsed = datetime.strptime(base, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    if fraction:
        parsed = parsed.replace(microsecond=int(fraction[:6].ljust(6, "0")))
    return parsed


def _clean_text(value: Any) -> str | None:
    """Strip AIS '@' padding and blanks.

    Args:
        value: Raw text field.

    Returns:
        The cleaned text, or None when empty or not a string.
    """
    if not isinstance(value, str):
        return None
    text = value.replace("@", " ").strip()
    return text or None


def resolve_eta(eta: dict[str, int] | None, now: datetime) -> datetime | None:
    """Turn the year-less AIS ETA into a datetime.

    Args:
        eta: ``{"Month", "Day", "Hour", "Minute"}`` from ShipStaticData.
        now: Reference time used to pick the year.

    Returns:
        The ETA, or None when unset (month/day 0) or invalid.
    """
    if not eta or not eta.get("Month") or not eta.get("Day"):
        return None
    try:
        candidate = datetime(
            now.year,
            eta["Month"],
            eta["Day"],
            eta.get("Hour", 0) % 24,
            eta.get("Minute", 0) % 60,
            tzinfo=UTC,
        )
    except ValueError:
        return None
    # AIS ETA carries no year: a date far in the past means next year (e.g. sent in December).
    if (now - candidate).days > 180:
        candidate = candidate.replace(year=now.year + 1)
    return candidate


class AISStreamProvider:
    """Real-time terrestrial AIS from aisstream.io over WebSocket."""

    def __init__(
        self,
        api_key: str,
        bounding_boxes: list[BoundingBox],
        url: str = "wss://stream.aisstream.io/v0/stream",
        reconnect_max_seconds: float = 60.0,
        silence_timeout_seconds: float = 600.0,
    ):
        self.api_key = api_key
        self.bounding_boxes = bounding_boxes
        self.url = url
        self.reconnect_max_seconds = reconnect_max_seconds
        self.silence_timeout_seconds = silence_timeout_seconds
        self._static: dict[int, StaticInfo] = {}

    def subscription(self) -> dict[str, Any]:
        """Build the first message aisstream expects after connecting.

        Returns:
            The subscription payload (API key, boxes, message types).
        """
        return {
            "APIKey": self.api_key,
            "BoundingBoxes": self.bounding_boxes,
            "FilterMessageTypes": [*POSITION_TYPES, STATIC_TYPE],
        }

    async def stream(self) -> AsyncIterator[AISPosition]:
        """Yield positions forever, reconnecting with exponential backoff.

        aisstream has no SLA and no replay: messages missed while disconnected are lost.
        It can also keep a connection open without sending anything, so a silent one is replaced.

        Yields:
            Validated AIS positions.
        """
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(self.url, compression="deflate") as ws:
                    await ws.send(json.dumps(self.subscription()))
                    logger.info("aisstream_connected", boxes=self.bounding_boxes)
                    backoff = 1.0
                    while True:
                        try:
                            payload = await asyncio.wait_for(
                                ws.recv(), self.silence_timeout_seconds
                            )
                        except TimeoutError:
                            logger.warning(
                                "aisstream_silent", silence_seconds=self.silence_timeout_seconds
                            )
                            break
                        except websockets.ConnectionClosedOK:
                            logger.warning("aisstream_closed")
                            break
                        event = self.handle(payload)
                        if event is not None:
                            yield event
            except (OSError, websockets.WebSocketException) as exc:
                logger.warning("aisstream_disconnected", error=str(exc), retry_in=backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, self.reconnect_max_seconds)

    def handle(self, payload: str | bytes) -> AISPosition | None:
        """Translate one aisstream message.

        Args:
            payload: Raw WebSocket frame.

        Returns:
            A position for position reports, None for static data, errors and junk.
        """
        try:
            message = json.loads(payload)
        except json.JSONDecodeError:
            logger.warning("aisstream_invalid_json")
            return None
        if "error" in message:
            # Bad API key or subscription; the server closes the socket right after.
            logger.error("aisstream_error", error=message["error"])
            return None

        message_type = message.get("MessageType")
        meta = message.get("MetaData", {})
        body = message.get("Message", {}).get(message_type, {})
        if message_type == STATIC_TYPE:
            self._remember_static(meta, body)
            return None
        if message_type in POSITION_TYPES:
            return self._to_position(meta, body)
        return None

    def _remember_static(self, meta: dict[str, Any], body: dict[str, Any]) -> None:
        """Cache voyage data so the next positions of this vessel carry it.

        Args:
            meta: aisstream ``MetaData``.
            body: ShipStaticData message body.
        """
        mmsi = meta.get("MMSI") or body.get("UserID")
        if not mmsi:
            return
        vessel_type = body.get("Type") or 0
        self._static[int(mmsi)] = StaticInfo(
            imo=body.get("ImoNumber") or None,
            vessel_name=_clean_text(body.get("Name")),
            vessel_type=vessel_type if 0 < vessel_type <= 99 else None,
            destination=_clean_text(body.get("Destination")),
            eta=body.get("Eta"),
            # 0 means "not available" for the static draught.
            draught_m=body.get("MaximumStaticDraught") or None,
        )

    def _to_position(self, meta: dict[str, Any], body: dict[str, Any]) -> AISPosition | None:
        """Map a position report to the canonical schema.

        Args:
            meta: aisstream ``MetaData``.
            body: PositionReport or StandardClassBPositionReport body.

        Returns:
            The position, or None when coordinates are unavailable or validation fails.
        """
        latitude = body.get("Latitude", meta.get("latitude"))
        longitude = body.get("Longitude", meta.get("longitude"))
        if latitude is None or longitude is None:
            return None
        if latitude == LAT_UNAVAILABLE or longitude == LON_UNAVAILABLE:
            return None

        mmsi = int(meta.get("MMSI") or body.get("UserID") or 0)
        observed_at = parse_time_utc(meta.get("time_utc"))
        sog = body.get("Sog")
        cog = body.get("Cog")
        # Class B reports carry no navigational status.
        nav_status = body.get("NavigationalStatus")
        static = self._static.get(mmsi)
        try:
            return AISPosition(
                source=SOURCE,
                observed_at=observed_at,
                mmsi=mmsi,
                imo=static.imo if static else None,
                vessel_name=(static and static.vessel_name) or _clean_text(meta.get("ShipName")),
                latitude=latitude,
                longitude=longitude,
                sog_knots=None if sog is None or sog >= SOG_UNAVAILABLE else sog,
                cog_deg=None if cog is None or cog >= COG_UNAVAILABLE else cog,
                heading_deg=body.get("TrueHeading"),
                vessel_type=static.vessel_type if static else None,
                destination=static.destination if static else None,
                eta=resolve_eta(static.eta, observed_at) if static else None,
                navigational_status=None if nav_status == NAV_STATUS_UNDEFINED else nav_status,
                draught_m=static.draught_m if static else None,
            )
        except ValidationError as exc:
            logger.warning("aisstream_invalid_position", mmsi=mmsi, errors=exc.error_count())
            return None
