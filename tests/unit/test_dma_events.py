import math
from datetime import UTC, date, datetime, timedelta

import pyarrow as pa
import pytest

from services.dma_pipeline.src.ais_dma import events, gold, silver

DAY = date(2025, 3, 1)
T0 = datetime(2025, 3, 1, tzinfo=UTC)
# 0.0018 degree of latitude is about 200 m.
CLOSE = 0.0018


def _features(spec, carry=None, gap=3600):
    """spec: (mmsi, minutes since midnight, lat, lon, sog)."""
    data = {name: [] for name in gold.BASE_COLUMNS}
    for mmsi, minute, lat, lon, sog in spec:
        values = {
            "ts_utc": T0 + timedelta(minutes=minute), "mmsi": mmsi, "latitude": lat,
            "longitude": lon, "sog": sog, "cog": 0.0, "heading": None, "rot": None,
            "nav_status": None, "ship_type": None, "length": None, "width": None,
            "draught": None, "quality_flags": 0,
        }  # fmt: skip
        for name in gold.BASE_COLUMNS:
            data[name].append(values[name])
    schema = pa.schema([silver.SILVER_SCHEMA.field(name) for name in gold.BASE_COLUMNS])
    rows = pa.table(data, schema=schema)
    return gold.compute_features(rows, carry, gap, 50.0)


def _pair(a, b, start, end, lat=55.0, lon=12.0, sog=0.5, step=5, offset=CLOSE):
    spec = []
    for minute in range(start, end + 1, step):
        spec.append((a, minute, lat, lon, sog))
        spec.append((b, minute, lat + offset, lon, sog))
    return spec


def test_dark_event_describes_the_gap_with_provenance():
    features = _features(
        [(1, 0, 55.0, 12.0, 5.0), (1, 300, 55.5, 12.0, 5.0), (1, 301, 55.5, 12.0, 5.0)]
    )
    table = events.dark_events(features, 3600)
    assert table.num_rows == 1
    row = table.to_pylist()[0]
    assert row["duration_s"] == 300 * 60 and not row["spans_day_boundary"]
    assert row["start_latitude"] == 55.0 and row["end_latitude"] == 55.5
    assert row["distance_m"] > 50_000 and row["implied_speed_kn"] > 5
    assert row["detector"] == "ais_gap" and row["source"] == "dma_ais"
    assert '"gap_threshold_s": 3600' in row["parameters"]
    assert len(row["event_id"]) == 20


def test_dark_event_is_found_across_midnight_and_ids_are_stable():
    carry = gold.last_per_vessel(_features([(1, -10, 55.0, 12.0, 5.0)]).select(gold.BASE_COLUMNS))
    features = _features([(1, 300, 55.0, 12.0, 5.0)], carry=carry)
    first = events.dark_events(features, 3600).to_pylist()
    again = events.dark_events(features, 3600).to_pylist()
    assert first[0]["spans_day_boundary"] and first[0]["event_id"] == again[0]["event_id"]


def test_no_dark_event_without_a_gap():
    features = _features([(1, 0, 55.0, 12.0, 5.0), (1, 10, 55.0, 12.0, 5.0)])
    assert events.dark_events(features, 3600).num_rows == 0


def test_sts_candidate_for_two_close_slow_vessels():
    features = _features(_pair(1, 2, 0, 120))
    table = events.sts_candidates(features)
    assert table.num_rows == 1
    row = table.to_pylist()[0]
    assert (row["mmsi_a"], row["mmsi_b"]) == (1, 2)
    assert row["duration_s"] >= 3600 and row["n_bins"] >= 6
    assert 150 < row["min_distance_m"] < 250 and row["max_sog_kn"] == 0.5
    assert row["detector"] == "sts_candidate" and '"max_distance_m": 500.0' in row["parameters"]


def test_sts_ignores_far_short_and_fast_pairs():
    spec = (
        _pair(3, 4, 0, 120, offset=0.02)  # about 2.2 km apart
        + _pair(5, 6, 0, 20)  # close, but only 20 minutes
        + _pair(7, 8, 0, 120, sog=10.0)  # close, but moving
    )
    assert events.sts_candidates(_features(spec)).num_rows == 0


def test_sts_splits_a_pair_separated_by_a_long_absence():
    spec = _pair(9, 10, 0, 60) + _pair(9, 10, 180, 240)
    table = events.sts_candidates(_features(spec))
    assert table.num_rows == 2


