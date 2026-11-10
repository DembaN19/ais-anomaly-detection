import logging
import os
from datetime import datetime
from typing import Any

import structlog
from prometheus_client import Counter, Gauge, Histogram

EVENTS_RECEIVED = Counter("ais_events_received_total", "AIS events received", ["source"])
EVENTS_PUBLISHED = Counter("ais_events_published_total", "AIS events published")
EVENTS_INVALID = Counter("ais_events_invalid_total", "AIS events rejected")
EVENTS_FAILED = Counter("ais_events_failed_total", "AIS events failed", ["consumer"])
DB_UPSERTS = Counter("ais_hot_upserts_total", "Hot store upserts")
WS_CLIENTS = Gauge("ais_websocket_clients", "Connected websocket clients")
INGESTION_LATENCY = Histogram("ais_ingestion_latency_seconds", "Observed -> ingested latency")
API_LATENCY = Histogram("ais_api_request_duration_seconds", "API request duration", ["path"])


def add_local_timestamp(_logger: Any, _method: str, event: dict[str, Any]) -> dict[str, Any]:
    """Stamp a log event with the local time (TZ env) and its explicit UTC offset.

    structlog's TimeStamper gives either UTC or a naive local time; an offset keeps
    Paris-time logs unambiguous across DST changes.

    Args:
        _logger: Unused structlog logger.
        _method: Unused log method name.
        event: The event dict being processed.

    Returns:
        The event dict with an ISO 8601 "timestamp", e.g. 2026-11-10T10:28:17.865+01:00.
    """
    event["timestamp"] = datetime.now().astimezone().isoformat(timespec="milliseconds")
    return event


def configure_logging() -> None:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=getattr(logging, level, logging.INFO), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            add_local_timestamp,
            structlog.processors.JSONRenderer(),
        ]
    )
