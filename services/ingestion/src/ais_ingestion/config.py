from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "dev"
    log_level: str = "INFO"
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_topic: str = "ais.positions.v1"
    kafka_dlq_topic: str = "ais.positions.dlq.v1"
    fixture_interval_seconds: float = 1.0
    fixture_vessels: int = 25
    geojson_path: str = "./config/geo/horn_of_africa.geojson"
    ais_provider: Literal["fixture", "aisstream"] = "fixture"
    aisstream_api_key: SecretStr | None = None
    aisstream_url: str = "wss://stream.aisstream.io/v0/stream"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
