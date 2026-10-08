import json
from redis.asyncio import Redis

from libs.ais_common.schemas import AISPosition


class RedisBus:
    def __init__(self, url: str, channel: str):
        self.redis = Redis.from_url(url, decode_responses=True)
        self.channel = channel

    async def publish(self, event: AISPosition) -> None:
        await self.redis.publish(self.channel, event.model_dump_json())

    async def close(self) -> None:
        await self.redis.aclose()
