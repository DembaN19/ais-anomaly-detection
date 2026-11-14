from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://ais:ais@localhost:5432/ais"
    redis_url: str = "redis://localhost:6379/0"
    redis_channel: str = "ais.positions"
    cors_origins: str = "http://localhost:5173"
    # Schema built by dbt; interpolated in SQL, hence the identifier pattern.
    analytics_schema: str = Field(default="analytics", pattern=r"^[a-z_][a-z0-9_]*$")
    # Zone GeoJSON files (operational area, business zones, world EEZ).
    geo_dir: str = "config/geo"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def cors_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]
