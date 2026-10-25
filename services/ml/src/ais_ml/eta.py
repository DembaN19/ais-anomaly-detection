from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .geo import haversine_km


@dataclass(frozen=True)
class ETAPrediction:
    mmsi: int
    destination: str
    distance_km: float
    eta: datetime


def estimate_eta(
    mmsi: int,
    lat: float,
    lon: float,
    speed_knots: float,
    destination: str,
    destination_lat: float,
    destination_lon: float,
) -> ETAPrediction:
    if speed_knots <= 0:
        raise ValueError("speed_knots must be > 0")
    distance_km = haversine_km(lat, lon, destination_lat, destination_lon)
    hours = distance_km / (speed_knots * 1.852)
    return ETAPrediction(mmsi, destination, distance_km, datetime.now(UTC) + timedelta(hours=hours))
