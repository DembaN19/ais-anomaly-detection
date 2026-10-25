from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AISPosition(BaseModel):
    """Canonical internal AIS event. Versioned externally as ais.positions.v1."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    event_id: UUID = Field(default_factory=uuid4)
    source: str = Field(min_length=1, max_length=80)
    observed_at: datetime
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    mmsi: int = Field(ge=100_000_000, le=999_999_999)
    imo: int | None = Field(default=None, ge=1)
    vessel_name: str | None = Field(default=None, max_length=120)

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    sog_knots: float | None = Field(default=None, ge=0, le=102.2)
    cog_deg: float | None = Field(default=None, ge=0, lt=360)
    heading_deg: int | None = Field(default=None, ge=0, le=511)

    vessel_type: int | None = Field(default=None, ge=0, le=99)
    destination: str | None = Field(default=None, max_length=120)
    eta: datetime | None = None
    # ITU-R M.1371 navigational status (0-14; 15 "undefined" is mapped to None).
    navigational_status: int | None = Field(default=None, ge=0, le=14)
    draught_m: float | None = Field(default=None, gt=0, le=25.5)

    @field_validator("observed_at", "ingested_at", "eta")
    @classmethod
    def normalize_timezone(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class VesselCurrent(AISPosition):
    updated_at: datetime


class KPIResponse(BaseModel):
    active_vessels: int
    average_speed_knots: float | None
    vessels_with_destination: int
    stale_vessels: int
    freshness_seconds: float | None
