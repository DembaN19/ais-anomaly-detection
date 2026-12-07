import csv
import io
from datetime import UTC, date, datetime

import httpx
import pyarrow as pa
import pytest
import sqlalchemy as sa

from services.dma_pipeline.src.ais_dma import referentials, sanctions, sanctions_job, serving
from services.dma_pipeline.src.ais_dma.events import IDENTITY_STATE_SCHEMA

UK_HEADER = (
    "Last Updated,Unique ID,OFSI Group ID,UN Reference Number,Name 6,Name 1,Name 2,Name 3,"
    "Name 4,Name 5,Name type,Alias strength,Title,Name non-latin script,Non-latin script type,"
    "Non-latin script language,Regime Name,Designation Type,Designation source,"
    "Sanctions Imposed,Other Information,UK Statement of Reasons,Address Line 1,"
    "Address Line 2,Address Line 3,Address Line 4,Address Line 5,Address Line 6,"
    "Address Postal Code,Address Country,Phone number,Website,Email address,Date Designated,"
    "D.O.B,Nationality(/ies),National Identifier number,"
    "National Identifier additional information,Passport number,"
    "Passport additional information,Position,Gender,Town of birth,Country of birth,"
    "Type of entity,Subsidiaries,Parent company,Business registration number (s),IMO number,"
    "Current owner/operator (s),Previous owner/operator (s),Current believed flag of ship,"
    "Previous flags,Type of ship,Tonnage of ship,Length of ship,Year Built,"
    "Hull identification number (HIN)"
)


def _uk_csv(rows: list[dict]) -> bytes:
    header = UK_HEADER.split(",")
    buffer = io.StringIO()
    buffer.write("Report Date: 02-Dec-2026\n")
    writer = csv.DictWriter(buffer, fieldnames=header)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in header})
    return buffer.getvalue().encode()


UK = _uk_csv(
    [
        {"Unique ID": "RUS1", "Name 6": "ALIAS ONE", "Name type": "Alias",
         "IMO number": "9321483", "Regime Name": "Russia", "Date Designated": "20/05/2025",
         "Current owner/operator (s)": "Owner Co", "Current believed flag of ship": "Gabon"},
        {"Unique ID": "RUS1", "Name 6": "SEA STAR", "Name type": "Primary Name",
         "IMO number": "9321483", "Regime Name": "Russia", "Date Designated": "20/05/2025"},
        {"Unique ID": "IND1", "Name 6": "John Doe", "Name type": "Primary Name"},
    ]
)  # fmt: skip
OFAC = (
    b'4243,"EBANO","vessel","CUBA",-0- ,-0- ,"General Cargo","2595","1865","Panama",-0- ,'
    b'"Vessel Registration Identification IMO 7406784; MMSI 353136000; Linked To: ACME LTD."\n'
    b'36,"AEROCARIBBEAN AIRLINES",-0- ,"CUBA",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- \n'
)
OPENSANCTIONS = (
    b'"type","caption","imo","risk","countries","flag","mmsi","id","url","datasets","aliases"\n'
    b'"VESSEL","Bratsk","IMO9411020","sanction;mare.shadow","","","","eu-1","https://os/eu-1",'
    b'"eu_journal_sanctions;ua_war_sanctions;gb_fcdo_sanctions",""\n'
    b'"VESSEL","Port Boat","IMO9074729","mare.detained","","pa","","tok-1","https://os/t",'
    b'"tokyo_mou_detention",""\n'
    b'"ORGANIZATION","Acme","","sanction","","","","org-1","https://os/o","us_ofac_sdn",""\n'
)


def test_uk_report_date_and_one_entry_per_ship_with_its_aliases():
    assert referentials.report_date(referentials.UK_FCDO, UK) == "2026-12-02"
    (entry,) = referentials.parse_uk(UK)
    assert entry["entry_id"] == "RUS1" and entry["vessel_name"] == "SEA STAR"
    assert entry["aliases"] == "ALIAS ONE" and entry["imo"] == 9321483
    assert entry["designation_date"] == date(2025, 5, 20) and entry["programme"] == "Russia"
    assert entry["linked_entities"] == "Owner Co" and entry["nature"] == "sanction"


def test_ofac_vessels_get_imo_mmsi_and_links_from_the_remarks():
    (entry,) = referentials.parse_ofac(OFAC)
    assert (entry["imo"], entry["mmsi"]) == (7406784, 353136000)
    assert entry["linked_entities"] == "ACME LTD" and entry["designation_date"] is None
    assert entry["flag"] == "Panama" and entry["programme"] == "CUBA"


def test_opensanctions_keeps_natures_apart_and_skips_official_copies():
    entries = {(e["dataset"], e["nature"]) for e in referentials.parse_opensanctions(OPENSANCTIONS)}
    assert entries == {
        ("eu_journal_sanctions", "sanction"),
        ("ua_war_sanctions", "shadow_fleet_flag"),  # a third-party flag, not a sanction
        ("tokyo_mou_detention", "port_state_detention"),
    }


def _entries(rows: list[dict]) -> pa.Table:
    base = {f.name: None for f in referentials.ENTRY_SCHEMA}
    full = [
        {**base, "source": "s", "dataset": "d", "nature": "sanction", "snapshot_id": "x", **r}
        for r in rows
    ]
    return pa.Table.from_pylist(full, schema=referentials.ENTRY_SCHEMA)


