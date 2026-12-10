from datetime import UTC, datetime

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pyarrow import fs

from services.dma_pipeline.src.ais_dma import gold, silver
from services.dma_pipeline.src.ais_dma.io import write_parquet_parts


def _rows(spec):
    """spec: (mmsi, 'YYYY-MM-DD HH:MM:SS', lat, lon, sog, cog)."""
    data = {name: [] for name in gold.BASE_COLUMNS}
    for mmsi, ts, lat, lon, sog, cog in spec:
        values = {
            "ts_utc": datetime.fromisoformat(ts).replace(tzinfo=UTC), "mmsi": mmsi,
            "latitude": lat, "longitude": lon, "sog": sog, "cog": cog, "heading": None,
            "rot": None, "nav_status": None, "ship_type": None, "length": None,
            "width": None, "draught": None, "quality_flags": 0,
        }  # fmt: skip
        for name in gold.BASE_COLUMNS:
            data[name].append(values[name])
    schema = pa.schema([silver.SILVER_SCHEMA.field(name) for name in gold.BASE_COLUMNS])
    return pa.table(data, schema=schema)


def _feat(rows, carry=None, gap=3600, jump=50.0):
    return gold.compute_features(rows, carry, gap, jump).to_pylist()


def test_distance_speed_and_no_previous_for_first_message():
    # One degree of latitude is about 111.2 km; 1 h at that distance is about 60 kn.
    rows = _rows([
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 10.0, 90.0),
        (1, "2025-03-01 01:00:00", 56.0, 12.0, 10.0, 90.0),
    ])  # fmt: skip
    first, second = _feat(rows)
    assert not first["has_previous"] and first["distance_prev_m"] is None
    assert second["distance_prev_m"] == pytest.approx(111_195, rel=1e-3)
    assert second["calculated_speed_kn"] == pytest.approx(60.0, rel=1e-2)
    assert second["speed_inconsistency_kn"] == pytest.approx(10.0 - 60.0, rel=1e-2)
    assert second["is_position_jump"]
    assert second["is_ais_gap"]  # exactly the 3600 s threshold, inclusive


def test_gap_flag_and_duration():
    rows = _rows([
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 0.0, 0.0),
        (1, "2025-03-01 02:00:00", 55.0, 12.0, 0.0, 0.0),
        (1, "2025-03-01 02:00:10", 55.0, 12.0, 0.0, 0.0),
    ])  # fmt: skip
    _, long_gap, short = _feat(rows, gap=3600)
    assert long_gap["is_ais_gap"] and long_gap["ais_gap_duration_s"] == 7200
    assert not short["is_ais_gap"] and short["ais_gap_duration_s"] is None


def test_course_change_wraps_around_north():
    rows = _rows([
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 5.0, 350.0),
        (1, "2025-03-01 00:00:10", 55.0, 12.0, 5.0, 10.0),
    ])  # fmt: skip
    assert _feat(rows)[1]["course_change_deg"] == pytest.approx(20.0)
    assert _feat(rows)[1]["course_change_rate_deg_s"] == pytest.approx(2.0)


def test_vessels_do_not_leak_into_each_other():
    rows = _rows([
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 5.0, 10.0),
        (2, "2025-03-01 00:00:05", 56.0, 13.0, 5.0, 10.0),
    ])  # fmt: skip
    assert [f["has_previous"] for f in _feat(rows)] == [False, False]


def test_carry_from_previous_day_gives_the_first_message_a_previous_one():
    yesterday = _rows([(1, "2025-02-28 23:59:00", 55.0, 12.0, 5.0, 10.0)])
    today = _rows([
        (1, "2025-03-01 00:01:00", 55.0, 12.0, 5.0, 10.0),
        (2, "2025-03-01 00:01:00", 55.0, 12.0, 5.0, 10.0),
    ])  # fmt: skip
    carry = gold.last_per_vessel(yesterday)
    out = _feat(today, carry)
    assert len(out) == 2  # the carry row is not part of the output
    assert out[0]["has_previous"] and out[0]["dt_prev_s"] == 120.0
    assert not out[1]["has_previous"]


