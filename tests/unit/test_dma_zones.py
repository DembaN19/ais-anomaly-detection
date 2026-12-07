from pathlib import Path

from services.dma_pipeline.src.ais_dma.ml import zones

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_ZONES = REPO_ROOT / "config" / "ml" / "zones"


def test_zones_dir_can_be_set_by_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("DMA_ZONES_DIR", str(tmp_path))
    assert zones.zones_dir() == tmp_path


def test_zones_dir_is_found_when_the_package_is_installed_away_from_the_repository(
    monkeypatch, tmp_path
):
    """CI runs ``pip install .``: ``__file__`` is then under site-packages, not the checkout."""
    installed = tmp_path / "site-packages/services/dma_pipeline/src/ais_dma/ml/zones.py"
    monkeypatch.setattr(zones, "__file__", str(installed))
    monkeypatch.delenv("DMA_ZONES_DIR", raising=False)
    monkeypatch.chdir(REPO_ROOT)
    assert zones.zones_dir().resolve() == REPO_ZONES.resolve()


def test_load_zone_reads_the_default_folder_from_the_checkout(monkeypatch):
    monkeypatch.delenv("DMA_ZONES_DIR", raising=False)
    monkeypatch.chdir(REPO_ROOT)
    zone = zones.load_zone("danish_waters")
    assert zone.zone_id == "danish_waters" and zone.train.end < zone.validation.start
