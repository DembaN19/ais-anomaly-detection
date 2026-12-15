"""Event layer: AIS gaps and identity events of one day (STS candidates: see ``sts``).

These are behavioural *indicators* with their parameters and limits, never conclusions: a gap
may be a coverage hole, proximity of two slow vessels is not a cargo transfer (ports and
anchorages are full of them), and a name change may be a typing error or a legitimate
renaming. Every event keeps its detector, version, parameters and source so that it can be
reproduced and reviewed by a person.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

import pyarrow as pa
import pyarrow.compute as pc

from services.dma_pipeline.src.ais_dma import silver
from services.dma_pipeline.src.ais_dma.gold import (
    mmsi_ranges,
    rows_in_mmsi_range,
)

DETECTOR_VERSION = "2"
SOURCE = "dma_ais"
IDENTITY_FIELDS = ("name", "callsign", "imo", "ship_type")
_UTC = pa.timestamp("us", tz="UTC")
_PROVENANCE = [
    ("detector", pa.string()),
    ("detector_version", pa.string()),
    ("parameters", pa.string()),
    ("source", pa.string()),
]

DARK_SCHEMA = pa.schema(
    [
        ("event_id", pa.string()),
        ("mmsi", pa.int64()),
        ("gap_start_ts", _UTC),
        ("gap_end_ts", _UTC),
        ("duration_s", pa.float64()),
        ("start_latitude", pa.float64()),
        ("start_longitude", pa.float64()),
        ("end_latitude", pa.float64()),
        ("end_longitude", pa.float64()),
        ("distance_m", pa.float64()),
        ("implied_speed_kn", pa.float64()),
        ("spans_day_boundary", pa.bool_()),
        *_PROVENANCE,
    ]
)
IDENTITY_SCHEMA = pa.schema(
    [
        ("event_id", pa.string()),
        ("mmsi", pa.int64()),
        ("event_type", pa.string()),
        ("field", pa.string()),
        ("old_value", pa.string()),
        ("new_value", pa.string()),
        ("observed_day", pa.date32()),
        ("details", pa.string()),
        *_PROVENANCE,
    ]
)
IDENTITY_STATE_SCHEMA = pa.schema(
    [
        ("mmsi", pa.int64()),
        ("name", pa.string()),
        ("callsign", pa.string()),
        ("imo", pa.int64()),
        ("ship_type", pa.string()),
        ("last_seen_day", pa.date32()),
    ]
)


def _event_id(*parts: object) -> str:
    """Deterministic identifier: the same event detected twice gets the same id."""
    # An identifier, not a signature: same ids as before (stored), flagged as non-security use.
    joined = "|".join(str(p) for p in parts).encode()
    return hashlib.sha1(joined, usedforsecurity=False).hexdigest()[:20]


def _provenance(
    detector: str, parameters: dict, n: int, version: str = DETECTOR_VERSION
) -> dict[str, pa.Array]:
    return {
        "detector": pa.repeat(detector, n),
        "detector_version": pa.repeat(version, n),
        "parameters": pa.repeat(json.dumps(parameters, sort_keys=True), n),
        "source": pa.repeat(SOURCE, n),
    }


def dark_events(features: pa.Table, gap_threshold_s: int) -> pa.Table:
    """AIS gaps: a vessel silent for at least the threshold between two of its messages.

    The event is attributed to the day of the message that ends the gap. A gap may reflect
    receiver coverage rather than vessel behaviour; it is an indicator to review.

    Args:
        features: Gold features of the day (with the ``prev_*`` columns).
        gap_threshold_s: Threshold already used to set ``is_ais_gap``.

    Returns:
        One row per gap, with DARK_SCHEMA.
    """
    gaps = features.filter(features["is_ais_gap"])
    n = gaps.num_rows
    if n == 0:
        return DARK_SCHEMA.empty_table()
    start, end = gaps["prev_ts_utc"], gaps["ts_utc"]
    ids = [
        _event_id("ais_gap", m, s.isoformat(), e.isoformat())
        for m, s, e in zip(
            gaps["mmsi"].to_pylist(), start.to_pylist(), end.to_pylist(), strict=True
        )
    ]
    columns = {
        "event_id": pa.array(ids, pa.string()),
        "mmsi": gaps["mmsi"],
        "gap_start_ts": start,
        "gap_end_ts": end,
        "duration_s": gaps["dt_prev_s"],
        "start_latitude": gaps["prev_latitude"],
        "start_longitude": gaps["prev_longitude"],
        "end_latitude": gaps["latitude"],
        "end_longitude": gaps["longitude"],
        "distance_m": gaps["distance_prev_m"],
        "implied_speed_kn": gaps["calculated_speed_kn"],
        "spans_day_boundary": pc.not_equal(
            pc.floor_temporal(start, unit="day"), pc.floor_temporal(end, unit="day")
        ),
        **_provenance("ais_gap", {"gap_threshold_s": gap_threshold_s}, n),
    }
    arrays = [pc.cast(columns[f.name], f.type) for f in DARK_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=DARK_SCHEMA).sort_by("gap_start_ts")


def port_cells(features: pa.Table, cell_deg: float, min_vessels: int) -> set[tuple[int, int]]:
    """Grid cells where at least ``min_vessels`` distinct vessels declared "Moored" that day.

    No port list covers the Danish waters in the repository, so port areas are taken from the
    AIS itself: a quay is where several vessels report being moored.

    Args:
        features: Gold rows with mmsi, latitude, longitude and nav_status.
        cell_deg: Cell size in degrees (0.01 is about 1 km).
        min_vessels: Distinct moored vessels needed to call a cell a port area.

    Returns:
        The (row, column) indices of the port cells.
    """
    moored = features.filter(pc.fill_null(pc.equal(features["nav_status"], "Moored"), False))
    if moored.num_rows == 0:
        return set()
    cells = (
        pa.table(
            {
                "i": pc.cast(pc.floor(pc.divide(moored["latitude"], cell_deg)), pa.int64()),
                "j": pc.cast(pc.floor(pc.divide(moored["longitude"], cell_deg)), pa.int64()),
                "mmsi": moored["mmsi"],
            }
        )
        .group_by(["i", "j"])
        .aggregate([("mmsi", "count_distinct")])
    )
    busy = cells.filter(pc.greater_equal(cells["mmsi_count_distinct"], min_vessels))
    return set(zip(busy["i"].to_pylist(), busy["j"].to_pylist(), strict=True))


def identity_day(
    silver_rows: pa.Table, mobile_types: tuple[str, ...], max_rows: int = 1_000_000
) -> pa.Table:
    """Per-vessel identity observed during the day (last value and number of distinct values).

    The identity of a vessel only depends on its own messages, so the day is computed by
    contiguous MMSI ranges: filtering then sorting the whole day at once copied it twice with
    its text columns, 3.8 GB on 2025-05-08 (13.4 M rows), past the Airflow worker.

    Args:
        silver_rows: Silver columns mmsi, ts_utc, name, callsign, imo, ship_type, mobile_type
            and quality_flags.
        mobile_types: Accepted "Type of mobile" values.
        max_rows: Rows computed together, at most (one vessel is never split).

    Returns:
        One row per MMSI: ``last_<field>`` and ``n_<field>s`` for each identity field.
    """
    if silver_rows.num_rows <= max_rows:
        return _identity_of(silver_rows, mobile_types)
    parts = [
        _identity_of(rows_in_mmsi_range(silver_rows, first, last), mobile_types)
        for first, last in mmsi_ranges(pc.drop_null(silver_rows["mmsi"]), max_rows)
    ]
    parts = [part for part in parts if part.num_rows]
    return pa.concat_tables(parts) if parts else _identity_of(silver_rows.slice(0, 0), mobile_types)


def _identity_of(silver_rows: pa.Table, mobile_types: tuple[str, ...]) -> pa.Table:
    """Identity of a set of vessels in one pass (see ``identity_day``).

    Args:
        silver_rows: Silver identity columns of the vessels, every message of each.
        mobile_types: Accepted "Type of mobile" values.

    Returns:
        One row per MMSI, sorted by MMSI.
    """
    wanted = pc.is_in(silver_rows["mobile_type"], value_set=pa.array(list(mobile_types)))
    valid_mmsi = pc.equal(
        pc.bit_wise_and(silver_rows["quality_flags"], silver.FLAG_MMSI_INVALID), 0
    )
    rows = silver_rows.filter(pc.and_(pc.fill_null(wanted, False), valid_mmsi))
    rows = rows.sort_by([("mmsi", "ascending"), ("ts_utc", "ascending")])
    columns = ["mmsi", "last_name", "last_callsign", "last_imo", "last_ship_type"]
    columns += ["n_names", "n_callsigns", "n_imos", "n_ship_types"]
    if rows.num_rows == 0:
        return pa.table({c: [] for c in columns})
    last = pc.ScalarAggregateOptions(skip_nulls=True)
    distinct = pc.CountOptions(mode="only_valid")
    agg = rows.group_by("mmsi", use_threads=False).aggregate(
        [(f, "last", last) for f in IDENTITY_FIELDS]
        + [(f, "count_distinct", distinct) for f in IDENTITY_FIELDS]
    )
    out = {
        "mmsi": agg["mmsi"],
        "last_name": agg["name_last"],
        "last_callsign": agg["callsign_last"],
        "last_imo": agg["imo_last"],
        "last_ship_type": agg["ship_type_last"],
        "n_names": agg["name_count_distinct"],
        "n_callsigns": agg["callsign_count_distinct"],
        "n_imos": agg["imo_count_distinct"],
        "n_ship_types": agg["ship_type_count_distinct"],
    }
    return pa.table(out).sort_by("mmsi")


def _norm(value: object) -> str | None:
    return None if value is None else str(value).strip().upper()


def identity_events(today: pa.Table, previous: pa.Table | None, day: date) -> pa.Table:
    """Identity indicators: change since the last known identity, or inconsistency within a day.

    Three kinds: ``changed`` (a field differs from the last known value of the same MMSI),
    ``multiple_values_same_day`` (several values of a field seen in one day) and
    ``imo_shared_by_several_mmsi``. Comparison ignores case and surrounding spaces. A change
    may be a typing error, a data-entry difference or a legitimate renaming.

    Args:
        today: Output of ``identity_day``.
        previous: Identity state up to the previous day, or None for the first day.
        day: Archive day.

    Returns:
        One row per event, with IDENTITY_SCHEMA.
    """
    known = {r["mmsi"]: r for r in previous.to_pylist()} if previous is not None else {}
    counts = {
        "name": "n_names",
        "callsign": "n_callsigns",
        "imo": "n_imos",
        "ship_type": "n_ship_types",
    }
    events: list[dict] = []

    def add(mmsi, kind, field, old, new, details):
        old_s = None if old is None else str(old)
        new_s = None if new is None else str(new)
        events.append(
            {
                "event_id": _event_id(kind, mmsi, field, old_s, new_s, day.isoformat()),
                "mmsi": mmsi,
                "event_type": kind,
                "field": field,
                "old_value": old_s,
                "new_value": new_s,
                "observed_day": day,
                "details": details,
            }
        )

    imo_owners: dict[int, list[int]] = {}
    for row in today.to_pylist():
        mmsi = row["mmsi"]
        for field, count_col in counts.items():
            if (row[count_col] or 0) > 1:
                add(mmsi, "multiple_values_same_day", field, None, row[f"last_{field}"],
                    f"{row[count_col]} distinct values")  # fmt: skip
            before, after = known.get(mmsi, {}).get(field), row[f"last_{field}"]
            if before is not None and after is not None and _norm(before) != _norm(after):
                add(mmsi, "changed", field, before, after, None)
        if row["last_imo"] is not None:
            imo_owners.setdefault(row["last_imo"], []).append(mmsi)
    for imo, owners in imo_owners.items():
        if len(owners) > 1:
            for mmsi in owners:
                add(mmsi, "imo_shared_by_several_mmsi", "imo", None, imo,
                    f"MMSI {sorted(owners)}")  # fmt: skip

    provenance = {
        "detector": "identity",
        "detector_version": DETECTOR_VERSION,
        "parameters": json.dumps({"compare": "case-insensitive, trimmed"}),
        "source": SOURCE,
    }
    rows = [{**e, **provenance} for e in sorted(events, key=lambda e: e["event_id"])]
    return pa.Table.from_pylist(rows, schema=IDENTITY_SCHEMA)


def next_identity_state(previous: pa.Table | None, today: pa.Table, day: date) -> pa.Table:
    """Last known identity of every vessel after ``day`` (today's values win over older ones)."""
    state = {r["mmsi"]: dict(r) for r in previous.to_pylist()} if previous is not None else {}
    for row in today.to_pylist():
        current = state.setdefault(row["mmsi"], {"mmsi": row["mmsi"]})
        for field in IDENTITY_FIELDS:
            if row[f"last_{field}"] is not None:
                current[field] = row[f"last_{field}"]
        current["last_seen_day"] = day
    rows = [
        {
            "mmsi": m,
            **{f: state[m].get(f) for f in IDENTITY_FIELDS},
            "last_seen_day": state[m].get("last_seen_day"),
        }
        for m in sorted(state)
    ]
    return pa.Table.from_pylist(rows, schema=IDENTITY_STATE_SCHEMA)
