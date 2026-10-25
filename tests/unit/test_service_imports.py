import importlib

import pytest


@pytest.mark.parametrize(
    "module",
    [
        "services.api.src.ais_api.main",
        "services.stream_processor.src.ais_processor.hot_store",
    ],
)
def test_async_sqlalchemy_services_import_without_error(module: str) -> None:
    # SQLAlchemy 2.1 n'installe plus greenlet par défaut : sans l'extra [asyncio],
    # ces modules lèvent ImportError dès le démarrage du service.
    importlib.import_module(module)
