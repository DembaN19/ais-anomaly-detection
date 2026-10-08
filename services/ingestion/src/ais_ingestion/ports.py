from collections.abc import AsyncIterator
from typing import Protocol

from libs.ais_common.schemas import AISPosition


class AISProvider(Protocol):
    async def stream(self) -> AsyncIterator[AISPosition]:
        ...


class EventPublisher(Protocol):
    async def start(self) -> None:
        ...

    async def publish(self, event: AISPosition) -> None:
        ...

    async def close(self) -> None:
        ...
