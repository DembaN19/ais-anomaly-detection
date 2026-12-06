"""Settings of the DMA Gold ML pipeline, read from the environment.

Nothing about the DMA archive location is hard-coded: the base URL and the file-name pattern
must be checked against the real listing (``cli verify-source``) and set in the environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date

DEFAULT_START = date(2025, 1, 1)


@dataclass(frozen=True)
class DmaSettings:
    """Configuration of one pipeline run.

    Attributes:
        base_url: Directory URL of the DMA archives (DMA_BASE_URL), None until verified.
        archive_pattern: File name of a day's archive, relative to ``base_url``.
        start_date: First day of the history (inclusive).
        backend: Storage backend: "local", "s3" or "minio".
        storage_uri: Local directory, or "s3://bucket" holding bronze_dma/silver_dma/gold_ml.
        database_url: SQLAlchemy URL of the Postgres holding the manifest and the aggregates.
        source_tz: Time zone of the CSV timestamps (to be confirmed against the DMA documentation).
        gap_threshold_s: Silence between two messages from which an AIS gap is flagged.
        jump_speed_knots: Calculated speed from which a position jump is flagged.
        vessel_mobile_types: "Type of mobile" values kept in Gold.
        sts_bin_s: Time resolution of the STS candidate detector, in seconds.
        sts_max_distance_m: Largest distance between two vessels counted as close.
        sts_max_sog_kn: Largest speed over ground of both vessels counted as slow.
        sts_min_duration_s: Shortest sustained proximity reported as a candidate.
        tmp_dir: Directory for the temporary download, None for the system default.
    """

    base_url: str | None = None
    archive_pattern: str = "aisdk-{day:%Y-%m-%d}.zip"
    start_date: date = DEFAULT_START
    backend: str = "minio"
    storage_uri: str = "s3://ais"
    database_url: str | None = None
    source_tz: str = "UTC"
    gap_threshold_s: int = 3600
    jump_speed_knots: float = 50.0
    vessel_mobile_types: tuple[str, ...] = ("Class A", "Class B")
    sts_bin_s: int = 600
    sts_max_distance_m: float = 500.0
    sts_max_sog_kn: float = 3.0
    sts_min_duration_s: int = 3600
    tmp_dir: str | None = None

    @classmethod
    def from_env(cls) -> DmaSettings:
        """Build the settings from DMA_* variables and DATABASE_URL.

        Returns:
            The settings, with defaults for every unset variable.
        """
        env = os.environ.get
        defaults = cls()
        return cls(
            base_url=env("DMA_BASE_URL") or None,
            archive_pattern=env("DMA_ARCHIVE_PATTERN", defaults.archive_pattern),
            start_date=date.fromisoformat(env("DMA_START_DATE", defaults.start_date.isoformat())),
            backend=env("DMA_STORAGE_BACKEND", defaults.backend),
            storage_uri=env("DMA_STORAGE_URI", defaults.storage_uri),
            database_url=env("DATABASE_URL") or None,
            source_tz=env("DMA_SOURCE_TZ", defaults.source_tz),
            gap_threshold_s=int(env("DMA_GAP_THRESHOLD_SECONDS", defaults.gap_threshold_s)),
            jump_speed_knots=float(env("DMA_JUMP_SPEED_KNOTS", defaults.jump_speed_knots)),
            sts_bin_s=int(env("DMA_STS_BIN_SECONDS", defaults.sts_bin_s)),
            sts_max_distance_m=float(env("DMA_STS_MAX_DISTANCE_M", defaults.sts_max_distance_m)),
            sts_max_sog_kn=float(env("DMA_STS_MAX_SOG_KNOTS", defaults.sts_max_sog_kn)),
            sts_min_duration_s=int(
                env("DMA_STS_MIN_DURATION_SECONDS", defaults.sts_min_duration_s)
            ),
            tmp_dir=env("DMA_TMP_DIR") or None,
        )
