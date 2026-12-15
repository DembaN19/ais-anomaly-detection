from __future__ import annotations

import asyncio
import json
import signal
import time

import structlog
from aiokafka import AIOKafkaConsumer
from prometheus_client import start_http_server
from pydantic import ValidationError

from libs.ais_common.observability import EVENTS_FAILED, configure_logging
from libs.ais_common.schemas import AISPosition
from storage.durable_store import DurableStore
from storage.factory import build_store

from .config import Settings

logger = structlog.get_logger()

_BATCH_SIZE = 250
_FLUSH_INTERVAL_S = 5.0
_POLL_TIMEOUT_MS = 1000
_RETRY_DELAY_S = 2.0


def _parse(raw: bytes, offset: int) -> AISPosition | None:
    """Decode a Kafka message into an AIS position.

    Args:
        raw: The message value.
        offset: The message offset, for logging.

    Returns:
        The position, or None when the message is not a valid event.
    """
    try:
        return AISPosition.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as exc:
        EVENTS_FAILED.labels(consumer="bronze-writer").inc()
        logger.warning("bronze_invalid_event_skipped", offset=offset, error=str(exc))
        return None


async def _flush(store: DurableStore, consumer: AIOKafkaConsumer, batch: list[AISPosition]) -> None:
    """Persist the batch then commit offsets, retrying until the write succeeds.

    Offsets are only committed after a successful write, so nothing is lost; retrying
    in place keeps the batch instead of growing it while storage is down.

    Args:
        store: The durable bronze store.
        consumer: The Kafka consumer whose offsets are committed.
        batch: The positions to persist; cleared once committed.
    """
    while True:
        try:
            await store.append_batch(batch)
            await consumer.commit()
        except Exception as exc:
            EVENTS_FAILED.labels(consumer="bronze-writer").inc()
            logger.exception("bronze_flush_failed", size=len(batch), error=str(exc))
            await asyncio.sleep(_RETRY_DELAY_S)
            continue
        logger.info("bronze_batch_written", size=len(batch))
        batch.clear()
        return


def _install_stop_handlers(stop: asyncio.Event) -> None:
    """Set the stop event on SIGTERM/SIGINT so the pending batch is flushed on shutdown.

    Args:
        stop: The event the consume loop watches.
    """
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)


async def _consume(store: DurableStore, consumer: AIOKafkaConsumer, stop: asyncio.Event) -> None:
    """Batch incoming positions and flush them by size or age until stopped.

    Polling with a timeout lets the age-based flush fire even when no message arrives.

    Args:
        store: The durable bronze store.
        consumer: The started Kafka consumer.
        stop: The event that ends the loop.
    """
    batch: list[AISPosition] = []
    last_flush = time.monotonic()
    try:
        while not stop.is_set():
            records = await consumer.getmany(timeout_ms=_POLL_TIMEOUT_MS, max_records=_BATCH_SIZE)
            for messages in records.values():
                for message in messages:
                    event = _parse(message.value, message.offset)
                    if event is not None:
                        batch.append(event)
            age = time.monotonic() - last_flush
            if len(batch) >= _BATCH_SIZE or (batch and age >= _FLUSH_INTERVAL_S):
                await _flush(store, consumer, batch)
                last_flush = time.monotonic()
    finally:
        if batch:
            await _flush(store, consumer, batch)


async def run() -> None:
    """Consume AIS positions from Kafka and persist them to the bronze store."""
    configure_logging()
    settings = Settings()
    start_http_server(9102)
    consumer = AIOKafkaConsumer(
        settings.kafka_topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=settings.kafka_group_bronze,
        **settings.kafka_auth,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    store = build_store(settings.storage_backend, settings.storage_uri)
    stop = asyncio.Event()
    _install_stop_handlers(stop)

    await consumer.start()
    logger.info("bronze_writer_started", backend=settings.storage_backend, uri=settings.storage_uri)
    try:
        await _consume(store, consumer, stop)
    finally:
        await consumer.stop()


if __name__ == "__main__":
    asyncio.run(run())
