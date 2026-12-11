import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pytest

from services.dma_pipeline.src.ais_dma import gold, silver, sts

T0 = datetime(2025, 3, 1, tzinfo=UTC)
PARAMS = sts.StsParams()
# 100 m of latitude, on the sphere of haversine_m
M100 = math.degrees(100.0 / gold.EARTH_RADIUS_M)


def _features(spec):
    """spec: dicts with mmsi, minute, lat, lon and optional sog, heading, ship_type, length,
    draught, nav_status."""
    data = {name: [] for name in gold.BASE_COLUMNS}
    for message in spec:
        values = {
            "ts_utc": T0 + timedelta(minutes=message["minute"]), "mmsi": message["mmsi"],
            "latitude": message["lat"], "longitude": message["lon"],
            "sog": message.get("sog", 0.5), "cog": 0.0, "heading": message.get("heading"),
            "rot": None, "nav_status": message.get("nav_status"),
            "ship_type": message.get("ship_type", "Tanker"), "length": message.get("length"),
            "width": None, "draught": message.get("draught"), "quality_flags": 0,
        }  # fmt: skip
        for name in gold.BASE_COLUMNS:
            data[name].append(values[name])
    schema = pa.schema([silver.SILVER_SCHEMA.field(name) for name in gold.BASE_COLUMNS])
    return gold.compute_features(pa.table(data, schema=schema), None, 3600, 50.0)


def _pair(start=0, end=300, step=10, offset=M100, heading_a=90, heading_b=90, **both):
    """Vessels 1 and 2, vessel 2 ``offset`` degrees north of vessel 1, every ``step`` minutes."""
    spec = []
    for minute in range(start, end + 1, step):
        spec.append({"mmsi": 1, "minute": minute, "lat": 55.0, "lon": 12.0,
                     "heading": heading_a, **both})  # fmt: skip
        spec.append({"mmsi": 2, "minute": minute, "lat": 55.0 + offset, "lon": 12.0,
                     "heading": heading_b, **both})  # fmt: skip
    return spec


def _detect(spec, params=PARAMS):
    return sts.detect(_features(spec), params).to_pylist()


def _assess(spec, ports=frozenset(), params=PARAMS):
    features = _features(spec)
    candidates = sts.detect(features, params)
    return sts.assess(
        candidates, features, ports=set(ports), port_cell_deg=0.01, params=params
    ).to_pylist()


def test_two_vessels_moored_together_for_hours_are_a_candidate():
    (row,) = _detect(_pair(0, 300))
    assert (row["mmsi_a"], row["mmsi_b"]) == (1, 2)
    assert row["duration_s"] >= 4 * 3600 and row["n_bins"] == 31
    assert 99 < row["min_distance_m"] < 101 and row["distance_std_m"] < 1
    assert row["heading_checked_bins"] == 31 and row["heading_aligned_share"] == 1.0
    assert row["bearing_std_deg"] < 1
    assert row["detector"] == "sts_candidate" and row["detector_version"] == "3"
    assert '"max_distance_m": 300.0' in row["parameters"]


@pytest.mark.parametrize(
    ("spec", "why"),
    [
        (_pair(0, 180), "three hours only"),
        (_pair(0, 300, offset=4 * M100), "400 m apart"),
        (_pair(0, 300, sog=3.0), "moving at 3 knots"),
        (_pair(0, 300, ship_type="Tug"), "a tug is a service vessel"),
        (_pair(0, 300, ship_type="Fishing"), "a fishing vessel is a service vessel"),
    ],
)
def test_pairs_too_short_too_far_too_fast_or_of_service_vessels_are_not_candidates(spec, why):
    assert _detect(spec) == [], why


def test_anchored_neighbours_whose_headings_diverge_are_not_candidates():
    # Each vessel swings around its own anchor: 60 degrees between their headings
    assert _detect(_pair(0, 300, heading_a=0, heading_b=60)) == []


def test_antiparallel_headings_count_as_moving_together():
    (row,) = _detect(_pair(0, 300, heading_a=90, heading_b=270))
    assert row["heading_aligned_share"] == 1.0


def test_vessels_whose_distance_keeps_changing_are_not_candidates():
    spec = []
    for i, minute in enumerate(range(0, 301, 10)):
        offset = M100 / 2 if i % 2 else 2.5 * M100  # 50 m, then 250 m, and so on
        spec.append({"mmsi": 1, "minute": minute, "lat": 55.0, "lon": 12.0, "heading": 90})
        spec.append({"mmsi": 2, "minute": minute, "lat": 55.0 + offset, "lon": 12.0,
                     "heading": 90})  # fmt: skip
    assert _detect(spec) == []


