"""Fixtures of the DMA pipeline tests: a fake DMA + Open-Meteo server and a local context."""

from datetime import timedelta

import httpx
import pytest
import sqlalchemy as sa
from dma_fakes import START, Server

from services.dma_pipeline.src.ais_dma import pipeline
from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import open_store
from services.dma_pipeline.src.ais_dma.manifest import Manifest


@pytest.fixture
def server():
    return Server({START + timedelta(days=i) for i in range(3)})


@pytest.fixture
def ctx(tmp_path, server):
    settings = DmaSettings(
        base_url="http://dma.test/data",
        start_date=START,
        backend="local",
        storage_uri=str(tmp_path / "store"),
        database_url=f"sqlite:///{tmp_path / 'm.db'}",
        tmp_dir=str(tmp_path),
        keep_detail=True,  # most tests inspect the detail partitions; purge has its own tests
    )
    filesystem, root = open_store(settings.backend, settings.storage_uri)
    engine = sa.create_engine(settings.database_url)
    manifest = Manifest(engine)
    manifest.ensure()
    client = httpx.Client(transport=httpx.MockTransport(server))
    # The archive days are recent: a partial weather can still be completed by the daily run
    today = START + timedelta(days=3)
    return pipeline.Context(settings, filesystem, root, manifest, engine, client, today=today)
