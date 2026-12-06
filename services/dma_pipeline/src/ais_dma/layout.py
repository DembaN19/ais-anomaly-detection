"""Object keys of the three layers, under one root (bucket or local directory)."""

from __future__ import annotations

from datetime import date


def bronze_key(root: str, day: date) -> str:
    """Key of the original ZIP of a day (never modified after download)."""
    return f"{root}/bronze_dma/{day:%Y}/aisdk-{day:%Y-%m-%d}.zip"


def silver_key(root: str, day: date) -> str:
    """Key of the cleaned positions of a day."""
    return f"{root}/silver_dma/date={day:%Y-%m-%d}/part.parquet"


def gold_key(root: str, day: date) -> str:
    """Key of the observation-level Gold ML features of a day."""
    return f"{root}/gold_ml/ais_features/date={day:%Y-%m-%d}/part.parquet"


def gold_vessel_day_key(root: str, day: date) -> str:
    """Key of the per-vessel daily aggregates of a day."""
    return f"{root}/gold_ml/vessel_day/date={day:%Y-%m-%d}/part.parquet"


def gold_state_key(root: str, day: date) -> str:
    """Key of the last message of every vessel seen up to ``day`` (hand-over to the next day)."""
    return f"{root}/gold_ml/state/last_seen/date={day:%Y-%m-%d}/part.parquet"


def events_key(root: str, kind: str, day: date) -> str:
    """Key of the events of a kind ("dark", "sts" or "identity") detected on a day."""
    return f"{root}/gold_ml/events/{kind}/date={day:%Y-%m-%d}/part.parquet"


def identity_state_key(root: str, day: date) -> str:
    """Key of the last known identity of every vessel up to ``day``."""
    return f"{root}/gold_ml/state/identity/date={day:%Y-%m-%d}/part.parquet"