def test_a_bearing_that_turns_around_the_other_vessel_is_not_a_candidate():
    # b circles a at 100 m while both keep the same heading: distance and headings say
    # "together", the bearing of b seen from a's bow says otherwise
    spec = []
    for i, minute in enumerate(range(0, 301, 10)):
        angle = math.radians(i * 30)
        spec.append({"mmsi": 1, "minute": minute, "lat": 55.0, "lon": 12.0, "heading": 90})
        spec.append({
            "mmsi": 2, "minute": minute, "lat": 55.0 + M100 * math.cos(angle),
            "lon": 12.0 + M100 * math.sin(angle) / math.cos(math.radians(55.0)), "heading": 90,
        })  # fmt: skip
    assert _detect(spec) == []


def test_without_headings_the_distance_alone_decides():
    (row,) = _detect(_pair(0, 300, heading_a=None, heading_b=None))
    assert row["heading_checked_bins"] == 0 and row["heading_aligned_share"] is None
    assert row["bearing_std_deg"] is None


def test_bins_without_two_real_positions_close_in_time_do_not_count():
    # Vessel 2 reports 7 minutes after vessel 1 in every bin: never interpolated, never paired
    spec = [m for m in _pair(0, 300) if m["mmsi"] == 1]
    spec += [{**m, "minute": m["minute"] + 7} for m in _pair(0, 300) if m["mmsi"] == 2]
    assert _detect(spec) == []


@pytest.mark.parametrize(("jump_every", "found"), [(5, 0), (50, 1)])
def test_an_mmsi_whose_positions_keep_jumping_is_left_out(jump_every, found):
    # Given vessel 2 flagged with a position jump on one message out of ``jump_every``
    features = _features(_pair(0, 300, step=5))
    jumps = [
        mmsi == 2 and i % jump_every == 0 for i, mmsi in enumerate(features["mmsi"].to_pylist())
    ]
    index = features.schema.get_field_index("is_position_jump")
    features = features.set_column(index, "is_position_jump", pa.array(jumps))

    # Then above 5 % of jumps it is taken as an MMSI shared by two ships
    assert sts.detect(features, PARAMS).num_rows == found


@pytest.mark.parametrize("lat_max", [55.0, 70.0, 80.0])
def test_grid_row_height_does_not_depend_on_the_northernmost_position(lat_max):
    lat_step, lon_step = sts.grid_steps(lat_max, 300.0)
    assert lat_step == pytest.approx(math.degrees(300.0 / gold.EARTH_RADIUS_M))
    assert lon_step == pytest.approx(lat_step / math.cos(math.radians(lat_max)))


def test_a_candidate_is_still_found_next_to_a_far_north_position():
    spec = _pair(0, 300) + [
        {"mmsi": 3, "minute": m, "lat": 85.0, "lon": 12.0, "heading": 90} for m in range(0, 301, 10)
    ]
    assert [(r["mmsi_a"], r["mmsi_b"]) for r in _detect(spec)] == [(1, 2)]


@pytest.mark.parametrize("axis", ["north_south", "east_west"])
def test_vessels_299_m_apart_across_a_cell_border_are_found(axis):
    lat_step, lon_step = sts.grid_steps(55.0, 300.0)
    angle = math.degrees(299.0 / gold.EARTH_RADIUS_M)
    lat = math.floor(55.0 / lat_step) * lat_step - 1e-9
    lon = math.floor(12.0 / lon_step) * lon_step - 1e-9
    if axis == "north_south":
        other = {"lat": lat + angle, "lon": lon}
    else:
        other = {"lat": lat, "lon": lon + angle / math.cos(math.radians(lat))}
    spec = []
    for minute in range(0, 301, 10):
        spec.append({"mmsi": 1, "minute": minute, "lat": lat, "lon": lon})
        spec.append({"mmsi": 2, "minute": minute, **other})
    (row,) = _detect(spec)
    assert row["min_distance_m"] < 300.0


def test_mean_position_is_the_midpoint_of_the_two_vessels():
    (row,) = _detect(_pair(0, 300))
    assert row["mean_latitude"] == pytest.approx(55.0 + M100 / 2)
    assert row["mean_longitude"] == pytest.approx(12.0)


