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


def weather_cache_key(root: str, source: str, day: date, grid_deg: float) -> str:
    """Key of the cached hourly weather of a source, grid and month of ``day``.

    The grid is in the key: the cells are grid indices, so a cache of another grid would be
    read as wrong positions.
    """
    return f"{root}/bronze_weather/{source}/grid={grid_deg:g}/month={day:%Y-%m}/part.parquet"


def gold_weather_key(root: str, day: date) -> str:
    """Key of the weather joined to every Gold observation of a day."""
    return f"{root}/gold_ml/weather/date={day:%Y-%m-%d}/part.parquet"


def sanctions_matches_key(root: str, day: date) -> str:
    """Key of the matches computed from the identity state of ``day``."""
    return f"{root}/gold_ml/sanctions_matches/date={day:%Y-%m-%d}/part.parquet"


def vessel_hour_key(root: str, day: date) -> str:
    """Key of the vessel-hour features of a day (the models' input)."""
    return f"{root}/gold_ml/vessel_hour/date={day:%Y-%m-%d}/part.parquet"


def scores_key(root: str, day: date) -> str:
    """Key of the anomaly scores of every vessel-hour of a day."""
    return f"{root}/gold_ml/scores/date={day:%Y-%m-%d}/part.parquet"