def _vessels(rows: list[dict]) -> pa.Table:
    base = {f.name: None for f in IDENTITY_STATE_SCHEMA}
    return pa.Table.from_pylist([{**base, **r} for r in rows], schema=IDENTITY_STATE_SCHEMA)


@pytest.mark.parametrize(
    ("vessel", "entry", "method", "confidence", "review"),
    [
        ({"imo": 9321483, "name": "Sea-Star"}, {"imo": 9321483, "vessel_name": "SEA STAR"},
         "imo", 0.95, False),
        ({"imo": 9321483, "name": "OTHER NAME"}, {"imo": 9321483, "vessel_name": "SEA STAR"},
         "imo", 0.8, True),
        ({"imo": 9074729, "name": "X"}, {"mmsi": 219000001, "vessel_name": "Y"},
         "mmsi", 0.6, True),
        ({"name": "SEA STAR"}, {"vessel_name": "SEA STAR", "imo": 9321483}, "name", 0.3, True),
    ],
)  # fmt: skip
def test_match_method_confidence_and_review(vessel, entry, method, confidence, review):
    table = sanctions.match(
        _vessels([{"mmsi": 219000001, **vessel}]), _entries([{"entry_id": "e1", **entry}])
    )
    (row,) = table.to_pylist()
    assert (row["match_method"], row["confidence"], row["review_required"]) == (
        method, confidence, review,
    )  # fmt: skip


def test_name_alone_is_not_used_when_the_vessel_broadcasts_an_imo_or_the_name_is_short():
    entries = _entries([{"entry_id": "e1", "vessel_name": "SEA STAR"},
                        {"entry_id": "e2", "vessel_name": "ODA"}])  # fmt: skip
    vessels = _vessels([{"mmsi": 1, "imo": 9074729, "name": "SEA STAR"},
                        {"mmsi": 2, "name": "ODA"}])  # fmt: skip
    assert sanctions.match(vessels, entries).num_rows == 0


def test_an_entry_matched_by_imo_and_mmsi_appears_once_with_the_imo_method():
    entries = _entries([{"entry_id": "e1", "imo": 9321483, "mmsi": 219000001}])
    vessels = _vessels([{"mmsi": 219000001, "imo": 9321483}])
    (row,) = sanctions.match(vessels, entries).to_pylist()
    assert row["match_method"] == "imo"


def test_match_id_is_stable_across_runs():
    entries = _entries([{"entry_id": "e1", "imo": 9321483}])
    vessels = _vessels([{"mmsi": 219000001, "imo": 9321483}])
    first = sanctions.match(vessels, entries)["match_id"].to_pylist()
    assert first == sanctions.match(vessels, entries)["match_id"].to_pylist()


def _lists(request: httpx.Request) -> httpx.Response:
    for source, payload in (("fcdo", UK), ("ofac", OFAC), ("opensanctions", OPENSANCTIONS)):
        if source in request.url.host:
            return httpx.Response(200, content=payload)
    return httpx.Response(404)


def test_snapshots_keep_the_raw_file_and_its_provenance(tmp_path):
    from pyarrow import fs

    filesystem, root = fs.LocalFileSystem(), str(tmp_path)
    client = httpx.Client(transport=httpx.MockTransport(_lists))
    now = datetime(2026, 12, 6, 7, tzinfo=UTC)
    snapshots, entries = referentials.refresh(
        client, filesystem, root, list(referentials.REFERENTIALS), now
    )
    assert [s.source for s in snapshots] == list(referentials.REFERENTIALS)
    uk = snapshots[0]
    assert uk.report_date == "2026-12-02" and len(uk.sha256) == 64
    with filesystem.open_input_stream(uk.path) as stored:
        assert stored.read() == UK
    assert entries.num_rows == 1 + 1 + 3
    assert referentials.latest_entries_day(filesystem, root) == date(2026, 12, 6)


def test_job_matches_the_fleet_and_reviews_survive_a_new_run(ctx):
    from services.dma_pipeline.src.ais_dma import pipeline

    pipeline.process_day(ctx, date(2025, 3, 1))  # vessel 219000002 broadcasts IMO 9321483
    ctx.http = httpx.Client(transport=httpx.MockTransport(_lists))
    assert len(sanctions_job.refresh_referentials(ctx)) == 3
    assert sanctions_job.match_latest(ctx) >= 1
    with ctx.engine.connect() as conn:
        match_id, mmsi, authority = conn.execute(
            sa.text("select match_id, mmsi, authority from sanctions_matches "
                    "where match_method = 'imo' and mmsi = 219000002")
        ).one()  # fmt: skip
    assert mmsi == 219000002 and authority.startswith("United Kingdom")
    serving.record_review(ctx.engine, match_id, "rejected", "analyst", "different hull")
    sanctions_job.match_latest(ctx)
    with ctx.engine.connect() as conn:
        statuses = conn.execute(sa.text("select status from match_reviews")).scalars().all()
        snapshots = conn.execute(sa.text("select count(*) from referential_snapshots")).scalar()
    assert statuses == ["rejected"] and snapshots == 3
    with pytest.raises(ValueError):
        serving.record_review(ctx.engine, match_id, "guilty", "analyst", None)
