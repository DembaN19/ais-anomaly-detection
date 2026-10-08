from __future__ import annotations

import asyncio
import json
from collections import deque
from datetime import datetime, timezone

from aiokafka import AIOKafkaConsumer
from prometheus_client import start_http_server

from libs.ais_common.observability import EVENTS_FAILED, configure_logging
from libs.ais_common.schemas import AISPosition
from storage.factory import build_store
from .config import Settings


async def run() -> None:
    configure_logging()
    settings = Settings()
    start_http_server(9102)
    consumer = AIOKafkaConsumer(
        settings.kafka_topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=settings.kafka_group_bronze,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    store = build_store(settings.storage_backend, settings.storage_uri)

    await consumer.start()
    batch: list[AISPosition] = []
    last_flush = datetime.now(timezone.utc)
    try:
        async for message in consumer:
            try:
                event = AISPosition.model_validate(json.loads(message.value))
                batch.append(event)
                age = (datetime.now(timezone.utc) - last_flush).total_seconds()
                if len(batch) >= 250 or age >= 5:
                    await store.append_batch(batch)
                    await consumer.commit()
                    batch.clear()
                    last_flush = datetime.now(timezone.utc)
            except Exception:
                EVENTS_FAILED.labels(consumer="bronze-writer").inc()
                # Ne pas commit : la partition sera rejouée.
                await asyncio.sleep(1)
    finally:
        if batch:
            await store.append_batch(batch)
            await consumer.commit()
        await consumer.stop()


if __name__ == "__main__":
    asyncio.run(run())