def test_features_computed_by_vessel_slices_match_a_single_pass():
    # Given several vessels, a carry for some of them and one carried vessel absent today
    yesterday = _rows([
        (3, "2025-02-28 23:00:00", 55.0, 12.0, 5.0, 10.0),
        (5, "2025-02-28 23:30:00", 55.5, 12.5, 5.0, 350.0),
        (8, "2025-02-28 22:00:00", 56.0, 13.0, 5.0, 10.0),
    ])  # fmt: skip
    today = _rows([
        (9, "2025-03-01 00:10:00", 54.0, 11.0, 8.0, 20.0),
        (3, "2025-03-01 00:20:00", 55.1, 12.0, 5.0, 15.0),
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 5.0, 10.0),
        (5, "2025-03-01 01:00:00", 55.6, 12.6, 6.0, 5.0),
        (3, "2025-03-01 00:05:00", 55.05, 12.0, 5.0, 12.0),
        (9, "2025-03-01 02:00:00", 54.5, 11.5, 8.0, 25.0),
        (1, "2025-03-01 00:30:00", 55.2, 12.1, 5.0, 30.0),
    ])  # fmt: skip
    carry = gold.last_per_vessel(yesterday)
    single = gold.compute_features(today, carry, 3600, 50.0)

    # When the day is computed in slices of at most two rows
    sliced = gold.compute_features(today, carry, 3600, 50.0, max_rows=2)

    # Then the result is the same, row for row
    assert sliced.to_pylist() == single.to_pylist()
    assert sliced.schema == single.schema


def test_day_written_slice_by_slice_matches_a_single_pass(tmp_path):
    # Given a day of five vessels and the carry of the day before
    yesterday = _rows([(1, "2025-02-28 23:50:00", 54.9, 12.0, 4.0, 0.0)])
    today = _rows([
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 5.0, 10.0),
        (5, "2025-03-01 01:00:00", 55.6, 12.6, 6.0, 5.0),
        (3, "2025-03-01 00:05:00", 55.05, 12.0, 5.0, 12.0),
        (9, "2025-03-01 02:00:00", 54.5, 11.5, 8.0, 25.0),
        (1, "2025-03-01 00:30:00", 55.2, 12.1, 5.0, 30.0),
    ])  # fmt: skip
    carry = gold.last_per_vessel(yesterday)
    single = gold.compute_features(today, carry, 3600, 50.0)

    # When the features are written slice by slice, aggregated per slice
    slices = list(gold.feature_slices(today, carry, 3600, 50.0, max_rows=2))
    path = (tmp_path / "gold.parquet").as_posix()
    write_parquet_parts(fs.LocalFileSystem(), path, gold.FEATURE_SCHEMA, iter(slices))
    per_slice = pa.concat_tables([gold.vessel_day(part) for part in slices])

    # Then the file and the aggregates are those of a single pass
    assert len(slices) > 1
    assert pq.read_table(path).to_pylist() == single.to_pylist()
    assert per_slice.to_pylist() == gold.vessel_day(single).to_pylist()


def test_a_day_without_rows_still_writes_an_empty_gold_file(tmp_path):
    empty = _rows([])
    path = (tmp_path / "gold.parquet").as_posix()
    slices = gold.feature_slices(empty, None, 3600, 50.0)
    write_parquet_parts(fs.LocalFileSystem(), path, gold.FEATURE_SCHEMA, slices)
    assert pq.read_table(path).num_rows == 0


def test_last_per_vessel_keeps_latest_message_of_each_mmsi():
    rows = _rows([
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 0.0, 0.0),
        (1, "2025-03-01 05:00:00", 55.5, 12.0, 0.0, 0.0),
        (2, "2025-03-01 03:00:00", 56.0, 12.0, 0.0, 0.0),
    ])  # fmt: skip
    last = gold.last_per_vessel(rows).to_pylist()
    assert [(r["mmsi"], r["latitude"]) for r in last] == [(1, 55.5), (2, 56.0)]


def test_select_vessel_rows_filters_quarantine_and_mobile_type():
    base = _rows([(1, "2025-03-01 00:00:00", 55.0, 12.0, 0.0, 0.0)] * 3)
    table = base.append_column("mobile_type", pa.array(["Class A", "Base Station", "Class B"]))
    table = table.append_column("is_quarantined", pa.array([False, False, True]))
    assert gold.select_vessel_rows(table, ("Class A", "Class B")).num_rows == 1


def test_vessel_day_aggregates():
    rows = _rows([
        (1, "2025-03-01 00:00:00", 55.0, 12.0, 4.0, 10.0),
        (1, "2025-03-01 03:00:00", 55.0, 12.0, 6.0, 10.0),
        (2, "2025-03-01 00:00:00", 55.0, 12.0, 1.0, 10.0),
    ])  # fmt: skip
    agg = gold.vessel_day(gold.compute_features(rows, None, 3600, 50.0)).to_pylist()
    first = agg[0]
    assert first["mmsi"] == 1 and first["n_obs"] == 2 and first["n_gaps"] == 1
    assert first["max_gap_s"] == 10_800 and first["mean_sog_kn"] == pytest.approx(5.0)
    assert agg[1]["n_obs"] == 1 and agg[1]["n_gaps"] == 0


def test_empty_day_gives_empty_tables():
    empty = _rows([])
    features = gold.compute_features(empty, None, 3600, 50.0)
    assert features.num_rows == 0 and gold.vessel_day(features).num_rows == 0
