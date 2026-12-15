from __future__ import annotations

import asyncio
import json

import structlog
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from prometheus_client import start_http_server
from sqlalchemy.ext.asyncio import create_async_engine

from libs.ais_common.observability import DB_UPSERTS, EVENTS_FAILED, configure_logging
from libs.ais_common.schemas import AISPosition

from .config import Settings
from .hot_store import HotStore
from .redis_bus import RedisBus
from .zone_catalog import ZoneCatalog

logger = structlog.get_logger()


async def run() -> None:
    configure_logging()
    settings = Settings()
    start_http_server(9101)
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    store = HotStore(engine)
    bus = RedisBus(settings.redis_url, settings.redis_channel)
    zones = ZoneCatalog("/opt/ais/config/geo/zones.geojson")

    consumer = AIOKafkaConsumer(
        settings.kafka_topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=settings.kafka_group_hot,
        **settings.kafka_auth,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    dlq = AIOKafkaProducer(
        bootstrap_servers=settings.kafka_bootstrap_servers, acks="all", **settings.kafka_auth
    )

    await consumer.start()
    await dlq.start()
    try:
        async for message in consumer:
            try:
                payload = json.loads(message.value)
                event = AISPosition.model_validate(payload)
                zone_id = zones.classify(event.latitude, event.longitude)
                await store.upsert(event, zone_id=zone_id)
                await bus.publish(event)
                DB_UPSERTS.inc()
                await consumer.commit()
            except Exception as exc:
                EVENTS_FAILED.labels(consumer="hot-state").inc()
                logger.exception("hot_state_event_failed", offset=message.offset, error=str(exc))
                try:
                    await dlq.send_and_wait(
                        settings.kafka_dlq_topic,
                        key=message.key,
                        value=message.value,
                        headers=[("error", str(exc).encode())],
                    )
                    await consumer.commit()
                except Exception:
                    # Ne surtout pas commit si même la DLQ est indisponible.
                    await asyncio.sleep(2)
    finally:
        await dlq.stop()
        await consumer.stop()
        await bus.close()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
