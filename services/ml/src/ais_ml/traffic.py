from collections.abc import Sequence


def moving_average_forecast(
    values: Sequence[float], horizon: int = 6, window: int = 6
) -> list[float]:
    if not values:
        return [0.0] * horizon
    window_values = list(values[-window:])
    level = sum(window_values) / len(window_values)
    return [level] * horizon