@pytest.mark.parametrize("lat_max", [55.0, 70.0, 80.0])
def test_sts_grid_row_height_does_not_depend_on_the_northernmost_position(lat_max):
    # A single aberrant position far north used to grow both cell sides, and the per-cell
    # self-join with them: 2025-05-08 took the events step past the worker's memory.
    lat_step, lon_step = events._grid_steps(lat_max, 500.0)
    assert lat_step == pytest.approx(math.degrees(500.0 / gold.EARTH_RADIUS_M))
    assert lon_step == pytest.approx(lat_step / math.cos(math.radians(lat_max)))


def test_sts_candidate_is_still_found_next_to_a_far_north_position():
    spec = _pair(1, 2, 0, 120) + [(3, minute, 85.0, 12.0, 0.5) for minute in range(0, 121, 5)]
    table = events.sts_candidates(_features(spec))
    assert [(r["mmsi_a"], r["mmsi_b"]) for r in table.to_pylist()] == [(1, 2)]


@pytest.mark.parametrize("axis", ["north_south", "east_west"])
def test_sts_finds_vessels_499_m_apart_across_a_cell_border(axis):
    # Given two slow vessels 499 m apart, the first one just below a cell border
    lat_step, lon_step = events._grid_steps(55.0, 500.0)
    angle = math.degrees(499.0 / gold.EARTH_RADIUS_M)
    lat = math.floor(55.0 / lat_step) * lat_step - 1e-9
    lon = math.floor(12.0 / lon_step) * lon_step - 1e-9
    if axis == "north_south":
        other = (lat + angle, lon)
    else:
        other = (lat, lon + angle / math.cos(math.radians(lat)))
    spec = []
    for minute in range(0, 121, 5):
        spec += [(1, minute, lat, lon, 0.5), (2, minute, *other, 0.5)]

    # When the candidates are searched
    table = events.sts_candidates(_features(spec))

    # Then the pair is found
    assert table.num_rows == 1 and table.to_pylist()[0]["min_distance_m"] < 500.0


def test_sts_mean_position_is_the_midpoint_of_the_two_vessels():
    row = events.sts_candidates(_features(_pair(1, 2, 0, 120))).to_pylist()[0]
    assert row["mean_latitude"] == pytest.approx(55.0 + CLOSE / 2)
    assert row["mean_longitude"] == pytest.approx(12.0)


def test_sts_with_nothing_slow_is_empty():
    assert events.sts_candidates(_features([(1, 0, 55.0, 12.0, 12.0)])).num_rows == 0


def _identity_rows(spec):
    """spec: (mmsi, minute, name, callsign, imo, ship_type, mobile_type, flags)."""
    columns = ["mmsi", "ts_utc", "name", "callsign", "imo", "ship_type", "mobile_type"]
    data = {c: [] for c in [*columns, "quality_flags"]}
    for mmsi, minute, name, call, imo, kind, mobile, flags in spec:
        for key, value in zip(
            [*columns, "quality_flags"],
            [mmsi, T0 + timedelta(minutes=minute), name, call, imo, kind, mobile, flags],
            strict=True,
        ):
            data[key].append(value)
    schema = pa.schema([silver.SILVER_SCHEMA.field(name) for name in [*columns, "quality_flags"]])
    return pa.table(data, schema=schema)


def test_identity_events_and_state():
    previous = events.next_identity_state(
        None,
        events.identity_day(
            _identity_rows(
                [
                    (2, 0, "OLD NAME", "AAAA", None, "Cargo", "Class A", 0),
                    (3, 0, "SAME", "BBBB", None, "Cargo", "Class A", 0),
                    (6, 0, "GONE", "CCCC", None, "Cargo", "Class A", 0),
                ]
            ),
            ("Class A",),
        ),
        DAY - timedelta(days=1),
    )
    today = events.identity_day(
        _identity_rows(
            [
                (1, 0, "ALPHA", "DDDD", None, "Cargo", "Class A", 0),
                (1, 30, "BETA", "DDDD", None, "Cargo", "Class A", 0),
                (2, 0, "NEW NAME", "AAAA", None, "Cargo", "Class A", 0),
                (3, 0, "same ", "BBBB", None, "Cargo", "Class A", 0),
                (4, 0, "FOUR", "EEEE", 9074729, "Cargo", "Class A", 0),
                (5, 0, "FIVE", "FFFF", 9074729, "Cargo", "Class A", 0),
                (7, 0, "BASE", None, None, None, "Base Station", 0),
                (8, 0, "BADMMSI", None, None, None, "Class A", silver.FLAG_MMSI_INVALID),
            ]
        ),
        ("Class A",),
    )
    assert today["mmsi"].to_pylist() == [1, 2, 3, 4, 5]  # base station and invalid MMSI dropped

    table = events.identity_events(today, previous, DAY)
    found = {(r["mmsi"], r["event_type"], r["field"]) for r in table.to_pylist()}
    assert found == {
        (1, "multiple_values_same_day", "name"),
        (2, "changed", "name"),
        (4, "imo_shared_by_several_mmsi", "imo"),
        (5, "imo_shared_by_several_mmsi", "imo"),
    }
    changed = next(r for r in table.to_pylist() if r["event_type"] == "changed")
    assert (changed["old_value"], changed["new_value"]) == ("OLD NAME", "NEW NAME")
    assert changed["observed_day"] == DAY and changed["source"] == "dma_ais"

    state = {r["mmsi"]: r for r in events.next_identity_state(previous, today, DAY).to_pylist()}
    assert state[2]["name"] == "NEW NAME" and state[2]["last_seen_day"] == DAY
    assert state[6]["name"] == "GONE" and state[6]["last_seen_day"] == DAY - timedelta(days=1)
    assert state[4]["imo"] == 9074729


