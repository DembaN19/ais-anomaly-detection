from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from libs.ais_common.schemas import AISPosition


def event(**kwargs):
    payload = dict(
        source="test", observed_at=datetime.now(UTC), mmsi=636123456, latitude=11.5, longitude=43.2
    )
    payload.update(kwargs)
    return AISPosition(**payload)


def test_valid_event():
    assert event().mmsi == 636123456


def test_latitude_range():
    with pytest.raises(ValidationError):
        event(latitude=91)


def test_timezone_normalized():
    value = event().observed_at
    assert value.tzinfo is not None
