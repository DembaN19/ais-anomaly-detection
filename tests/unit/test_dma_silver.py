import io
from datetime import UTC, date, datetime

import pytest

from services.dma_pipeline.src.ais_dma import silver

HEADER = (
    "# Timestamp,Type of mobile,MMSI,Latitude,Longitude,Navigational status,ROT,SOG,COG,"
    "Heading,IMO,Callsign,Name,Ship type,Cargo type,Width,Length,"
    "Type of position fixing device,Draught,Destination,ETA,Data source type,A,B,C,D"
)
DAY = date(2025, 3, 1)


def _row(ts="01/03/2025 00:00:00", mmsi="219002857", lat="55.6791", lon="12.5935", sog="0.0",
         cog="270.3", heading="297", imo="9074729", name="NORDIC", mobile="Class A"):  # fmt: skip
    return (
        f"{ts},{mobile},{mmsi},{lat},{lon},Under way using engine,0.0,{sog},{cog},{heading},"
        f"{imo},OXAB,{name},Cargo,,20,150,GPS,8.5,HAMBURG,,AIS,10,140,5,15"
    )


def _build(text: str, encoding: str = "utf-8"):
    data = text.encode(encoding)
    return silver.build_silver(io.BytesIO(data), data[:4096], DAY)


def test_comma_dialect_with_header():
    table, stats = _build("\n".join([HEADER, _row(), _row(ts="01/03/2025 00:05:00", sog='"3,5"')]))
    assert stats.rows_read == 2 and stats.rows_written == 2
    assert table["ts_utc"][0].as_py() == datetime(2025, 3, 1, 0, 0, tzinfo=UTC)
    assert table["imo"][0].as_py() == 9074729
    assert table["latitude"][0].as_py() == pytest.approx(55.6791)
    assert table["sog"][1].as_py() == pytest.approx(3.5)  # decimal comma tolerated
    assert table["size_a"][0].as_py() == 10 and not table["is_quarantined"][0].as_py()


def test_semicolon_headerless_with_decimal_commas():
    fields = _row().split(",")
    line = ";".join(fields).replace("55.6791", "55,6791").replace("12.5935", "12,5935")
    table, stats = _build(line + "\n")
    assert stats.rows_written == 1
    assert table["latitude"][0].as_py() == pytest.approx(55.6791)
    assert table["longitude"][0].as_py() == pytest.approx(12.5935)


def test_22_column_dialect_has_null_sizes():
    header22 = ",".join(HEADER.split(",")[:22])
    row22 = ",".join(_row().split(",")[:22])
    table, _ = _build(header22 + "\n" + row22 + "\n")
    assert table["size_a"][0].as_py() is None and table["mmsi"][0].as_py() == 219002857


def test_sentinels_flags_and_quarantine():
    rows = [
        _row(lat="91", lon="181"),  # position not available
        _row(ts="01/03/2025 00:01:00", heading="511", sog="102.3", cog="360", imo="1234568"),
        _row(ts="01/03/2025 00:02:00", mmsi="1234"),
        _row(ts="02/03/2025 00:00:00"),  # outside the archive day
    ]
    table, stats = _build("\n".join([HEADER, *rows]))
    by_ts = {
        row["ts_utc"].isoformat(): (row["quality_flags"], row["is_quarantined"])
        for row in table.to_pylist()
    }
    assert stats.rows_quarantined == 2
    f0, q0 = by_ts["2025-03-01T00:00:00+00:00"]
    assert q0 and f0 & silver.FLAG_LAT_SENTINEL and f0 & silver.FLAG_LON_SENTINEL
    f1, q1 = by_ts["2025-03-01T00:01:00+00:00"]
    assert not q1 and f1 & silver.FLAG_IMO_INVALID and f1 & silver.FLAG_HEADING_SENTINEL
    assert f1 & silver.FLAG_SOG_SENTINEL and f1 & silver.FLAG_COG_SENTINEL
    f2, q2 = by_ts["2025-03-01T00:02:00+00:00"]
    assert q2 and f2 & silver.FLAG_MMSI_INVALID
    f3, q3 = by_ts["2025-03-02T00:00:00+00:00"]
    assert not q3 and f3 & silver.FLAG_TS_OUTSIDE_DAY
    flagged = next(r for r in table.to_pylist() if r["ts_utc"].minute == 1)
    assert flagged["heading"] is None and flagged["imo"] is None
    assert flagged["sog"] is None and flagged["cog"] is None


def test_exact_duplicates_are_removed_and_output_is_sorted():
    rows = [_row(ts="01/03/2025 00:05:00"), _row(), _row(), _row(mmsi="219000001")]
    table, stats = _build("\n".join([HEADER, *rows]))
    assert stats.rows_duplicate == 1 and stats.rows_written == 3
    assert table["mmsi"].to_pylist() == [219000001, 219002857, 219002857]


def test_sort_and_dedup_matches_a_full_sort_on_chunked_keys_with_nulls():
    import pyarrow as pa

    # Given a table split in chunks, with duplicates across chunks and null keys
    keys = [
        (2, 10, 55.0, 12.0), (1, 5, 55.0, 12.0), (2, 10, 55.0, 12.0), (None, 1, 1.0, 1.0),
        (1, 5, None, 12.0), (1, 5, None, 12.0), (2, 10, 55.0, 12.0), (1, 4, 55.0, 12.0),
    ]  # fmt: skip
    key_names = ("mmsi", "ts_utc", "latitude", "longitude")
    columns = {name: [key[i] for key in keys] for i, name in enumerate(key_names)}
    whole = pa.table({**columns, "payload": list(range(len(keys)))})
    chunked = pa.concat_tables([whole.slice(0, 3), whole.slice(3, 2), whole.slice(5)])
    rows = whole.sort_by([(k, "ascending") for k in key_names]).to_pylist()
    expected = [
        row
        for previous, row in zip([None, *rows], rows, strict=False)
        if previous is None
        or any(row[k] is None for k in key_names)
        or any(row[k] != previous[k] for k in key_names)
    ]

    # When sorting and de-duplicating without copying the whole table
    result, dropped = silver._sort_and_drop_duplicates([chunked])

    # Then rows, order and the duplicate count are the same as a full sort
    assert result.to_pylist() == expected
    assert dropped == len(rows) - len(expected) == 2


def test_malformed_rows_are_counted_not_fatal():
    table, stats = _build("\n".join([HEADER, _row(), "only,three,fields", _row(mmsi="219000002")]))
    assert stats.rows_malformed == 1 and stats.rows_written == 2


def test_unknown_dialect_is_rejected():
    with pytest.raises(silver.DialectError):
        silver.detect_dialect(b"a,b,c\n1,2,3\n")


def test_latin1_encoding_is_detected():
    table, _ = _build("\n".join([HEADER, _row(name="SØNDERBORG")]), encoding="latin-1")
    assert table["name"][0].as_py() == "SØNDERBORG"


@pytest.mark.parametrize(
    ("imo", "expected"),
    [(9074729, True), (9074728, False), (123, False), (0, False)],
)
def test_imo_checksum(imo, expected):
    import pyarrow as pa

    assert silver.valid_imo(pa.array([imo], pa.int64()))[0].as_py() is expected
