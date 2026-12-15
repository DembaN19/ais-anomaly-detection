import pytest
from pydantic import SecretStr

from libs.ais_common.kafka import auth_kwargs


@pytest.mark.parametrize(
    ("protocol", "expected"),
    [
        ("PLAINTEXT", {"security_protocol": "PLAINTEXT"}),
        ("sasl_plaintext", {"security_protocol": "SASL_PLAINTEXT", "sasl_mechanism": "PLAIN",
                            "sasl_plain_username": "ais", "sasl_plain_password": "pw"}),
    ],
    ids=["tests-without-auth", "platform-sasl"],
)  # fmt: skip
def test_kafka_clients_authenticate_with_the_configured_protocol(
    protocol: str, expected: dict[str, str]
) -> None:
    # Given a security protocol and credentials
    # When the client arguments are built
    # Then SASL carries the user and the password
    assert auth_kwargs(protocol, "ais", SecretStr("pw")) == expected


def test_sasl_without_credentials_is_refused() -> None:
    with pytest.raises(ValueError, match="KAFKA_SASL_PASSWORD"):
        auth_kwargs("SASL_PLAINTEXT", "ais", None)
