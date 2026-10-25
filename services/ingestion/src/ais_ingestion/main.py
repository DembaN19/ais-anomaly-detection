import asyncio

import structlog
from prometheus_client import start_http_server

from libs.ais_common.observability import (
    EVENTS_INVALID,
    EVENTS_PUBLISHED,
    EVENTS_RECEIVED,
    INGESTION_LATENCY,
    configure_logging,
)

from .adapters.fixture import FixtureAISProvider
from .adapters.kafka import KafkaPublisher
from .config import Settings

logger = structlog.get_logger()


async def run() -> None:
    configure_logging()
    settings = Settings()
    start_http_server(9100)

    provider = FixtureAISProvider(settings.fixture_vessels, settings.fixture_interval_seconds)
    publisher = KafkaPublisher(settings.kafka_bootstrap_servers, settings.kafka_topic)
    await publisher.start()
    try:
        async for event in provider.stream():
            try:
                EVENTS_RECEIVED.labels(source=event.source).inc()
                if event.observed_at.tzinfo is not None:
                    INGESTION_LATENCY.observe(
                        max(0, (event.ingested_at - event.observed_at).total_seconds())
                    )
                await publisher.publish(event)
                EVENTS_PUBLISHED.inc()
            except Exception:
                EVENTS_INVALID.inc()
                logger.exception("ingestion_publish_failed", mmsi=event.mmsi)
                await asyncio.sleep(1)
    finally:
        await publisher.close()


if __name__ == "__main__":
    asyncio.run(run())
