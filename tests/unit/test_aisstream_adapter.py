import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from websockets.asyncio.server import ServerConnection, serve

from libs.ais_common.schemas import AISPosition
from services.ingestion.src.ais_ingestion.adapters.aisstream import (
    AISStreamProvider,
    bounding_box_from_geojson,
    parse_time_utc,
    resolve_eta,
)

GEOJSON = Path(__file__).resolve().parents[2] / "config/geo/horn_of_africa.geojson"


def _provider() -> AISStreamProvider:
    return AISStreamProvider(api_key="test-key", bounding_boxes=[[[8.0, 32.0], [32.0, 58.0]]])


def _position(
    message_type: str = "PositionReport", mmsi: int = 636012345, **overrides: object
) -> str:
    body = {
        "UserID": mmsi,
        "Latitude": 11.6,
        "Longitude": 43.1,
        "Sog": 12.4,
        "Cog": 87.5,
        "TrueHeading": 88,
        "NavigationalStatus": 0,
        **overrides,
    }
    return json.dumps(
        {
            "MessageType": message_type,
            "MetaData": {
                "MMSI": mmsi,
                "ShipName": "EVER GIVEN@@@@  ",
                "latitude": 11.6,
                "longitude": 43.1,
                "time_utc": "2026-10-25 09:15:42.123456789 +0000 UTC",
            },
            "Message": {message_type: body},
        }
    )


def _static() -> str:
    return json.dumps(
        {
            "MessageType": "ShipStaticData",
            "MetaData": {"MMSI": 636012345, "time_utc": "2026-10-25 09:10:00 +0000 UTC"},
            "Message": {
                "ShipStaticData": {
                    "UserID": 636012345,
                    "ImoNumber": 9811000,
                    "Name": "EVER GIVEN@@@@",
                    "Type": 70,
                    "Destination": "DJIBOUTI@@@",
                    "Eta": {"Month": 10, "Day": 26, "Hour": 6, "Minute": 30},
                    "MaximumStaticDraught": 11.2,
                }
            },
        }
    )


def test_subscription_carries_key_boxes_and_message_types() -> None:
    # Given a provider
    provider = _provider()

    # When building the subscription
    sub = provider.subscription()

    # Then the key, boxes and position + static types are requested
    assert sub["APIKey"] == "test-key"
    assert sub["BoundingBoxes"] == [[[8.0, 32.0], [32.0, 58.0]]]
    assert set(sub["FilterMessageTypes"]) == {
        "PositionReport",
        "StandardClassBPositionReport",
        "ShipStaticData",
    }


@pytest.mark.parametrize("message_type", ["PositionReport", "StandardClassBPositionReport"])
def test_maps_position_report_to_canonical_schema(message_type: str) -> None:
    # Given a position report
    payload = _position(message_type)

    # When handling it
    event = _provider().handle(payload)

    # Then it becomes an AISPosition with cleaned fields
    assert event is not None
    assert event.source == "aisstream"
    assert event.mmsi == 636012345
    assert event.vessel_name == "EVER GIVEN"
    assert (event.latitude, event.longitude) == (11.6, 43.1)
    assert (event.sog_knots, event.cog_deg, event.heading_deg) == (12.4, 87.5, 88)
    assert event.observed_at == datetime(2026, 10, 25, 9, 15, 42, 123456, tzinfo=UTC)


def test_enriches_positions_with_cached_static_data() -> None:
    # Given a provider that already received the vessel's static data
    provider = _provider()
    assert provider.handle(_static()) is None

    # When a position of that vessel arrives
    event = provider.handle(_position())

    # Then voyage fields are attached
    assert event is not None
    assert event.imo == 9811000
    assert event.vessel_type == 70
    assert event.destination == "DJIBOUTI"
    assert event.eta == datetime(2026, 10, 26, 6, 30, tzinfo=UTC)
    assert event.draught_m == 11.2


def test_unavailable_speed_and_course_become_none() -> None:
    # Given a report with AIS "not available" sentinels
    payload = _position(Sog=102.3, Cog=360.0, TrueHeading=511)

    # When handling it
    event = _provider().handle(payload)

    # Then speed and course are dropped, heading 511 is kept as the schema allows
    assert event is not None
    assert event.sog_knots is None
    assert event.cog_deg is None
    assert event.heading_deg == 511


