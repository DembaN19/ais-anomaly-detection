from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from libs.ais_common.kafka import auth_kwargs


class Settings(BaseSettings):
    app_env: str = "dev"
    log_level: str = "INFO"
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_topic: str = "ais.positions.v1"
    kafka_dlq_topic: str = "ais.positions.dlq.v1"
    kafka_security_protocol: str = "PLAINTEXT"
    kafka_sasl_username: str | None = None
    kafka_sasl_password: SecretStr | None = None
    fixture_interval_seconds: float = 1.0
    fixture_vessels: int = 25
    geojson_path: str = "./config/geo/horn_of_africa.geojson"
    ais_provider: Literal["fixture", "aisstream"] = "fixture"
    aisstream_api_key: SecretStr | None = None
    aisstream_url: str = "wss://stream.aisstream.io/v0/stream"
    aisstream_silence_timeout_seconds: float = Field(default=600.0, gt=0)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def kafka_auth(self) -> dict:
        """aiokafka authentication arguments."""
        return auth_kwargs(
            self.kafka_security_protocol, self.kafka_sasl_username, self.kafka_sasl_password
        )
