from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.src.ais_api.config import Settings
from services.api.src.ais_api.security import (
    POLICY_VIOLATION,
    TRY_LATER,
    InsecureConfigurationError,
    check_production,
    http_guard,
    websocket_refusal,
)

TOKEN = "t" * 40
PROD = {
    "app_env": "production",
    "API_INTERNAL_TOKEN": TOKEN,
    "cors_origins": "https://ais.example.org",
    "database_url": "postgresql+asyncpg://ais_api:s3cret@postgres/ais",
}


def _settings(**values: object) -> Settings:
    """Settings built from explicit values only (the local .env is ignored)."""
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"API_INTERNAL_TOKEN": "short"}, "API_INTERNAL_TOKEN"),
        ({"cors_origins": "*"}, "CORS_ORIGINS"),
        ({"cors_origins": "http://ais.example.org"}, "CORS_ORIGINS"),
        ({"database_url": "postgresql+asyncpg://ais:ais@postgres/ais"}, "development password"),
    ],
    ids=["short-token", "wildcard-origin", "http-origin", "default-password"],
)
def test_production_refuses_to_start_with_an_insecure_setting(
    change: dict[str, str], problem: str
) -> None:
    # Given a production configuration with one insecure value
    settings = _settings(**(PROD | change))
    # When it is checked at startup
    # Then the API refuses to start and says why
    with pytest.raises(InsecureConfigurationError, match=problem):
        check_production(settings)


def test_a_secure_production_configuration_starts() -> None:
    check_production(_settings(**PROD))


def _guarded_app(settings: Settings) -> TestClient:
    """A one-route app behind the HTTP guard."""
    app = FastAPI()
    app.middleware("http")(http_guard(settings))

    @app.get("/api/v1/kpis")
    def kpis() -> dict[str, int]:
        return {"ok": 1}

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    return TestClient(app)


@pytest.mark.parametrize(
    ("path", "headers", "status"),
    [
        ("/api/v1/kpis", {}, 403),
        ("/api/v1/kpis", {"X-Internal-Token": "wrong"}, 403),
        ("/api/v1/kpis", {"X-Internal-Token": TOKEN}, 200),
        ("/health/live", {}, 200),
    ],
    ids=["no-token", "wrong-token", "proxy-token", "health-open"],
)
def test_requests_that_bypass_the_proxy_are_refused(
    path: str, headers: dict[str, str], status: int
) -> None:
    # Given an API that expects the proxy token
    client = _guarded_app(_settings(**PROD))
    # When a request arrives with or without it
    response = client.get(path, headers=headers)
    # Then only the proxy (or a health probe) gets through, and headers are hardened
    assert response.status_code == status
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize(
    ("headers", "clients", "code"),
    [
        ({"x-internal-token": TOKEN, "origin": "https://ais.example.org"}, 0, None),
        ({"x-internal-token": TOKEN, "origin": "https://evil.example"}, 0, POLICY_VIOLATION),
        ({"origin": "https://ais.example.org"}, 0, POLICY_VIOLATION),
        ({"x-internal-token": TOKEN, "origin": "https://ais.example.org"}, 2, TRY_LATER),
    ],
    ids=["accepted", "foreign-origin", "no-token", "full"],
)
def test_websockets_are_admitted_from_the_site_only_and_within_capacity(
    headers: dict[str, str], clients: int, code: int | None
) -> None:
    # Given a hub limited to two clients
    settings = _settings(**(PROD | {"ws_max_clients": 2}))
    # When a connection asks to join
    refusal = websocket_refusal(settings, SimpleNamespace(headers=headers), clients)
    # Then it is accepted only from the site, through the proxy, with room left
    assert refusal == code
