import logging
import os

import structlog
from prometheus_client import Counter, Histogram, Gauge

EVENTS_RECEIVED = Counter("ais_events_received_total", "AIS events received", ["source"])
EVENTS_PUBLISHED = Counter("ais_events_published_total", "AIS events published")
EVENTS_INVALID = Counter("ais_events_invalid_total", "AIS events rejected")
EVENTS_FAILED = Counter("ais_events_failed_total", "AIS events failed", ["consumer"])
DB_UPSERTS = Counter("ais_hot_upserts_total", "Hot store upserts")
WS_CLIENTS = Gauge("ais_websocket_clients", "Connected websocket clients")
INGESTION_LATENCY = Histogram("ais_ingestion_latency_seconds", "Observed -> ingested latency")
API_LATENCY = Histogram("ais_api_request_duration_seconds", "API request duration", ["path"])


def configure_logging() -> None:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=getattr(logging, level, logging.INFO), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ]
    )
