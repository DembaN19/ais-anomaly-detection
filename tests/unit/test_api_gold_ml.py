from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError

from services.api.src.ais_api.main import app, get_session


class _Row:
    def __init__(self, mapping: dict[str, Any]) -> None:
        self._mapping = mapping


class _PgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


class _FakeSession:
    """Answers by table name; a table listed in ``missing`` raises 'undefined table'."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {}
        self.missing: set[str] = set()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> list[_Row]:
        sql = str(statement)
        self.calls.append((sql, params or {}))
        for name in self.missing:
            if f"ml.{name}" in sql:
                raise ProgrammingError("select", {}, _PgError("42P01"))
        for name, rows in self.tables.items():
            if f"ml.{name}" in sql:
                return [_Row(row) for row in rows]
        return []


@pytest.fixture
def session() -> Iterator[_FakeSession]:
    fake = _FakeSession()

    async def override() -> Any:
        yield fake

    app.dependency_overrides[get_session] = override
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_vessels_are_sorted_by_a_whitelisted_dimension(session, client):
    # Given profiles in the ml schema
    session.tables["vessel_risk_profile"] = [{"mmsi": 1, "dark_events": 3}]

    # When listing them by dark activity
    response = client.get("/api/v1/ml/vessels?order=dark&limit=5")

    # Then the order is the dark one and the flagged filter applies by default
    assert response.status_code == 200 and response.json()["items"] == [
        {"mmsi": 1, "dark_events": 3}
    ]
    sql, params = session.calls[0]
    assert "order by dark_hours_total desc" in sql and "where anomaly_iforest_alert_hours" in sql
    assert params == {"limit": 5, "offset": 0}


def test_an_unknown_order_is_rejected_before_any_query(session, client):
    # When asking for a sort key outside the whitelist
    response = client.get("/api/v1/ml/vessels?order=flag;drop")

    # Then nothing reaches the database
    assert response.status_code == 422 and session.calls == []


def test_vessel_detail_keeps_evidence_sections_empty_when_their_table_is_missing(session, client):
    # Given a profile, a match, and no model pinned yet (no scores table)
    session.tables["vessel_risk_profile"] = [{"mmsi": 7, "sanction_matches": 1}]
    session.tables["sanctions_matches"] = [{"match_id": "a", "nature": "sanction"}]
    session.missing = {"vessel_scores_day"}

    # When opening the vessel
    body = client.get("/api/v1/ml/vessels/7").json()

    # Then the profile and the matches come back, the scores are simply empty
    assert body["profile"]["sanction_matches"] == 1
    assert body["matches"] == [{"match_id": "a", "nature": "sanction"}]
    assert body["scores"] == []


def test_vessel_absent_from_the_profile_is_404(session, client):
    assert client.get("/api/v1/ml/vessels/123").status_code == 404


def test_status_is_503_with_a_runbook_hint_before_the_pipeline_ran(session, client):
    # Given no manifest yet
    session.missing = {"dma_ingestion_manifest"}

    # When asking for the progress
    response = client.get("/api/v1/ml/status")

    # Then a 503 says what to run
    assert response.status_code == 503 and "gold-ml-dma" in response.json()["detail"]


def test_kpis_return_items(session, client):
    session.tables["kpi_daily"] = [{"day": "2025-03-01", "vessels_observed": 3315}]
    session.tables["kpi_sanctions"] = [{"nature": "sanction", "vessels": 2}]
    assert client.get("/api/v1/ml/kpi/daily?days=7").json()["items"][0]["vessels_observed"] == 3315
    assert client.get("/api/v1/ml/kpi/sanctions").json()["items"][0]["nature"] == "sanction"