def test_a_candidate_at_sea_is_kept_and_scored():
    (row,) = _assess(_pair(0, 300))
    assert row["category"] == "sts" and not row["excluded"] and row["exclusion_reason"] is None
    assert row["stationary_share"] == 0.0 and row["in_port_area"] is False
    assert 0.55 <= row["score"] <= 0.6  # kinematics and headings, five hours


@pytest.mark.parametrize(("end", "category"), [(300, "bunkering"), (780, "sts")])
def test_a_small_vessel_alongside_a_large_one_for_hours_is_bunkering(end, category):
    spec = [{**m, "length": 80.0 if m["mmsi"] == 1 else 250.0} for m in _pair(0, end)]
    (row,) = _assess(spec)
    assert row["category"] == category


def _with_draughts(before_a, after_a, before_b, after_b):
    """The pair from 60 to 360, each vessel 1 km away before and after, with its draught."""
    spec = _pair(60, 360)
    for mmsi, before, after in ((1, before_a, after_a), (2, before_b, after_b)):
        lat = 55.0 + (0.01 if mmsi == 2 else 0.0)
        spec.append({"mmsi": mmsi, "minute": 0, "lat": lat, "lon": 12.1, "draught": before})
        spec.append({"mmsi": mmsi, "minute": 420, "lat": lat, "lon": 12.1, "draught": after})
    return spec


def test_opposite_draught_changes_are_the_strongest_evidence():
    (plain,) = _assess(_with_draughts(10.0, 10.0, 8.0, 8.0))
    (transfer,) = _assess(_with_draughts(10.0, 12.0, 8.0, 6.0))
    assert (transfer["draught_change_a_m"], transfer["draught_change_b_m"]) == (2.0, -2.0)
    assert transfer["score"] == pytest.approx(plain["score"] + 0.2)


def test_an_ais_gap_around_the_event_is_evidence():
    quiet = _pair(120, 420)
    dark = quiet + [{"mmsi": 1, "minute": 0, "lat": 55.01, "lon": 12.0}]  # silent for 2 h
    (without,) = _assess(quiet)
    (with_gap,) = _assess(dark)
    assert not without["dark_nearby"] and with_gap["dark_nearby"]
    assert with_gap["score"] == pytest.approx(without["score"] + 0.1)


def test_a_declared_mooring_or_a_port_area_lowers_the_score_but_keeps_the_candidate():
    (at_sea,) = _assess(_pair(0, 300))
    (moored,) = _assess(_pair(0, 300, nav_status="Moored"))
    (in_port,) = _assess(_pair(0, 300), ports={(5500, 1200)})
    assert moored["excluded"] and moored["exclusion_reason"] == "declared_moored"
    assert in_port["excluded"] and in_port["exclusion_reason"] == "port_area"
    assert moored["score"] == pytest.approx(at_sea["score"] - 0.2)
    assert in_port["score"] == pytest.approx(at_sea["score"] - 0.2)


def test_an_anchorage_is_not_a_reason_to_exclude():
    # Real transfers are done at anchor: only a declared mooring at a quay counts
    (row,) = _assess(_pair(0, 300, nav_status="At anchor"))
    assert not row["excluded"] and row["stationary_share"] == 0.0


@pytest.mark.parametrize(
    ("changes", "added"),
    [((None, None), 0.0), ((0.5, None), 0.1), ((0.5, 0.4), 0.1), ((0.5, -0.4), 0.2)],
)
def test_score_counts_one_draught_change_less_than_two_opposite_ones(changes, added):
    base = {
        "heading_checked_bins": 0, "duration_s": PARAMS.min_duration_s, "dark_nearby": False,
        "in_port_area": False, "stationary_share": 0.0,
    }  # fmt: skip
    row = {**base, "draught_change_a_m": changes[0], "draught_change_b_m": changes[1]}
    assert sts.score(row, PARAMS) == pytest.approx(0.4 + added)


def test_nothing_slow_gives_no_candidate():
    assert _detect(_pair(0, 300, sog=12.0)) == []
    empty = sts.detect(_features([]), PARAMS)
    assert empty.schema == sts.STS_SCHEMA and empty.num_rows == 0
    assert sts.assess(empty, _features([]), ports=set(), port_cell_deg=0.01, params=PARAMS) == empty


def test_parameters_are_recorded_and_read_from_the_settings():
    params = replace(PARAMS, min_duration_s=3 * 3600)
    (row,) = _detect(_pair(0, 180), params)
    assert '"min_duration_s": 10800' in row["parameters"]
