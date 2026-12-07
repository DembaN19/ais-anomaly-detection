"""Sanctions and vessel referentials: dated snapshots, then one normalised list of entries.

Sources retained at step 1 (``docs/cdc-v2/01-sources.md`` §3): the official UK (FCDO) and US
(OFAC SDN) lists, and OpenSanctions ``maritime`` for the EU (OJ annex XLII) and the UN (1718)
vessels, which have no official structured export. Each snapshot is kept with its authority,
URL, retrieval time, report date and SHA-256 (the files are small): a match can always be
traced to the exact file it came from.

Three natures are never mixed (cahier §2): a ``sanction`` is a designation by a named
authority; ``shadow_fleet_flag`` is a classification made by a third party (OpenSanctions),
not a sanction; ``port_state_detention`` is a port-state control detention. Anything else is
``context``. Nothing here states that a vessel is Russian or illicit: owners, operators and
links are copied as published, with their source.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime

import httpx
import pyarrow as pa
from pyarrow import fs

from services.dma_pipeline.src.ais_dma.io import exists, write_parquet

PARSER_VERSION = "1"


@dataclass(frozen=True)
class ReferentialSource:
    """A list to snapshot.

    Attributes:
        name: Short name, used in paths and in every entry.
        url: Download URL (checked at step 1).
        authority: Who publishes it.
        file_name: Name of the stored file.
    """

    name: str
    url: str
    authority: str
    file_name: str


UK_FCDO = ReferentialSource(
    "uk_fcdo",
    "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv",
    "United Kingdom - FCDO (UK Sanctions List)",
    "UK-Sanctions-List.csv",
)
US_OFAC = ReferentialSource(
    "us_ofac_sdn",
    "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV",
    "United States - Treasury OFAC (SDN List)",
    "SDN.CSV",
)
OPENSANCTIONS = ReferentialSource(
    "opensanctions_maritime",
    "https://data.opensanctions.org/datasets/latest/maritime/maritime.csv",
    "OpenSanctions (aggregator, non-commercial licence)",
    "maritime.csv",
)
REFERENTIALS = {source.name: source for source in (UK_FCDO, US_OFAC, OPENSANCTIONS)}

# OpenSanctions datasets kept as designations, with the authority behind them. UK and US come
# from their own official files, so their OpenSanctions copies are skipped (no double count).
OS_SANCTION_DATASETS = {
    "eu_journal_sanctions": "European Union - Official Journal (Reg. 833/2014 annex XLII)",
    "un_1718_vessels": "United Nations Security Council - 1718 Committee",
    "ca_dfatd_sema_sanctions": "Canada - Global Affairs (SEMA)",
    "ch_seco_sanctions": "Switzerland - SECO",
}
OS_SKIPPED_DATASETS = {"gb_fcdo_sanctions", "us_ofac_sdn", "us_trade_csl"}

ENTRY_SCHEMA = pa.schema(
    [
        ("source", pa.string()),
        ("authority", pa.string()),
        ("dataset", pa.string()),
        ("entry_id", pa.string()),
        ("nature", pa.string()),
        ("vessel_name", pa.string()),
        ("aliases", pa.string()),
        ("imo", pa.int64()),
        ("mmsi", pa.int64()),
        ("flag", pa.string()),
        ("programme", pa.string()),
        ("designation_date", pa.date32()),
        ("linked_entities", pa.string()),
        ("evidence_url", pa.string()),
        ("snapshot_id", pa.string()),
        ("snapshot_date", pa.date32()),
    ]
)


@dataclass(frozen=True)
class Snapshot:
    """Provenance of one downloaded list."""

    snapshot_id: str
    source: str
    authority: str
    url: str
    retrieved_at: str
    report_date: str | None
    sha256: str
    size_bytes: int
    path: str
    parser_version: str = PARSER_VERSION


def snapshot_dir(root: str, source: str, day: date) -> str:
    """Directory of the snapshot of a list taken on ``day``."""
    return f"{root}/referentials/{source}/date={day:%Y-%m-%d}"


def take_snapshot(
    client: httpx.Client,
    source: ReferentialSource,
    filesystem: fs.FileSystem,
    root: str,
    now: datetime | None = None,
) -> tuple[Snapshot, bytes]:
    """Download a list and store it unchanged with a ``snapshot.json`` describing it.

    Args:
        client: HTTP client (redirects followed).
        source: The list.
        filesystem: Target filesystem.
        root: Store root.
        now: Retrieval time (default: now, UTC).

    Returns:
        The snapshot description and the raw bytes.

    Raises:
        httpx.HTTPStatusError: If the server does not answer 200.
    """
    now = now or datetime.now(UTC)
    response = client.get(source.url)
    response.raise_for_status()
    content = response.content
    sha = hashlib.sha256(content).hexdigest()
    directory = snapshot_dir(root, source.name, now.date())
    snapshot = Snapshot(
        snapshot_id=f"{source.name}:{now:%Y-%m-%d}:{sha[:12]}",
        source=source.name,
        authority=source.authority,
        url=source.url,
        retrieved_at=now.isoformat(),
        report_date=report_date(source, content),
        sha256=sha,
        size_bytes=len(content),
        path=f"{directory}/{source.file_name}",
    )
    _write_bytes(filesystem, snapshot.path, content)
    _write_bytes(
        filesystem, f"{directory}/snapshot.json", json.dumps(asdict(snapshot), indent=2).encode()
    )
    return snapshot, content


def _write_bytes(filesystem: fs.FileSystem, path: str, content: bytes) -> None:
    """Write a small file (directories created on local filesystems)."""
    if isinstance(filesystem, fs.LocalFileSystem):
        filesystem.create_dir(path.rsplit("/", 1)[0], recursive=True)
    with filesystem.open_output_stream(path) as sink:
        sink.write(content)


def report_date(source: ReferentialSource, content: bytes) -> str | None:
    """Publication date printed in the file, when the format has one (UK: first line)."""
    if source is not UK_FCDO:
        return None
    first = content[:200].decode("utf-8-sig", "replace").splitlines()[0]
    match = re.search(r"Report Date:\s*(\d{2}-\w{3}-\d{4})", first)
    if not match:
        return None
    return datetime.strptime(match.group(1), "%d-%b-%Y").date().isoformat()


_IMO = re.compile(r"\bIMO\s*(?:number\s*)?(\d{7})\b", re.IGNORECASE)
_MMSI = re.compile(r"\bMMSI\s*(\d{9})\b", re.IGNORECASE)
_LINKED = re.compile(r"Linked To:\s*([^.;]+)", re.IGNORECASE)


def _first_int(pattern: re.Pattern[str], text: str | None) -> int | None:
    match = pattern.search(text or "")
    return int(match.group(1)) if match else None


def _clean(value: str | None) -> str | None:
    """Strip a field; the OFAC null marker ``-0-`` and blanks become None."""
    value = (value or "").strip()
    return None if value in {"", "-0-"} else value


def _parse_date(value: str | None) -> date | None:
    """Parse the date formats of the lists (dd/mm/yyyy, yyyy-mm-dd)."""
    value = _clean(value)
    if not value:
        return None
    for layout in ("%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(value[:11].strip(), layout).date()
        except ValueError:
            continue
    return None


def parse_uk(content: bytes) -> Iterator[dict]:
    """Ship entries of the UK Sanctions List (one row per name; grouped by Unique ID).

    Args:
        content: The CSV as downloaded (first line ``Report Date: ...``, then the header).

    Yields:
        One entry per designated ship having an IMO number.
    """
    lines = content.decode("utf-8-sig", "replace").splitlines()
    start = 1 if lines and lines[0].startswith("Report Date") else 0
    ships: dict[str, dict] = {}
    for row in csv.DictReader(io.StringIO("\n".join(lines[start:]))):
        imo = _first_int(re.compile(r"(\d{7})"), row.get("IMO number"))
        if imo is None:
            continue
        uid = row.get("Unique ID", "")
        name = _clean(row.get("Name 6"))
        entry = ships.setdefault(uid, {"names": [], "row": row, "imo": imo})
        if name:
            entry["names"].append(name)
        if (row.get("Name type") or "").lower().startswith("primary name") and name:
            entry["primary"] = name
    for uid, ship in ships.items():
        row = ship["row"]
        primary = ship.get("primary") or (ship["names"][0] if ship["names"] else None)
        owners = "; ".join(
            filter(None, (_clean(row.get("Current owner/operator (s)")),
                          _clean(row.get("Previous owner/operator (s)"))))
        )  # fmt: skip
        yield {
            "authority": UK_FCDO.authority,
            "dataset": "uk_sanctions_list",
            "entry_id": uid,
            "nature": "sanction",
            "vessel_name": primary,
            "aliases": "; ".join(n for n in dict.fromkeys(ship["names"]) if n != primary) or None,
            "imo": ship["imo"],
            "mmsi": None,
            "flag": _clean(row.get("Current believed flag of ship")),
            "programme": _clean(row.get("Regime Name")),
            "designation_date": _parse_date(row.get("Date Designated")),
            "linked_entities": owners or None,
            "evidence_url": UK_FCDO.url,
        }


OFAC_COLUMNS = [
    "ent_num", "name", "sdn_type", "program", "title", "call_sign", "vessel_type", "tonnage",
    "grt", "vessel_flag", "vessel_owner", "remarks",
]  # fmt: skip


def parse_ofac(content: bytes) -> Iterator[dict]:
    """Vessel entries of the OFAC SDN CSV (no header; IMO and MMSI inside the remarks).

    Args:
        content: SDN.CSV as downloaded.

    Yields:
        One entry per ``vessel`` row; the CSV carries no designation date.
    """
    reader = csv.reader(io.StringIO(content.decode("utf-8", "replace")))
    for values in reader:
        if len(values) < len(OFAC_COLUMNS):
            continue
        row = dict(zip(OFAC_COLUMNS, values, strict=False))
        if (_clean(row["sdn_type"]) or "").lower() != "vessel":
            continue
        remarks = _clean(row["remarks"])
        linked = "; ".join(m.strip() for m in _LINKED.findall(remarks or ""))
        owner = _clean(row["vessel_owner"])
        yield {
            "authority": US_OFAC.authority,
            "dataset": "sdn",
            "entry_id": _clean(row["ent_num"]),
            "nature": "sanction",
            "vessel_name": _clean(row["name"]),
            "aliases": None,
            "imo": _first_int(_IMO, remarks),
            "mmsi": _first_int(_MMSI, remarks),
            "flag": _clean(row["vessel_flag"]),
            "programme": (_clean(row["program"]) or "").replace("] [", "; ") or None,
            "designation_date": None,
            "linked_entities": "; ".join(filter(None, (owner, linked))) or None,
            "evidence_url": f"https://sanctionssearch.ofac.treas.gov/Details.aspx?id={row['ent_num']}",
        }


def os_nature(risk: str) -> str:
    """Nature of a non-designation OpenSanctions dataset, from the entity's risk tags."""
    tags = set(risk.split(";"))
    if "mare.shadow" in tags:
        return "shadow_fleet_flag"
    if "mare.detained" in tags:
        return "port_state_detention"
    return "context"


