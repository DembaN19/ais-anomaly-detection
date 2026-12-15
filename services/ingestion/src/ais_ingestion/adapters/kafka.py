import json
from typing import Any

from aiokafka import AIOKafkaProducer

from libs.ais_common.schemas import AISPosition


class KafkaPublisher:
    def __init__(self, bootstrap_servers: str, topic: str, auth: dict[str, Any] | None = None):
        self.topic = topic
        self.producer = AIOKafkaProducer(
            bootstrap_servers=bootstrap_servers,
            **(auth or {}),
            acks="all",
            enable_idempotence=True,
            compression_type="gzip",
            linger_ms=10,
            key_serializer=lambda x: str(x).encode(),
            value_serializer=lambda x: json.dumps(x).encode(),
        )

    async def start(self) -> None:
        await self.producer.start()

    async def publish(self, event: AISPosition) -> None:
        await self.producer.send_and_wait(
            self.topic,
            key=event.mmsi,
            value=event.model_dump(mode="json"),
        )

    async def close(self) -> None:
        await self.producer.stop()
