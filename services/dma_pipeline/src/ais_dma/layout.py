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
