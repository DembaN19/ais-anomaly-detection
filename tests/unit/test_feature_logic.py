import asyncio

from services.ingestion.src.ais_ingestion.adapters.fixture import FixtureAISProvider


def test_fixture_count() -> None:
    async def run():
        provider = FixtureAISProvider(vessels=3, interval_seconds=0)
        stream = provider.stream()
        events = [await anext(stream) for _ in range(3)]
        await stream.aclose()
        return events

    events = asyncio.run(run())
    assert len(events) == 3
    assert all(event.source == "fixture" for event in events)
