import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError

from services.api.src.ais_api.main import app, get_session


class _Row:
    def __init__(self, mapping: dict[str, Any]) -> None:
        self._mapping = mapping


class _FakeSession:
    """Records queries and returns canned rows, standing in for the database."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, error: Exception | None = None):
        self.rows = rows or []
        self.error = error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> list[_Row]:
        self.calls.append((str(statement), params or {}))
        if self.error:
            raise self.error
        return [_Row(row) for row in self.rows]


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
    # No `with`: the lifespan (Redis hub) is not started.
    return TestClient(app)


def test_dashboard_returns_the_single_summary_row(
    session: _FakeSession, client: TestClient
) -> None:
    # Given the dashboard mart with one row
    session.rows = [{"active_vessels": 19, "vessels_red": 2}]

    # When calling the endpoint
    response = client.get("/api/v1/analytics/dashboard")

    # Then the row is returned as an object, read from the analytics schema
    assert response.status_code == 200
    assert response.json() == {"active_vessels": 19, "vessels_red": 2}
    assert "analytics.mart_dashboard_kpis" in session.calls[0][0]


def test_anomalies_pass_filters_as_bound_parameters(
    session: _FakeSession, client: TestClient
) -> None:
    # Given an anomaly event
    session.rows = [
        {
            "criterion_id": "C06",
            "mmsi": 538000005,
            "started_at": datetime(2026, 10, 25, 10, tzinfo=UTC),
        }
    ]

    # When filtering by criterion, vessel and period
    response = client.get("/api/v1/analytics/anomalies?criterion=C06&mmsi=538000005&hours=48")

    # Then the filters are bound, never interpolated, and dates are serialized
    assert response.status_code == 200
    assert response.json()["items"][0]["started_at"] == "2026-10-25T10:00:00Z"
    sql, params = session.calls[0]
    assert params == {
        "hours": 48,
        "criterion": "C06",
        "mmsi": 538000005,
        "limit": 200,
        "zone_geom": None,
    }
    assert "C06" not in sql


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/analytics/anomalies?criterion=C06;drop",
        "/api/v1/analytics/kpi-events?kpi_id=KPI-X9",
        "/api/v1/analytics/risk-scores?levels=noir",
        "/api/v1/analytics/active-vessels?window=1y",
    ],
    ids=["criterion", "kpi-id", "risk-level", "window"],
)
def test_rejects_invalid_filter_values(session: _FakeSession, client: TestClient, url: str) -> None:
    # Given an invalid filter value / When calling / Then FastAPI rejects it before any query
    assert client.get(url).status_code == 422
    assert session.calls == []


def test_risk_scores_default_to_orange_and_red(session: _FakeSession, client: TestClient) -> None:
    # When listing risk scores without filter
    client.get("/api/v1/analytics/risk-scores")

    # Then only the alert levels are requested
    assert session.calls[0][1]["levels"] == ["orange", "rouge"]


@pytest.mark.parametrize(
    "path",
    [
        "anomalies",
        "kpi-events",
        "risk-scores",
        "active-vessels",
        "port-traffic",
        "destinations",
        "eta",
        "dashboard",
    ],
)
def test_zone_filter_binds_the_zone_geometry(
    session: _FakeSession, client: TestClient, path: str
) -> None:
    # When filtering an endpoint on the Red Sea business zone
    response = client.get(f"/api/v1/analytics/{path}?zone=red-sea")

    # Then the zone polygon is bound as GeoJSON and tested with PostGIS
    assert response.status_code == 200
    sql, params = session.calls[0]
    assert json.loads(params["zone_geom"])["type"] == "Polygon"
    assert "ST_Intersects" in sql


def test_unknown_zone_is_a_404(session: _FakeSession, client: TestClient) -> None:
    # When filtering on a zone missing from the catalog / Then 404 before any query
    assert client.get("/api/v1/analytics/anomalies?zone=nowhere").status_code == 404
    assert session.calls == []


def test_traffic_of_a_business_zone_reads_the_zone_traffic_mart(
    session: _FakeSession, client: TestClient
) -> None:
    # When asking the traffic of a dbt business zone
    client.get("/api/v1/analytics/traffic?zone=red-sea")

    # Then the pre-aggregated mart is filtered on its zone_id
    sql, params = session.calls[0]
    assert "analytics.fct_zone_traffic" in sql
    assert params["zone_id"] == "red-sea"


def test_traffic_of_another_zone_is_recomputed_from_positions(
    session: _FakeSession, client: TestClient
) -> None:
    # When asking the traffic of a zone dbt does not aggregate (an EEZ)
    client.get("/api/v1/analytics/traffic?zone=eez-8352&hours=48")

    # Then it is counted from the positions, prefiltered on the zone envelope
    sql, params = session.calls[0]
    assert "analytics.fct_vessel_position" in sql
    assert params["zone_id"] == "eez-8352"
    assert params["xmin"] < 43.2 < params["xmax"]
    assert params["ymin"] < 11.6 < params["ymax"]


def test_dashboard_of_a_zone_is_recomputed_from_vessel_positions(
    session: _FakeSession, client: TestClient
) -> None:
    # When asking the dashboard of a zone
    client.get("/api/v1/analytics/dashboard?zone=hoa-operational-area")

    # Then the global mart is not read: vessels are placed by their last position
    sql, _ = session.calls[0]
    assert "mart_dashboard_kpis" not in sql
    assert "analytics.dim_vessel" in sql


class _PgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def test_returns_503_when_dbt_tables_do_not_exist(
    session: _FakeSession, client: TestClient
) -> None:
    # Given a database where dbt has not built the analytics schema yet
    session.error = ProgrammingError("select", {}, _PgError("42P01"))

    # When calling an analytics endpoint
    response = client.get("/api/v1/analytics/dashboard")

    # Then a clear 503 points to the Airflow DAG
    assert response.status_code == 503
    assert "ais_transformations" in response.json()["detail"]


def test_other_sql_errors_are_not_reported_as_missing_tables(session: _FakeSession) -> None:
    # Given a SQL error that is not a missing table (e.g. a type error in a query)
    session.error = ProgrammingError("select", {}, _PgError("42883"))

    # When calling an analytics endpoint / Then the error surfaces as a server error
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/api/v1/analytics/dashboard").status_code == 500


def test_vessel_profile_returns_404_for_unknown_vessel(
    session: _FakeSession, client: TestClient
) -> None:
    # Given no vessel row / When asking its profile / Then 404
    assert client.get("/api/v1/analytics/vessels/123456789").status_code == 404


def test_legacy_anomalies_endpoint_reads_dbt_events(
    session: _FakeSession, client: TestClient
) -> None:
    # When calling the historical /api/v1/anomalies endpoint
    client.get("/api/v1/anomalies")

    # Then it reads the dbt anomaly events instead of recomputing speed jumps
    assert "analytics.fct_anomaly_events" in session.calls[0][0]


def _zone_counts(response: Any) -> dict[str, int]:
    """Map zone id to vessel count in a /zone-vessels response.

    Args:
        response: Response of the endpoint.

    Returns:
        Vessel count by zone id.
    """
    return {item["zone_id"]: item["active_vessels"] for item in response.json()["items"]}


def test_zone_vessels_counts_each_vessel_in_every_zone_containing_it(
    session: _FakeSession, client: TestClient
) -> None:
    # Given two vessels in the Red Sea, one off Djibouti and one in the open ocean
    session.rows = [
        {"longitude": 38.0, "latitude": 22.0},
        {"longitude": 38.0, "latitude": 22.0},
        {"longitude": 43.2, "latitude": 11.6},
        {"longitude": 0.0, "latitude": -60.0},
    ]

    # When counting the vessels by zone
    response = client.get("/api/v1/analytics/zone-vessels")

    # Then overlapping zones each count the vessel, empty zones are left out
    assert response.status_code == 200
    counts = _zone_counts(response)
    assert counts["hoa-operational-area"] == 3
    assert counts["red-sea"] == 2
    assert counts["djibouti-approaches"] == 1
    assert "eez-5677" not in counts  # French EEZ


def test_zone_vessels_are_sorted_by_count_with_zone_name_and_kind(
    session: _FakeSession, client: TestClient
) -> None:
    # Given two vessels in the Red Sea and one off Djibouti
    session.rows = [
        {"longitude": 43.2, "latitude": 11.6},
        {"longitude": 38.0, "latitude": 22.0},
        {"longitude": 38.0, "latitude": 22.0},
    ]

    # When counting the vessels by zone
    items = client.get("/api/v1/analytics/zone-vessels").json()["items"]

    # Then the busiest zone comes first, labelled for display
    assert items[0] == {
        "zone_id": "hoa-operational-area",
        "name": "Horn of Africa Operational Area",
        "kind": "operational",
        "active_vessels": 3,
    }
    assert [i["active_vessels"] for i in items] == sorted(
        (i["active_vessels"] for i in items), reverse=True
    )


def test_zone_vessels_of_a_zone_filter_positions_and_omit_the_zone_itself(
    session: _FakeSession, client: TestClient
) -> None:
    # Given a vessel off Djibouti
    session.rows = [{"longitude": 43.2, "latitude": 11.6}]

    # When counting by zone within the operational area
    response = client.get("/api/v1/analytics/zone-vessels?zone=hoa-operational-area")

    # Then positions are filtered by PostGIS and the selected zone is not repeated as a bar
    sql, params = session.calls[0]
    assert "analytics.dim_vessel" in sql
    assert json.loads(params["zone_geom"])["type"] == "Polygon"
    counts = _zone_counts(response)
    assert "hoa-operational-area" not in counts
    assert counts["gulf-of-aden"] == 1


def test_zone_vessels_without_active_vessel_is_empty(
    session: _FakeSession, client: TestClient
) -> None:
    # Given no vessel seen in the window / When counting / Then no zone is listed
    assert client.get("/api/v1/analytics/zone-vessels").json() == {"items": []}
