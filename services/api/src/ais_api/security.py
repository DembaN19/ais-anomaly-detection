"""Security controls of the API: production checks, proxy token, headers, WebSocket admission.

In production the API is reached only through the web proxy, which authenticates users and
adds ``X-Internal-Token``: a request without it (someone who found a way around the proxy) is
refused. Health probes stay open for the orchestrator.
"""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable

from fastapi import Request, WebSocket
from starlette.responses import JSONResponse, Response

from .config import Settings

INTERNAL_TOKEN_HEADER = "x-internal-token"
# Probes and the Prometheus scrape; the web proxy forwards neither.
OPEN_PATHS = ("/health/", "/metrics")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
# WebSocket close codes (RFC 6455): policy violation, message too big, try again later.
POLICY_VIOLATION, TOO_BIG, TRY_LATER = 1008, 1009, 1013


class InsecureConfigurationError(RuntimeError):
    """The settings are not acceptable for a production deployment."""


def check_production(settings: Settings) -> None:
    """Refuse to start in production with an insecure configuration.

    Args:
        settings: API settings.

    Raises:
        InsecureConfigurationError: If the proxy token is missing or short, a CORS origin is a
            wildcard or plain HTTP, or the database URL still uses the development password.
    """
    if not settings.is_production:
        return
    problems = []
    token = settings.internal_token.get_secret_value() if settings.internal_token else ""
    if len(token) < 32:
        problems.append("API_INTERNAL_TOKEN must hold at least 32 characters")
    if any(o == "*" or o.startswith("http://") for o in settings.cors_list):
        problems.append("CORS_ORIGINS must list https origins only")
    if ":ais@" in settings.database_url:
        problems.append("DATABASE_URL still uses the development password")
    if problems:
        raise InsecureConfigurationError("; ".join(problems))


def token_matches(settings: Settings, presented: str | None) -> bool:
    """Whether a request carries the proxy token (always true when none is configured).

    Args:
        settings: API settings.
        presented: Value of the X-Internal-Token header.

    Returns:
        True if the request may proceed.
    """
    if settings.internal_token is None:
        return True
    expected = settings.internal_token.get_secret_value().encode()
    return hmac.compare_digest(expected, (presented or "").encode())


Next = Callable[[Request], Awaitable[Response]]


def http_guard(settings: Settings) -> Callable[[Request, Next], Awaitable[Response]]:
    """Middleware: proxy token on every route but the health probes, security headers on all.

    Args:
        settings: API settings.

    Returns:
        The middleware function.
    """

    async def guard(request: Request, call_next: Next) -> Response:
        open_path = request.url.path.startswith(OPEN_PATHS)
        presented = request.headers.get(INTERNAL_TOKEN_HEADER)
        if not open_path and not token_matches(settings, presented):
            response: Response = JSONResponse({"detail": "forbidden"}, status_code=403)
        else:
            response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    return guard


def websocket_refusal(settings: Settings, websocket: WebSocket, clients: int) -> int | None:
    """Why a WebSocket must be refused before it is accepted, as a close code.

    Args:
        settings: API settings.
        websocket: The incoming connection.
        clients: Connections already open.

    Returns:
        A close code, or None to accept.
    """
    if not token_matches(settings, websocket.headers.get(INTERNAL_TOKEN_HEADER)):
        return POLICY_VIOLATION
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in settings.cors_list:
        return POLICY_VIOLATION  # cross-site WebSocket hijacking
    if clients >= settings.ws_max_clients:
        return TRY_LATER
    return None
