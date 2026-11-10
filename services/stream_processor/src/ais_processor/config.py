from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_topic: str = "ais.positions.v1"
    kafka_dlq_topic: str = "ais.positions.dlq.v1"
    kafka_group_hot: str = "ais-hot-state"
    kafka_group_bronze: str = "ais-bronze-writer"
    database_url: str = "postgresql+asyncpg://ais:ais@localhost:5432/ais"
    redis_url: str = "redis://localhost:6379/0"
    redis_channel: str = "ais.positions"
    storage_backend: str = "local"
    storage_uri: str = "/data/bronze"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
