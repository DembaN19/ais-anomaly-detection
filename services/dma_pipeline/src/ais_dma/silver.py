"""Silver layer: DMA CSV (any known dialect) -> typed, UTC, flagged, de-duplicated Parquet.

The CSV is streamed in blocks and typed batch by batch; only the typed day is held in memory,
never a pandas DataFrame. Rare values are kept: a problem sets a bit of ``quality_flags``
instead of deleting the row, and rows unusable for trajectories are marked ``is_quarantined``
(kept in Silver, excluded from Gold).
"""

from __future__ import annotations

import codecs
import csv
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import IO

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

SOURCE_COLUMNS = [
    "timestamp", "mobile_type", "mmsi", "latitude", "longitude", "nav_status", "rot", "sog",
    "cog", "heading", "imo", "callsign", "name", "ship_type", "cargo_type", "width", "length",
    "fixing_device", "draught", "destination", "eta", "data_source",
    "size_a", "size_b", "size_c", "size_d",
]  # fmt: skip
KNOWN_COLUMN_COUNTS = (22, 26)
TIMESTAMP_FORMAT = "%d/%m/%Y %H:%M:%S"

FLAG_TS_INVALID = 1
FLAG_TS_OUTSIDE_DAY = 2
FLAG_LAT_SENTINEL = 4
FLAG_LON_SENTINEL = 8
FLAG_COORD_OUT_OF_RANGE = 16
FLAG_MMSI_INVALID = 32
FLAG_IMO_INVALID = 64
FLAG_SOG_SENTINEL = 128
FLAG_COG_SENTINEL = 256
FLAG_HEADING_SENTINEL = 512

_UTC = pa.timestamp("us", tz="UTC")
_SORT_KEYS = ("mmsi", "ts_utc", "latitude", "longitude")
_FLOATS = ("rot", "sog", "cog", "width", "length", "draught")
_INTS = ("heading", "size_a", "size_b", "size_c", "size_d")
_STRINGS = (
    "mobile_type", "nav_status", "callsign", "name", "ship_type", "cargo_type",
    "fixing_device", "destination", "data_source",
)  # fmt: skip

SILVER_SCHEMA = pa.schema(
    [
        ("ts_utc", _UTC),
        ("mobile_type", pa.string()),
        ("mmsi", pa.int64()),
        ("latitude", pa.float64()),
        ("longitude", pa.float64()),
        ("nav_status", pa.string()),
        ("rot", pa.float64()),
        ("sog", pa.float64()),
        ("cog", pa.float64()),
        ("heading", pa.int32()),
        ("imo", pa.int64()),
        ("callsign", pa.string()),
        ("name", pa.string()),
        ("ship_type", pa.string()),
        ("cargo_type", pa.string()),
        ("width", pa.float64()),
        ("length", pa.float64()),
        ("fixing_device", pa.string()),
        ("draught", pa.float64()),
        ("destination", pa.string()),
        ("eta", _UTC),
        ("data_source", pa.string()),
        ("size_a", pa.int32()),
        ("size_b", pa.int32()),
        ("size_c", pa.int32()),
        ("size_d", pa.int32()),
        ("quality_flags", pa.int32()),
        ("is_quarantined", pa.bool_()),
    ]
)


class DialectError(ValueError):
    """The CSV layout is not one of the known DMA dialects."""


@dataclass(frozen=True)
class Dialect:
    """Layout of one CSV file, detected from its first line."""

    delimiter: str
    has_header: bool
    encoding: str
    n_columns: int


@dataclass
class SilverStats:
    """Counters of one Silver build."""

    rows_read: int = 0
    rows_malformed: int = 0
    rows_duplicate: int = 0
    rows_quarantined: int = 0
    rows_written: int = 0


