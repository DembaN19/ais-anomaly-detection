import asyncio
import math
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

from libs.ais_common.schemas import AISPosition


class FixtureAISProvider:
    """Synthetic source for local demos and automated tests."""

    def __init__(self, vessels: int = 25, interval_seconds: float = 1.0):
        self.vessels = vessels
        self.interval_seconds = interval_seconds
        self._step = 0

    async def stream(self) -> AsyncIterator[AISPosition]:
        while True:
            now = datetime.now(UTC)
            for index in range(self.vessels):
                phase = (self._step * 0.03) + index
                yield AISPosition(
                    source="fixture",
                    observed_at=now,
                    mmsi=636000100 + index,
                    imo=9100000 + index,
                    vessel_name=f"UTT-DEMO-{index:03d}",
                    latitude=11.10 + 0.55 * math.sin(phase / 5),
                    longitude=42.90 + 1.40 * math.cos(phase / 5),
                    sog_knots=7.0 + (index % 8),
                    cog_deg=float((phase * 20) % 360),
                    heading_deg=int((phase * 20) % 360),
                    vessel_type=70,
                    destination=["DJIBOUTI", "ADEN", "BERBERA", "MOGADISHU"][index % 4],
                    eta=now + timedelta(hours=4 + index % 8),
                    navigational_status=0,
                    draught_m=8.0 + index % 5,
                )
            self._step += 1
            await asyncio.sleep(self.interval_seconds)
