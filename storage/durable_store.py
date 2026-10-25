from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from libs.ais_common.schemas import AISPosition


class DurableStore(Protocol):
    async def append_batch(self, events: Sequence[AISPosition]) -> None:
        ...
