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

from .adapters.aisstream import AISStreamProvider, bounding_box_from_geojson
from .adapters.fixture import FixtureAISProvider
from .adapters.kafka import KafkaPublisher
from .config import Settings
from .ports import AISProvider

logger = structlog.get_logger()


def build_provider(settings: Settings) -> AISProvider:
    """Pick the AIS source from ``AIS_PROVIDER``.

    Args:
        settings: Ingestion settings.

    Returns:
        The configured provider.

    Raises:
        RuntimeError: aisstream is selected without an API key.
    """
    if settings.ais_provider == "aisstream":
        if settings.aisstream_api_key is None:
            raise RuntimeError("AISSTREAM_API_KEY is required when AIS_PROVIDER=aisstream")
        return AISStreamProvider(
            api_key=settings.aisstream_api_key.get_secret_value(),
            bounding_boxes=[bounding_box_from_geojson(settings.geojson_path)],
            url=settings.aisstream_url,
            silence_timeout_seconds=settings.aisstream_silence_timeout_seconds,
        )
    return FixtureAISProvider(settings.fixture_vessels, settings.fixture_interval_seconds)


async def run() -> None:
    configure_logging()
    settings = Settings()
    start_http_server(9100)

    provider = build_provider(settings)
    logger.info("ingestion_started", provider=settings.ais_provider)
    publisher = KafkaPublisher(
        settings.kafka_bootstrap_servers, settings.kafka_topic, settings.kafka_auth
    )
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