def test_identity_computed_by_vessel_slices_matches_a_single_pass():
    # Given vessels whose messages come out of time order, some with several names
    rows = _identity_rows([
        (5, 30, "FIVE B", "FFFF", None, "Cargo", "Class A", 0),
        (1, 30, "BETA", "DDDD", None, "Cargo", "Class A", 0),
        (3, 0, "THREE", None, 9074729, "Tanker", "Class B", 0),
        (1, 0, "ALPHA", "DDDD", None, "Cargo", "Class A", 0),
        (5, 0, "FIVE A", "FFFF", None, "Cargo", "Class A", 0),
        (4, 0, "BASE", None, None, None, "Base Station", 0),
        (2, 0, "BAD", None, None, None, "Class A", silver.FLAG_MMSI_INVALID),
        (3, 10, None, "GGGG", None, "Tanker", "Class B", 0),
    ])  # fmt: skip
    single = events.identity_day(rows, ("Class A", "Class B"))

    # When the identity is computed two rows at a time
    sliced = events.identity_day(rows, ("Class A", "Class B"), max_rows=2)

    # Then it is the same, row for row
    assert sliced.to_pylist() == single.to_pylist()
    assert sliced.schema == single.schema


def test_identity_with_no_rows():
    empty = events.identity_day(_identity_rows([]), ("Class A",))
    assert empty.num_rows == 0
    assert events.identity_events(empty, None, DAY).num_rows == 0


def _with_status(features, statuses):
    """Set nav_status per mmsi (others stay null)."""
    values = [statuses.get(m) for m in features["mmsi"].to_pylist()]
    index = features.schema.get_field_index("nav_status")
    return features.set_column(index, "nav_status", pa.array(values, pa.string()))


def _classify(features, ports=frozenset()):
    sts = events.sts_candidates(features)
    return events.classify_sts(
        sts, features, bin_s=600, max_stationary_share=0.5, ports=set(ports), cell_deg=0.01
    ).to_pylist()


def test_sts_candidate_at_sea_without_declared_stop_is_kept():
    (row,) = _classify(_features(_pair(1, 2, 0, 120)))
    assert not row["excluded"] and row["exclusion_reason"] is None
    assert row["stationary_share"] == 0.0 and row["in_port_area"] is False


def test_sts_candidate_of_a_moored_vessel_is_excluded_but_kept():
    features = _with_status(_features(_pair(1, 2, 0, 120)), {1: "Moored"})
    (row,) = _classify(features)
    assert row["excluded"] and row["exclusion_reason"] == "declared_moored_or_at_anchor"
    assert row["stationary_share"] == 1.0


def test_port_cells_need_several_moored_vessels_and_exclude_candidates_there():
    spec = _pair(1, 2, 0, 120) + [(m, 0, 55.0, 12.0, 0.0) for m in (10, 11, 12)]
    features = _with_status(_features(spec), {10: "Moored", 11: "Moored", 12: "Moored"})
    ports = events.port_cells(features, 0.01, 3)
    assert ports == {(5500, 1200)}
    assert events.port_cells(features, 0.01, 4) == set()
    rows = [r for r in _classify(features, ports) if {r["mmsi_a"], r["mmsi_b"]} == {1, 2}]
    assert rows[0]["exclusion_reason"] == "port_area" and rows[0]["in_port_area"]
