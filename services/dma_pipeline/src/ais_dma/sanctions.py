"""Match the vessels seen in the AIS data against the referential entries (explainable rules).

Rules, in order of trust (``docs/cdc-v2/01-sources.md`` §3.3):

1. ``imo``: the IMO broadcast by the vessel equals the IMO of the entry. Confidence 0.95 when the
   names also agree, 0.8 otherwise (and a person must review it: the IMO may be mistyped
   or spoofed in AIS).
2. ``mmsi``: same MMSI, no IMO match for that entry. Confidence 0.6, always reviewed (an MMSI
   can be reassigned to another vessel).
3. ``name``: same normalised name, the vessel broadcasts no IMO. Confidence 0.3, always reviewed.

A match states that an AIS identity corresponds to a published entry, nothing more: its
``nature`` says whether that entry is a sanction, a third-party flag or a detention, and the
status is the one of the snapshot (``snapshot_date``), not a historical status.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict

import pyarrow as pa

MATCHER_VERSION = "1"
MIN_NAME_LENGTH = 4
CONFIDENCE = {"imo": 0.95, "imo_name_differs": 0.8, "mmsi": 0.6, "name": 0.3}

MATCH_SCHEMA = pa.schema(
    [
        ("match_id", pa.string()),
        ("mmsi", pa.int64()),
        ("ais_imo", pa.int64()),
        ("ais_name", pa.string()),
        ("ais_callsign", pa.string()),
        ("last_seen_day", pa.date32()),
        ("source", pa.string()),
        ("authority", pa.string()),
        ("dataset", pa.string()),
        ("entry_id", pa.string()),
        ("nature", pa.string()),
        ("list_name", pa.string()),
        ("list_imo", pa.int64()),
        ("list_mmsi", pa.int64()),
        ("flag", pa.string()),
        ("programme", pa.string()),
        ("designation_date", pa.date32()),
        ("linked_entities", pa.string()),
        ("evidence_url", pa.string()),
        ("snapshot_id", pa.string()),
        ("snapshot_date", pa.date32()),
        ("match_method", pa.string()),
        ("names_agree", pa.bool_()),
        ("confidence", pa.float64()),
        ("review_required", pa.bool_()),
        ("matcher_version", pa.string()),
    ]
)


def normalise_name(name: str | None) -> str | None:
    """Upper case, punctuation removed, spaces collapsed; None when too short to compare."""
    if not name:
        return None
    cleaned = " ".join(re.sub(r"[^\w ]", " ", name.upper()).split())
    return cleaned if len(cleaned) >= MIN_NAME_LENGTH else None


def _entry_names(entry: dict) -> set[str]:
    """Normalised primary name and aliases of an entry."""
    names = [entry.get("vessel_name")] + (entry.get("aliases") or "").split(";")
    return {n for n in (normalise_name(name) for name in names) if n}


def _index(entries: list[dict]) -> dict[str, dict]:
    """Entries indexed by IMO, MMSI and normalised name."""
    index: dict[str, dict] = {"imo": defaultdict(list), "mmsi": defaultdict(list)}
    index["name"] = defaultdict(list)
    for entry in entries:
        if entry.get("imo"):
            index["imo"][entry["imo"]].append(entry)
        if entry.get("mmsi"):
            index["mmsi"][entry["mmsi"]].append(entry)
        for name in _entry_names(entry):
            index["name"][name].append(entry)
    return index


def _candidates(vessel: dict, index: dict[str, dict]) -> list[tuple[str, dict]]:
    """(method, entry) pairs for one vessel, each entry kept once with its best method."""
    found: dict[tuple, tuple[str, dict]] = {}
    name = normalise_name(vessel.get("name"))
    lookups = [("imo", vessel.get("imo")), ("mmsi", vessel.get("mmsi"))]
    if vessel.get("imo") is None:
        lookups.append(("name", name))
    for method, key in lookups:
        if key is None:
            continue
        for entry in index[method].get(key, []):
            identity = (entry["source"], entry["dataset"], entry["entry_id"])
            found.setdefault(identity, (method, entry))
    return list(found.values())


def _match_row(vessel: dict, method: str, entry: dict) -> dict:
    """One output row, with confidence and review flag from the method."""
    name = normalise_name(vessel.get("name"))
    agree = name is not None and name in _entry_names(entry)
    key = "imo_name_differs" if method == "imo" and not agree else method
    match_id = hashlib.sha1(
        "|".join(
            str(part) for part in
            (vessel["mmsi"], entry["source"], entry["dataset"], entry["entry_id"], method)
        ).encode(),
        usedforsecurity=False,
    ).hexdigest()  # fmt: skip
    return {
        "match_id": match_id,
        "mmsi": vessel["mmsi"],
        "ais_imo": vessel.get("imo"),
        "ais_name": vessel.get("name"),
        "ais_callsign": vessel.get("callsign"),
        "last_seen_day": vessel.get("last_seen_day"),
        **{k: entry.get(k) for k in (
            "source", "authority", "dataset", "entry_id", "nature", "flag", "programme",
            "designation_date", "linked_entities", "evidence_url", "snapshot_id",
            "snapshot_date",
        )},
        "list_name": entry.get("vessel_name"),
        "list_imo": entry.get("imo"),
        "list_mmsi": entry.get("mmsi"),
        "match_method": method,
        "names_agree": agree,
        "confidence": CONFIDENCE[key],
        "review_required": key != "imo",
        "matcher_version": MATCHER_VERSION,
    }  # fmt: skip


def match(vessels: pa.Table, entries: pa.Table) -> pa.Table:
    """Match every vessel identity against every entry.

    Args:
        vessels: Identity state (mmsi, name, callsign, imo, last_seen_day).
        entries: Normalised referential entries (``referentials.ENTRY_SCHEMA``).

    Returns:
        One row per (vessel, entry) match, with MATCH_SCHEMA, sorted by MMSI.
    """
    index = _index(entries.to_pylist())
    rows = [
        _match_row(vessel, method, entry)
        for vessel in vessels.to_pylist()
        for method, entry in _candidates(vessel, index)
    ]
    rows.sort(key=lambda row: (row["mmsi"], -row["confidence"], row["match_id"]))
    return pa.Table.from_pylist(rows, schema=MATCH_SCHEMA)
