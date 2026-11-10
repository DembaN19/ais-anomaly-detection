import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from libs.ais_common.schemas import AISPosition
from services.stream_processor.src.ais_processor import bronze_writer


@dataclass
class _Message:
    value: bytes
    offset: int


class _FakeConsumer:
    """Kafka consumer double: serves one poll of messages, then empty polls."""

    def __init__(self, messages: list[_Message], stop: asyncio.Event, max_polls: int) -> None:
        self._pending = messages
        self._stop = stop
        self._polls_left = max_polls
        self.commits = 0

    async def getmany(self, timeout_ms: int, max_records: int) -> dict[str, list[_Message]]:
        self._polls_left -= 1
        if self._polls_left <= 0:
            self._stop.set()
        records, self._pending = self._pending, []
        return {"tp": records}

    async def commit(self) -> None:
        self.commits += 1


class _FakeStore:
    """Store double that fails the first `failures` writes."""

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.written: list[AISPosition] = []

    async def append_batch(self, events: Sequence[AISPosition]) -> None:
        if self.failures:
            self.failures -= 1
            raise OSError("disk unavailable")
        self.written.extend(events)


def _message(offset: int) -> _Message:
    """Build a Kafka message carrying a valid AIS position.

    Args:
        offset: The message offset.

    Returns:
        The message.
    """
    event = AISPosition(
        source="aisstream",
        observed_at=datetime(2026, 11, 10, 8, tzinfo=UTC),
        mmsi=227000000,
        latitude=43.3,
        longitude=5.37,
    )
    return _Message(value=event.model_dump_json().encode(), offset=offset)


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the age-based flush and the retry delay immediate."""
    monkeypatch.setattr(bronze_writer, "_FLUSH_INTERVAL_S", 0.0)
    monkeypatch.setattr(bronze_writer, "_RETRY_DELAY_S", 0.0)


async def test_flushes_partial_batch_when_no_new_message_arrives() -> None:
    # Given a batch far below the size threshold and then an idle topic
    stop = asyncio.Event()
    consumer = _FakeConsumer([_message(0), _message(1)], stop, max_polls=3)
    store = _FakeStore()

    # When consuming
    await bronze_writer._consume(store, consumer, stop)  # type: ignore[arg-type]

    # Then the events are persisted and committed without waiting for more traffic
    assert len(store.written) == 2
    assert consumer.commits == 1


async def test_skips_invalid_message_and_keeps_valid_ones() -> None:
    # Given an undecodable message between two valid ones
    stop = asyncio.Event()
    bad = _Message(value=json.dumps({"mmsi": "oops"}).encode(), offset=1)
    consumer = _FakeConsumer([_message(0), bad, _message(2)], stop, max_polls=1)
    store = _FakeStore()

    # When consuming
    await bronze_writer._consume(store, consumer, stop)  # type: ignore[arg-type]

    # Then only the valid events are persisted
    assert len(store.written) == 2


async def test_retries_write_without_committing_until_storage_recovers() -> None:
    # Given a store failing twice
    stop = asyncio.Event()
    consumer = _FakeConsumer([_message(0)], stop, max_polls=1)
    store = _FakeStore(failures=2)

    # When consuming
    await bronze_writer._consume(store, consumer, stop)  # type: ignore[arg-type]

    # Then the event is eventually written once and committed once
    assert len(store.written) == 1
    assert consumer.commits == 1