def parse_opensanctions(content: bytes) -> Iterator[dict]:
    """Vessel entries of OpenSanctions ``maritime``, one per (entity, dataset).

    Designations only for the authorities of ``OS_SANCTION_DATASETS``; the UK and US copies
    are skipped (their official files are used); every other dataset keeps its own nature.

    Args:
        content: maritime.csv as downloaded.

    Yields:
        Entries with the dataset each one comes from.
    """
    for row in csv.DictReader(io.StringIO(content.decode("utf-8", "replace"))):
        if row.get("type") != "VESSEL":
            continue
        imo = _first_int(re.compile(r"(\d{7})"), row.get("imo"))
        mmsi = _first_int(re.compile(r"^(\d{9})$"), (row.get("mmsi") or "").split(";")[0])
        for dataset in filter(None, (row.get("datasets") or "").split(";")):
            if dataset in OS_SKIPPED_DATASETS:
                continue
            authority = OS_SANCTION_DATASETS.get(dataset)
            yield {
                "authority": authority or f"{OPENSANCTIONS.authority}: {dataset}",
                "dataset": dataset,
                "entry_id": row["id"],
                "nature": "sanction" if authority else os_nature(row.get("risk", "")),
                "vessel_name": _clean(row.get("caption")),
                "aliases": _clean(row.get("aliases")),
                "imo": imo,
                "mmsi": mmsi,
                "flag": _clean(row.get("flag")),
                "programme": None,
                "designation_date": None,
                "linked_entities": None,
                "evidence_url": _clean(row.get("url")),
            }


