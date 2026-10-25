from dataclasses import dataclass


@dataclass(frozen=True)
class MotionAnomaly:
    mmsi: int
    reason: str
    severity: str


def detect_speed_jump(
    mmsi: int,
    previous_speed: float | None,
    current_speed: float | None,
    threshold_knots: float = 15.0,
) -> MotionAnomaly | None:
    if previous_speed is None or current_speed is None:
        return None
    delta = abs(current_speed - previous_speed)
    if delta >= threshold_knots:
        return MotionAnomaly(mmsi, f"speed jump {delta:.1f} kn", "high")
    return None