@pytest.mark.parametrize(
    "payload",
    [
        _position(Latitude=91.0, Longitude=181.0),
        _position(mmsi=12),
        json.dumps({"error": "Api Key Is Not Valid"}),
        json.dumps({"MessageType": "AidsToNavigationReport", "Message": {}}),
        "not json",
    ],
    ids=["unavailable-coords", "invalid-mmsi", "server-error", "other-type", "junk"],
)
def test_skips_messages_that_are_not_valid_positions(payload: str) -> None:
    # Given a message that cannot become a position
    provider = _provider()

    # When handling it / Then nothing is emitted
    assert provider.handle(payload) is None


def test_bounding_box_matches_horn_of_africa_area() -> None:
    # Given the operational area GeoJSON / When computing its envelope
    box = bounding_box_from_geojson(GEOJSON)

    # Then it is [[lat_min, lon_min], [lat_max, lon_max]]
    assert box == [[8.0, 32.0], [32.0, 58.0]]


def test_parse_time_utc_falls_back_to_now_when_malformed() -> None:
    # Given a malformed timestamp / When parsing it
    before = datetime.now(UTC)
    parsed = parse_time_utc("garbage")

    # Then the current time is used
    assert parsed >= before


def test_resolve_eta_rolls_over_to_next_year() -> None:
    # Given a January ETA received in December
    now = datetime(2026, 12, 28, tzinfo=UTC)

    # When resolving it
    eta = resolve_eta({"Month": 1, "Day": 3, "Hour": 12, "Minute": 0}, now)

    # Then it lands next year
    assert eta == datetime(2027, 1, 3, 12, 0, tzinfo=UTC)


def test_resolve_eta_returns_none_when_unset() -> None:
    assert resolve_eta({"Month": 0, "Day": 0, "Hour": 24, "Minute": 60}, datetime.now(UTC)) is None


@pytest.mark.parametrize(
    ("raw_status", "expected"),
    [(0, 0), (5, 5), (7, 7), (15, None)],
    ids=["under-way", "moored", "fishing", "undefined"],
)
def test_maps_navigational_status_with_undefined_as_none(
    raw_status: int, expected: int | None
) -> None:
    # Given a position report with a navigational status
    payload = _position(NavigationalStatus=raw_status)

    # When handling it
    event = _provider().handle(payload)

    # Then the status is kept, 15 ("undefined") becoming None
    assert event is not None
    assert event.navigational_status == expected


def test_class_b_report_has_no_navigational_status() -> None:
    # Given a class B report, which carries no navigational status
    payload = _position("StandardClassBPositionReport", NavigationalStatus=None)

    # When handling it / Then the status is None
    event = _provider().handle(payload)
    assert event is not None
    assert event.navigational_status is None


async def _serve(handler, silence_timeout: float) -> tuple[AISPosition, int]:
    """Stream from a local WebSocket server until the first position."""
    connections = 0

    async def on_connect(ws: ServerConnection) -> None:
        nonlocal connections
        connections += 1
        await ws.recv()  # subscription
        await handler(ws, connections)
        await ws.wait_closed()

    async with serve(on_connect, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        provider = AISStreamProvider(
            api_key="test-key",
            bounding_boxes=[],
            url=f"ws://127.0.0.1:{port}",
            reconnect_max_seconds=0.01,
            silence_timeout_seconds=silence_timeout,
        )
        stream = provider.stream()
        event = await asyncio.wait_for(anext(stream), 10)
        await stream.aclose()
    return event, connections


async def test_reconnects_when_the_connection_stays_silent() -> None:
    async def silent_then_active(ws: ServerConnection, connection: int) -> None:
        if connection > 1:
            await ws.send(_position())

    event, connections = await _serve(silent_then_active, silence_timeout=0.2)

    assert event.mmsi == 636012345
    assert connections == 2


async def test_static_messages_keep_the_connection_open() -> None:
    async def static_then_position(ws: ServerConnection, _: int) -> None:
        for _ in range(5):
            await ws.send(_static())
            await asyncio.sleep(0.2)
        await ws.send(_position())

    # 1 s without any position, but never more than 0.2 s without a message.
    event, connections = await _serve(static_then_position, silence_timeout=0.7)

    assert event.vessel_name == "EVER GIVEN"
    assert connections == 1