PARSERS: dict[str, Callable[[bytes], Iterator[dict]]] = {
    UK_FCDO.name: parse_uk,
    US_OFAC.name: parse_ofac,
    OPENSANCTIONS.name: parse_opensanctions,
}


def entries_table(snapshot: Snapshot, content: bytes) -> pa.Table:
    """Normalised entries of one snapshot.

    Args:
        snapshot: Its provenance.
        content: The raw file.

    Returns:
        A table with ENTRY_SCHEMA.
    """
    snapshot_day = date.fromisoformat(snapshot.retrieved_at[:10])
    rows = [
        {**entry, "source": snapshot.source, "snapshot_id": snapshot.snapshot_id,
         "snapshot_date": snapshot_day}
        for entry in PARSERS[snapshot.source](content)
    ]  # fmt: skip
    return pa.Table.from_pylist(rows, schema=ENTRY_SCHEMA)


def entries_key(root: str, day: date) -> str:
    """Key of the merged normalised entries of the snapshots taken on ``day``."""
    return f"{root}/referentials/entries/date={day:%Y-%m-%d}/part.parquet"


def refresh(
    client: httpx.Client,
    filesystem: fs.FileSystem,
    root: str,
    sources: list[str],
    now: datetime | None = None,
) -> tuple[list[Snapshot], pa.Table]:
    """Snapshot every list and write their merged entries for the day.

    Args:
        client: HTTP client.
        filesystem: Target filesystem.
        root: Store root.
        sources: Names from REFERENTIALS.
        now: Retrieval time (default: now, UTC).

    Returns:
        The snapshots and the merged entries.
    """
    now = now or datetime.now(UTC)
    snapshots, tables = [], []
    for name in sources:
        snapshot, content = take_snapshot(client, REFERENTIALS[name], filesystem, root, now)
        snapshots.append(snapshot)
        tables.append(entries_table(snapshot, content))
    merged = pa.concat_tables(tables) if tables else ENTRY_SCHEMA.empty_table()
    write_parquet(filesystem, entries_key(root, now.date()), merged)
    return snapshots, merged


def latest_entries_day(filesystem: fs.FileSystem, root: str) -> date | None:
    """Day of the most recent merged entries, or None if no snapshot was ever taken."""
    selector = fs.FileSelector(f"{root}/referentials/entries", allow_not_found=True)
    days = [
        date.fromisoformat(info.base_name.removeprefix("date="))
        for info in filesystem.get_file_info(selector)
        if info.type == fs.FileType.Directory and info.base_name.startswith("date=")
    ]
    days = [day for day in days if exists(filesystem, entries_key(root, day))]
    return max(days) if days else None
