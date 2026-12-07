"""Zone configuration of the models (decision D1): one JSON file per zone, no code change.

A model is trained on one zone and stored under that zone; applying it to another zone is
refused unless explicitly allowed, because a model learnt in the Danish straits has never seen
the traffic of another sea.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

_ZONES_RELATIVE = Path("config") / "ml" / "zones"


def zones_dir() -> Path:
    """Folder of the zone files.

    Order: the ``DMA_ZONES_DIR`` environment variable; the repository around this source file;
    the current directory. The package may be installed under site-packages (the CI runs
    ``pip install .``), where the path relative to this file does not reach the repository's
    ``config`` folder; the working directory (the checkout, or ``/opt/ais`` in Airflow) does.

    Returns:
        The folder to read ``<zone_id>.json`` from.
    """
    override = os.environ.get("DMA_ZONES_DIR")
    if override:
        return Path(override)
    candidates = (
        Path(__file__).resolve().parents[5] / _ZONES_RELATIVE,
        Path.cwd() / _ZONES_RELATIVE,
    )
    return next((path for path in candidates if path.is_dir()), candidates[0])


@dataclass(frozen=True)
class Split:
    """A period of days (inclusive)."""

    start: date
    end: date

    def contains(self, day: date) -> bool:
        """Tell whether ``day`` is in the period."""
        return self.start <= day <= self.end


@dataclass(frozen=True)
class ZoneConfig:
    """Everything the models need to know about a zone.

    Attributes:
        zone_id: Identifier, also the folder of the artifacts.
        source: Historical AIS source of the zone.
        bbox: [lon_min, lat_min, lon_max, lat_max] of the observations used.
        weather_sources: Weather sources joined for the zone.
        train: Training period.
        validation: Period used to choose the threshold.
        test: Held-out period, used only for the final report.
        max_rows_per_day: Sampling cap per day of the vessel-hour rows (Isolation Forest).
        max_windows_per_day: Sampling cap per day of the sequence windows (a window is
            ``window`` rows: 500 a day over a year is ~0.7 GB of float64 inputs).
        alert_quantile: Validation quantile of the anomaly score used as alert threshold.
    """

    zone_id: str
    source: str
    bbox: tuple[float, float, float, float]
    weather_sources: tuple[str, ...]
    train: Split
    validation: Split
    test: Split
    max_rows_per_day: int
    alert_quantile: float
    max_windows_per_day: int = 500


def _split(raw: dict) -> Split:
    return Split(date.fromisoformat(raw["start"]), date.fromisoformat(raw["end"]))


def load_zone(zone_id: str, directory: Path | None = None) -> ZoneConfig:
    """Read ``<directory>/<zone_id>.json``.

    Args:
        zone_id: Zone identifier.
        directory: Folder of the zone files (default: see ``zones_dir``).

    Returns:
        The zone configuration.

    Raises:
        ValueError: If the splits overlap or are not in time order (no leakage between them).
    """
    folder = directory if directory is not None else zones_dir()
    raw = json.loads((folder / f"{zone_id}.json").read_text(encoding="utf-8"))
    splits = raw["splits"]
    zone = ZoneConfig(
        zone_id=raw["zone_id"],
        source=raw["source"],
        bbox=tuple(raw["bbox"]),
        weather_sources=tuple(raw.get("weather_sources", ())),
        train=_split(splits["train"]),
        validation=_split(splits["validation"]),
        test=_split(splits["test"]),
        max_rows_per_day=int(raw.get("max_rows_per_day", 20_000)),
        alert_quantile=float(raw.get("alert_quantile", 0.99)),
        max_windows_per_day=int(raw.get("max_windows_per_day", 500)),
    )
    if not (zone.train.end < zone.validation.start and zone.validation.end < zone.test.start):
        raise ValueError(f"{zone_id}: train < validation < test periods must not overlap")
    return zone
