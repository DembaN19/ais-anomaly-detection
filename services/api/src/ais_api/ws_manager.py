from __future__ import annotations

import asyncio

import structlog
from fastapi import WebSocket
from redis.asyncio import Redis

from libs.ais_common.observability import WS_CLIENTS

logger = structlog.get_logger()


class WebSocketHub:
    def __init__(self, redis_url: str, channel: str):
        self.redis = Redis.from_url(redis_url, decode_responses=True)
        self.channel = channel
        self.clients: set[WebSocket] = set()
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._fanout())

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
        await self.redis.aclose()

    async def add(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        WS_CLIENTS.set(len(self.clients))

    async def remove(self, ws: WebSocket) -> None:
        self.clients.discard(ws)
        WS_CLIENTS.set(len(self.clients))

    async def _fanout(self) -> None:
        pubsub = self.redis.pubsub()
        await pubsub.subscribe(self.channel)
        try:
            while not self._stop.is_set():
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if not message:
                    await asyncio.sleep(0.05)
                    continue
                payload = message["data"]
                dead: list[WebSocket] = []
                for ws in self.clients:
                    try:
                        await ws.send_text(payload)
                    except Exception:
                        dead.append(ws)
                for ws in dead:
                    await self.remove(ws)
        finally:
            await pubsub.unsubscribe(self.channel)
            await pubsub.close()
