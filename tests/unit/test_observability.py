import time
from collections.abc import Iterator
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from libs.ais_common.observability import add_local_timestamp


@pytest.fixture
def paris_tz(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Run the test with the process local timezone set to Europe/Paris."""
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("paris_tz")
def test_log_timestamp_is_local_time_with_explicit_offset() -> None:
    # Given a process configured for Europe/Paris
    # When a log event is timestamped
    event = add_local_timestamp(None, "info", {"event": "x"})

    # Then the timestamp is Paris local time and carries its UTC offset
    stamp = datetime.fromisoformat(event["timestamp"])
    expected_offset = datetime.now(ZoneInfo("Europe/Paris")).utcoffset()
    assert stamp.utcoffset() == expected_offset
