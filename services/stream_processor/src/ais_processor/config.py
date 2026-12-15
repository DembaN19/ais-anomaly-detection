from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from libs.ais_common.kafka import auth_kwargs


class Settings(BaseSettings):
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_topic: str = "ais.positions.v1"
    kafka_dlq_topic: str = "ais.positions.dlq.v1"
    kafka_security_protocol: str = "PLAINTEXT"
    kafka_sasl_username: str | None = None
    kafka_sasl_password: SecretStr | None = None
    kafka_group_hot: str = "ais-hot-state"
    kafka_group_bronze: str = "ais-bronze-writer"
    database_url: str = "postgresql+asyncpg://ais:ais@localhost:5432/ais"
    redis_url: str = "redis://localhost:6379/0"
    redis_channel: str = "ais.positions"
    storage_backend: str = "local"
    storage_uri: str = "/data/bronze"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def kafka_auth(self) -> dict:
        """aiokafka authentication arguments."""
        return auth_kwargs(
            self.kafka_security_protocol, self.kafka_sasl_username, self.kafka_sasl_password
        )
