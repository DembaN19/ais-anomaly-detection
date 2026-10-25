from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from libs.ais_common.schemas import AISPosition
from services.stream_processor.src.ais_processor.hot_store import HotStore


class _RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, _statement: Any, params: dict[str, Any]) -> None:
        self.calls.append(params)


class _FakeEngine:
    def __init__(self) -> None:
        self.conn = _RecordingConnection()

    @asynccontextmanager
    async def begin(self):
        yield self.conn


async def test_upsert_binds_native_types_for_asyncpg() -> None:
    # Given a position with timestamps and an ETA
    event = AISPosition(
        source="aisstream",
        observed_at=datetime(2026, 10, 25, 14, 43, 27, tzinfo=UTC),
        mmsi=428000410,
        latitude=31.88,
        longitude=34.57,
        eta=datetime(2026, 10, 26, 6, 30, tzinfo=UTC),
    )
    engine = _FakeEngine()

    # When upserting it
    await HotStore(engine).upsert(event, zone_id="red-sea")  # type: ignore[arg-type]

    # Then asyncpg receives datetime / UUID objects, not ISO strings
    for params in engine.conn.calls:
        assert isinstance(params["observed_at"], datetime)
        assert isinstance(params["ingested_at"], datetime)
        assert isinstance(params["eta"], datetime)
        assert isinstance(params["event_id"], UUID)
        assert params["zone_id"] == "red-sea"
        assert isinstance(params["payload"], str)