def detect_dialect(sample: bytes) -> Dialect:
    """Detect delimiter, header, encoding and column count from the head of a file.

    Args:
        sample: The first bytes of the CSV (a few KB).

    Returns:
        The dialect.

    Raises:
        DialectError: If the first line is empty or has an unknown number of columns.
    """
    encoding = "utf8"
    if sample.startswith(codecs.BOM_UTF8):
        encoding = "utf-8-sig"
    try:
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(sample, final=False)
    except UnicodeDecodeError:
        encoding, text = "latin-1", sample.decode("latin-1")
    lines = text.splitlines()
    if not lines or not lines[0].strip():
        raise DialectError("empty CSV")
    first = lines[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    n_columns = len(next(csv.reader([first], delimiter=delimiter)))
    if n_columns not in KNOWN_COLUMN_COUNTS:
        raise DialectError(f"{n_columns} columns, expected one of {KNOWN_COLUMN_COUNTS}")
    has_header = first.lstrip("# ").lower().startswith("timestamp")
    return Dialect(delimiter, has_header, encoding, n_columns)


def _null_string() -> pa.Scalar:
    return pa.scalar(None, pa.string())


def _to_float(arr: pa.ChunkedArray | pa.Array) -> pa.Array:
    """Parse decimals ('.' or ','), turning anything else into null."""
    text = pc.replace_substring(pc.utf8_trim_whitespace(arr), ",", ".")
    valid = pc.match_substring_regex(text, r"^-?\d+(\.\d+)?$")
    return pc.cast(pc.if_else(valid, text, _null_string()), pa.float64())


def _to_int(arr: pa.ChunkedArray | pa.Array) -> pa.Array:
    """Parse integers, turning anything else into null."""
    text = pc.utf8_trim_whitespace(arr)
    valid = pc.match_substring_regex(text, r"^-?\d{1,18}$")
    return pc.cast(pc.if_else(valid, text, _null_string()), pa.int64())


def _flag(condition: pa.Array, bit: int) -> pa.Array:
    """Int32 array holding ``bit`` where the condition is true (null counts as false)."""
    return pc.if_else(
        pc.fill_null(condition, False), pa.scalar(bit, pa.int32()), pa.scalar(0, pa.int32())
    )


def valid_imo(imo: pa.Array) -> pa.Array:
    """IMO number check: 7 digits and weighted checksum (weights 7..2 on the first 6 digits).

    Args:
        imo: Int64 array, possibly with nulls.

    Returns:
        Boolean array, null where the input is null.
    """
    in_range = pc.and_(pc.greater_equal(imo, 1_000_000), pc.less_equal(imo, 9_999_999))
    digits, rest = [], imo
    for _ in range(7):
        quotient = pc.divide(rest, 10)
        digits.append(pc.subtract(rest, pc.multiply(quotient, 10)))
        rest = quotient
    # digits[0] is the check digit; digits[k] (k >= 1) weighs k + 1.
    total = pc.multiply(digits[1], 2)
    for position in range(2, 7):
        total = pc.add(total, pc.multiply(digits[position], position + 1))
    remainder = pc.subtract(total, pc.multiply(pc.divide(total, 10), 10))
    return pc.and_(in_range, pc.equal(remainder, digits[0]))


def _silver_batch(batch: pa.RecordBatch, day: date, source_tz: str) -> pa.Table:
    """Type and flag one batch of raw (all-string) CSV rows.

    Args:
        batch: Raw rows, columns named as SOURCE_COLUMNS (22 or 26 of them).
        day: Archive day, to flag timestamps falling outside of it.
        source_tz: Time zone of the CSV timestamps.

    Returns:
        The batch with the SILVER_SCHEMA columns.
    """
    n = batch.num_rows
    raw = {name: batch.column(name) for name in batch.schema.names}

    def col(name: str) -> pa.Array:
        return raw.get(name, pa.nulls(n, pa.string()))

    parsed = pc.strptime(
        pc.utf8_trim_whitespace(col("timestamp")), TIMESTAMP_FORMAT, "us", error_is_null=True
    )
    ts = pc.assume_timezone(parsed, source_tz, ambiguous="earliest", nonexistent="earliest")
    ts = pc.cast(ts, _UTC)
    eta_parsed = pc.strptime(
        pc.utf8_trim_whitespace(col("eta")), TIMESTAMP_FORMAT, "us", error_is_null=True
    )
    eta = pc.cast(
        pc.assume_timezone(eta_parsed, source_tz, ambiguous="earliest", nonexistent="earliest"),
        _UTC,
    )

    mmsi = _to_int(col("mmsi"))
    lat_raw, lon_raw = _to_float(col("latitude")), _to_float(col("longitude"))
    lat_sentinel = pc.equal(lat_raw, 91.0)
    lon_sentinel = pc.equal(lon_raw, 181.0)
    lat_range = pc.or_(pc.less(lat_raw, -90.0), pc.greater(lat_raw, 90.0))
    lon_range = pc.or_(pc.less(lon_raw, -180.0), pc.greater(lon_raw, 180.0))
    lat_bad = pc.or_(pc.fill_null(lat_sentinel, False), pc.fill_null(lat_range, False))
    lon_bad = pc.or_(pc.fill_null(lon_sentinel, False), pc.fill_null(lon_range, False))
    latitude = pc.if_else(lat_bad, pa.scalar(None, pa.float64()), lat_raw)
    longitude = pc.if_else(lon_bad, pa.scalar(None, pa.float64()), lon_raw)
    mmsi_ok = pc.and_(pc.greater_equal(mmsi, 100_000_000), pc.less_equal(mmsi, 999_999_999))

    sog_raw, cog_raw, heading_raw = (
        _to_float(col("sog")),
        _to_float(col("cog")),
        _to_int(col("heading")),
    )
    sog_bad = pc.greater_equal(sog_raw, 102.3)
    cog_bad = pc.greater_equal(cog_raw, 360.0)
    heading_bad = pc.greater_equal(heading_raw, 511)
    imo_raw = _to_int(col("imo"))
    imo_ok = valid_imo(imo_raw)
    imo_bad = pc.and_(pc.is_valid(imo_raw), pc.invert(pc.fill_null(imo_ok, False)))

    day_start = pa.scalar(datetime(day.year, day.month, day.day, tzinfo=UTC), _UTC)
    outside = pc.not_equal(pc.floor_temporal(ts, unit="day"), day_start)

    flags = _flag(pc.is_null(ts), FLAG_TS_INVALID)
    for condition, bit in (
        (outside, FLAG_TS_OUTSIDE_DAY),
        (lat_sentinel, FLAG_LAT_SENTINEL),
        (lon_sentinel, FLAG_LON_SENTINEL),
        (pc.or_(pc.fill_null(lat_range, False), pc.fill_null(lon_range, False)),
         FLAG_COORD_OUT_OF_RANGE),
        (pc.invert(pc.fill_null(mmsi_ok, False)), FLAG_MMSI_INVALID),
        (imo_bad, FLAG_IMO_INVALID),
        (sog_bad, FLAG_SOG_SENTINEL),
        (cog_bad, FLAG_COG_SENTINEL),
        (heading_bad, FLAG_HEADING_SENTINEL),
    ):  # fmt: skip
        flags = pc.bit_wise_or(flags, _flag(condition, bit))

    quarantined = pc.or_(
        pc.or_(pc.is_null(ts), pc.is_null(latitude)),
        pc.or_(pc.is_null(longitude), pc.invert(pc.fill_null(mmsi_ok, False))),
    )
    null_f, null_i = pa.scalar(None, pa.float64()), pa.scalar(None, pa.int64())
    ints = {name: _to_int(col(name)) for name in _INTS}
    ints["heading"] = pc.if_else(heading_bad, null_i, heading_raw)
    floats = {name: _to_float(col(name)) for name in _FLOATS}
    floats["sog"] = pc.if_else(sog_bad, null_f, sog_raw)
    floats["cog"] = pc.if_else(cog_bad, null_f, cog_raw)

    columns: dict[str, pa.Array] = {
        "ts_utc": ts, "mmsi": mmsi, "latitude": latitude, "longitude": longitude,
        "imo": pc.if_else(pc.fill_null(imo_ok, False), imo_raw, null_i), "eta": eta,
        "quality_flags": flags, "is_quarantined": quarantined,
        **floats, **ints,
        **{name: pc.utf8_trim_whitespace(col(name)) for name in _STRINGS},
    }  # fmt: skip
    arrays = [pc.cast(columns[field.name], field.type) for field in SILVER_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=SILVER_SCHEMA)


def _csv_batches(
    stream: IO[bytes], dialect: Dialect, malformed: list[int]
) -> Iterator[pa.RecordBatch]:
    """Stream the CSV as raw all-string record batches, counting unreadable rows."""
    names = SOURCE_COLUMNS[: dialect.n_columns]

    def on_invalid(_row: pacsv.InvalidRow) -> str:
        malformed[0] += 1
        return "skip"

    reader = pacsv.open_csv(
        stream,
        read_options=pacsv.ReadOptions(
            column_names=names,
            skip_rows=1 if dialect.has_header else 0,
            encoding=dialect.encoding,
            block_size=1 << 26,
        ),
        parse_options=pacsv.ParseOptions(
            delimiter=dialect.delimiter, invalid_row_handler=on_invalid
        ),
        convert_options=pacsv.ConvertOptions(
            column_types=dict.fromkeys(names, pa.string()),
            null_values=[""],
            strings_can_be_null=True,
        ),
    )
    yield from reader


def _first_of_each_run(keys: pa.Table) -> pa.Array:
    """Mask keeping the first row of each run of rows with equal keys.

    Args:
        keys: Key columns, sorted. A null key never equals anything, so it starts a run.

    Returns:
        Boolean array, true for the rows to keep.
    """
    n = keys.num_rows
    if n < 2:
        return pa.array([True] * n, pa.bool_())
    same = None
    for name in keys.column_names:
        values = keys[name].combine_chunks()
        equal = pc.equal(values.slice(1), values.slice(0, n - 1))
        same = equal if same is None else pc.and_kleene(same, equal)
    return pa.concat_arrays([pa.array([True]), pc.invert(pc.fill_null(same, False))])


def _sort_and_drop_duplicates(parts: list[pa.Table]) -> tuple[pa.Table, int]:
    """Sort rows on (mmsi, ts_utc, latitude, longitude) and drop rows repeating the previous one.

    Same result as ``sort_by`` then a filter, but the table is rebuilt one column at a time,
    each source column being released once copied. Whole-table copies put the peak at about
    three times the typed day (9 GB for the 14 M rows of 2025-01-01), and the Airflow worker
    was killed for lack of memory.

    Args:
        parts: Typed batches, all with the same schema. The list is emptied, so that the
            unsorted rows are freed as the sorted table is built.

    Returns:
        The sorted, de-duplicated table and the number of rows dropped.
    """
    table = pa.concat_tables(parts)
    parts.clear()
    sort_keys = [(name, "ascending") for name in _SORT_KEYS]
    order = pc.sort_indices(table.select(list(_SORT_KEYS)), sort_keys=sort_keys)
    order = order.filter(_first_of_each_run(table.select(list(_SORT_KEYS)).take(order)))
    schema, n_rows = table.schema, table.num_rows
    columns = {name: table.column(name) for name in schema.names}
    del table
    sorted_columns = [columns.pop(name).take(order) for name in schema.names]
    return pa.Table.from_arrays(sorted_columns, schema=schema), n_rows - len(order)


def build_silver(
    stream: IO[bytes], head: bytes, day: date, source_tz: str = "UTC"
) -> tuple[pa.Table, SilverStats]:
    """Turn one day's CSV into the Silver table.

    Args:
        stream: Readable binary CSV positioned at its start.
        head: The first bytes of the same CSV, for dialect detection.
        day: Archive day.
        source_tz: Time zone of the CSV timestamps.

    Returns:
        The sorted, de-duplicated Silver table and its counters.
    """
    dialect = detect_dialect(head)
    malformed = [0]
    stats = SilverStats()
    parts = []
    for batch in _csv_batches(stream, dialect, malformed):
        stats.rows_read += batch.num_rows
        # Most duplicates sit in the same block (one message heard by several stations):
        # dropping them here keeps the whole typed day smaller in memory.
        typed, dropped = _sort_and_drop_duplicates([_silver_batch(batch, day, source_tz)])
        stats.rows_duplicate += dropped
        parts.append(typed)
    if parts:
        table, dropped = _sort_and_drop_duplicates(parts)
        stats.rows_duplicate += dropped
    else:
        table = SILVER_SCHEMA.empty_table()
    stats.rows_malformed = malformed[0]
    stats.rows_written = table.num_rows
    stats.rows_quarantined = pc.sum(table["is_quarantined"].cast(pa.int64())).as_py() or 0
    return table, stats
