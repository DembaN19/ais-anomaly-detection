"""Settings of the DMA Gold ML pipeline, read from the environment.

The archive location defaults to the public DMA bucket as verified on 2026-12-03 (listing of
699 days, ``docs/cdc-v2/01-sources.md``): one ZIP per day at the root of the bucket, except
2025-01-01 .. 2025-02-26 which sit under a ``2025/`` prefix. Every value can be overridden
from the environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date

DEFAULT_START = date(2025, 1, 1)
# Path-style HTTPS: the bucket name has dots, so the virtual-host name fails TLS validation.
DMA_BUCKET_URL = "https://s3.eu-central-1.amazonaws.com/aisdata.ais.dk"
# Declared AIS types never taken as STS candidates: tugs, pilots, fishing, rescue, harbour and
# offshore service, leisure. The type is declared, not checked against a registry.
SERVICE_SHIP_TYPES = (
    "Tug", "Towing", "Towing long/wide", "Pilot", "Port tender", "SAR", "Fishing", "Dredging",
    "Diving", "Law enforcement", "Military", "Anti-pollution", "Medical", "Pleasure", "Sailing",
)  # fmt: skip


def _optional_date(value: str | None, default: date | None) -> date | None:
    """Parse an ISO date; an empty string means "none", an unset variable the default."""
    if value is None:
        return default
    return date.fromisoformat(value) if value.strip() else None


def _names(value: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    """Parse a comma-separated list; an unset variable gives the default, "" an empty tuple."""
    if value is None:
        return default
    return tuple(name.strip() for name in value.split(",") if name.strip())


def _bbox(
    value: str | None, default: tuple[float, float, float, float] | None
) -> tuple[float, float, float, float] | None:
    """Parse "lon_min,lat_min,lon_max,lat_max"; unset gives the default, "" no bbox.

    Raises:
        ValueError: If the value has not four numbers.
    """
    if value is None:
        return default
    if not value.strip():
        return None
    numbers = tuple(float(part) for part in value.split(","))
    if len(numbers) != 4:
        raise ValueError(f"DMA_WEATHER_BBOX needs 4 numbers, got {value!r}")
    return numbers  # type: ignore[return-value]


def _secure_url(url: str | None, allow_http: str | None) -> str | None:
    """The archive URL, refused in clear HTTP unless DMA_ALLOW_HTTP=true (local test servers).

    Args:
        url: DMA_BASE_URL or the default.
        allow_http: Value of DMA_ALLOW_HTTP.

    Returns:
        The URL unchanged.

    Raises:
        ValueError: If the URL is plain HTTP and HTTP is not allowed: the training data could
            be altered in transit.
    """
    if url and url.lower().startswith("http://") and (allow_http or "").lower() != "true":
        raise ValueError(f"DMA_BASE_URL must use https ({url}); DMA_ALLOW_HTTP=true for a test")
    return url


@dataclass(frozen=True)
class DmaSettings:
    """Configuration of one pipeline run.

    Attributes:
        base_url: Directory URL of the DMA archives (DMA_BASE_URL).
        archive_pattern: File name of a day's archive, relative to ``base_url``.
        legacy_pattern: File name used up to ``legacy_until`` (older days under a year prefix).
        legacy_until: Last day published under ``legacy_pattern`` (inclusive), None for never.
        keep_detail: Keep the Silver, observation-level Gold and joined weather partitions of
            complete days. Off by default (decision of 2026-12-06): only the compact outputs
            are kept, a day is replayed from the archive if its detail is needed again.
        keep_archives: Also store the original ZIP in the object store. Off by default
            (decision D3: the archives are re-downloadable and checked by their SHA-256).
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
        sts_max_sync_s: Largest time between the two real positions of a bin.
        sts_max_heading_diff_deg: Largest deviation from parallel or antiparallel headings.
        sts_min_aligned_share: Share of the bins with known headings that must be aligned.
        sts_max_distance_std_m: Largest standard deviation of the distance over the event.
        sts_max_bearing_std_deg: Largest circular standard deviation of the relative bearing.
        sts_max_jump_share: Share of position jumps above which an MMSI is taken as shared.
        sts_service_ship_types: Declared AIS ship types never counted as STS candidates.
        sts_max_stationary_share: Share of bins declared "Moored" above which a candidate is
            excluded (kept, score lowered).
        sts_bunker_max_length_m: Longest small vessel of a bunkering (about 5 000 GT).
        sts_bunker_max_duration_s: Longest bunkering.
        sts_draught_change_m: Smallest draught change counted as evidence of a transfer.
        sts_dark_window_s: Time around a candidate in which an AIS gap is counted as evidence.
        sts_port_cell_deg: Cell size of the port areas found from moored vessels.
        sts_port_min_moored: Distinct moored vessels that make a cell a port area.
        tmp_dir: Directory for the temporary download, None for the system default.
        weather_sources: Open-Meteo sources joined to Gold ("era5", "marine"); empty disables.
        weather_grid_deg: Grid step of the weather cells, in degrees (ERA5 native 0.25).
        weather_bbox: (lon_min, lat_min, lon_max, lat_max): the weather is asked only for the
            cells inside it, and the observations outside keep ``<source>_missing`` without
            making the day partial (the free Open-Meteo quota counts every location asked).
            Default: the bbox of the ``danish_waters`` model zone plus 0.5 degree, so that a
            vessel-hour kept by the zone filter (on its mean position) has the weather of all its
            observations. None asks every cell with observations (DMA_WEATHER_BBOX="").
        weather_cache_only: Join only the cached weather, never ask Open-Meteo: replays the
            weather of days already enriched without spending quota (DMA_WEATHER_CACHE_ONLY).
        weather_api_url: Base URL of the Open-Meteo server asked, such as the self-hosted
            ``http://open-meteo:8080`` of the stack (no quota, same values); empty asks the
            public API (DMA_WEATHER_API_URL).
        weather_lag_days: Publication delay: all-null hours more recent than this are refetched.
        weather_refresh_days: How far back the daily run re-enriches days with partial weather.
        referential_sources: Sanctions / vessel lists snapshotted (see ``referentials``).
        risk_window_days: Window of the per-vessel profile and of the KPIs refreshed daily.
        model_zone: Zone whose models score the days (``config/ml/zones/<zone>.json``).
        iforest_version: Pinned Isolation Forest version, None to skip it.
        sequence_version: Pinned sequence-model version, None to skip it.
        iforest_sha256: SHA-256 of the pinned forest file (``cli models`` prints it).
        sequence_sha256: SHA-256 of the pinned sequence-model file.
        require_model_digest: Refuse a pinned version without its SHA-256 (production).
    """

    base_url: str | None = DMA_BUCKET_URL
    archive_pattern: str = "aisdk-{day:%Y-%m-%d}.zip"
    legacy_pattern: str = "{day:%Y}/aisdk-{day:%Y-%m-%d}.zip"
    legacy_until: date | None = date(2025, 2, 26)
    keep_archives: bool = False
    keep_detail: bool = False
    start_date: date = DEFAULT_START
    backend: str = "minio"
    storage_uri: str = "s3://ais"
    database_url: str | None = None
    source_tz: str = "UTC"
    gap_threshold_s: int = 3600
    jump_speed_knots: float = 50.0
    vessel_mobile_types: tuple[str, ...] = ("Class A", "Class B")
    sts_bin_s: int = 600
    sts_max_distance_m: float = 300.0
    sts_max_sog_kn: float = 2.0
    sts_min_duration_s: int = 4 * 3600
    sts_max_sync_s: int = 300
    sts_max_heading_diff_deg: float = 20.0
    sts_min_aligned_share: float = 0.8
    sts_max_distance_std_m: float = 50.0
    sts_max_bearing_std_deg: float = 20.0
    sts_max_jump_share: float = 0.05
    sts_service_ship_types: tuple[str, ...] = SERVICE_SHIP_TYPES
    sts_max_stationary_share: float = 0.5
    sts_bunker_max_length_m: float = 100.0
    sts_bunker_max_duration_s: int = 12 * 3600
    sts_draught_change_m: float = 0.3
    sts_dark_window_s: int = 6 * 3600
    sts_port_cell_deg: float = 0.01
    sts_port_min_moored: int = 3
    tmp_dir: str | None = None
    weather_sources: tuple[str, ...] = ("era5", "marine")
    weather_grid_deg: float = 0.25
    weather_bbox: tuple[float, float, float, float] | None = (2.5, 53.0, 17.5, 59.5)
    weather_cache_only: bool = False
    weather_api_url: str = ""
    weather_lag_days: int = 10
    weather_refresh_days: int = 14
    referential_sources: tuple[str, ...] = ("uk_fcdo", "us_ofac_sdn", "opensanctions_maritime")
    model_zone: str = "danish_waters"
    risk_window_days: int = 30
    iforest_version: str | None = None
    sequence_version: str | None = None
    iforest_sha256: str | None = None
    sequence_sha256: str | None = None
    require_model_digest: bool = False

    @classmethod
    def from_env(cls) -> DmaSettings:
        """Build the settings from DMA_* variables and DATABASE_URL.

        Returns:
            The settings, with defaults for every unset variable.
        """
        env = os.environ.get
        defaults = cls()
        return cls(
            base_url=_secure_url(env("DMA_BASE_URL") or defaults.base_url, env("DMA_ALLOW_HTTP")),
            archive_pattern=env("DMA_ARCHIVE_PATTERN", defaults.archive_pattern),
            legacy_pattern=env("DMA_ARCHIVE_LEGACY_PATTERN", defaults.legacy_pattern),
            legacy_until=_optional_date(env("DMA_ARCHIVE_LEGACY_UNTIL"), defaults.legacy_until),
            keep_archives=env("DMA_KEEP_ARCHIVES", "false").lower() in {"1", "true", "yes"},
            keep_detail=env("DMA_KEEP_DETAIL", "false").lower() in {"1", "true", "yes"},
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
            sts_max_sync_s=int(env("DMA_STS_MAX_SYNC_SECONDS", defaults.sts_max_sync_s)),
            sts_max_heading_diff_deg=float(
                env("DMA_STS_MAX_HEADING_DIFF_DEG", defaults.sts_max_heading_diff_deg)
            ),
            sts_min_aligned_share=float(
                env("DMA_STS_MIN_ALIGNED_SHARE", defaults.sts_min_aligned_share)
            ),
            sts_max_distance_std_m=float(
                env("DMA_STS_MAX_DISTANCE_STD_M", defaults.sts_max_distance_std_m)
            ),
            sts_max_bearing_std_deg=float(
                env("DMA_STS_MAX_BEARING_STD_DEG", defaults.sts_max_bearing_std_deg)
            ),
            sts_max_jump_share=float(env("DMA_STS_MAX_JUMP_SHARE", defaults.sts_max_jump_share)),
            sts_service_ship_types=_names(
                env("DMA_STS_SERVICE_SHIP_TYPES"), defaults.sts_service_ship_types
            ),
            sts_max_stationary_share=float(
                env("DMA_STS_MAX_STATIONARY_SHARE", defaults.sts_max_stationary_share)
            ),
            sts_bunker_max_length_m=float(
                env("DMA_STS_BUNKER_MAX_LENGTH_M", defaults.sts_bunker_max_length_m)
            ),
            sts_bunker_max_duration_s=int(
                env("DMA_STS_BUNKER_MAX_DURATION_SECONDS", defaults.sts_bunker_max_duration_s)
            ),
            sts_draught_change_m=float(
                env("DMA_STS_DRAUGHT_CHANGE_M", defaults.sts_draught_change_m)
            ),
            sts_dark_window_s=int(env("DMA_STS_DARK_WINDOW_SECONDS", defaults.sts_dark_window_s)),
            sts_port_cell_deg=float(env("DMA_STS_PORT_CELL_DEG", defaults.sts_port_cell_deg)),
            sts_port_min_moored=int(env("DMA_STS_PORT_MIN_MOORED", defaults.sts_port_min_moored)),
            tmp_dir=env("DMA_TMP_DIR") or None,
            weather_sources=tuple(
                name.strip()
                for name in env("DMA_WEATHER_SOURCES", ",".join(defaults.weather_sources)).split(
                    ","
                )
                if name.strip()
            ),
            weather_grid_deg=float(env("DMA_WEATHER_GRID_DEG", defaults.weather_grid_deg)),
            weather_bbox=_bbox(env("DMA_WEATHER_BBOX"), defaults.weather_bbox),
            weather_cache_only=env("DMA_WEATHER_CACHE_ONLY", "false").lower() == "true",
            weather_api_url=env("DMA_WEATHER_API_URL", defaults.weather_api_url),
            weather_lag_days=int(env("DMA_WEATHER_LAG_DAYS", defaults.weather_lag_days)),
            referential_sources=_names(
                env("DMA_REFERENTIAL_SOURCES"), defaults.referential_sources
            ),
            model_zone=env("DMA_MODEL_ZONE", defaults.model_zone),
            risk_window_days=int(env("DMA_RISK_WINDOW_DAYS", defaults.risk_window_days)),
            iforest_version=env("DMA_IFOREST_VERSION") or None,
            sequence_version=env("DMA_SEQUENCE_VERSION") or None,
            iforest_sha256=env("DMA_IFOREST_SHA256") or None,
            sequence_sha256=env("DMA_SEQUENCE_SHA256") or None,
            require_model_digest=env("DMA_REQUIRE_MODEL_DIGEST", "false").lower() == "true",
            weather_refresh_days=int(
                env("DMA_WEATHER_REFRESH_DAYS", defaults.weather_refresh_days)
            ),
        )
