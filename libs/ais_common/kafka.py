"""Kafka client authentication shared by the producers and consumers."""

from __future__ import annotations

from typing import Any

from pydantic import SecretStr


def auth_kwargs(protocol: str, username: str | None, password: SecretStr | None) -> dict[str, Any]:
    """aiokafka keyword arguments for the configured security protocol.

    Args:
        protocol: KAFKA_SECURITY_PROTOCOL ("PLAINTEXT" for tests, "SASL_PLAINTEXT" or
            "SASL_SSL" in the platform).
        username: SASL user.
        password: SASL password.

    Returns:
        The arguments to pass to AIOKafkaProducer / AIOKafkaConsumer.

    Raises:
        ValueError: If a SASL protocol is chosen without credentials.
    """
    if not protocol.upper().startswith("SASL"):
        return {"security_protocol": protocol.upper()}
    if not username or password is None:
        raise ValueError(f"{protocol} needs KAFKA_SASL_USERNAME and KAFKA_SASL_PASSWORD")
    return {
        "security_protocol": protocol.upper(),
        "sasl_mechanism": "PLAIN",
        "sasl_plain_username": username,
        "sasl_plain_password": password.get_secret_value(),
    }
