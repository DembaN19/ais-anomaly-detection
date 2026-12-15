from pydantic import Field, SecretStr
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
    # "production" turns on the startup checks and hides the interactive docs.
    app_env: str = "development"
    # Shared secret the web proxy adds to every request (X-Internal-Token); None in development.
    internal_token: SecretStr | None = Field(default=None, validation_alias="API_INTERNAL_TOKEN")
    ws_max_clients: int = 500
    # Clients only listen: anything larger than this from them is abuse.
    ws_max_message_bytes: int = 1024

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def cors_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]
