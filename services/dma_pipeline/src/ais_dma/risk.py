"""Per-vessel output with separate dimensions, and the KPIs (cahier §8.4 and §7).

Nothing is merged into one score: the ML anomaly, each behavioural indicator, the documentary
matches (by nature) and the review status stay in their own columns. A vessel is never called
illicit, a flag never enters any value, and "sanctioned", "flagged by a third party" and
"designated under a Russia regime" are counted separately, each with its denominator.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

import pyarrow as pa
import sqlalchemy as sa

from services.dma_pipeline.src.ais_dma.ml.weather_context import leading_feature

# 2: weather context of the alerts, sequence explanation; 3: alerts led by the AIS data quality
PROFILE_VERSION = "3"
# Features that describe the quality of the AIS messages rather than the vessel's behaviour.
AIS_QUALITY_FEATURES = frozenset({"quality_flag_rate"})

PROFILE_SCHEMA = pa.schema(
    [
        ("mmsi", pa.int64()),
        ("window_start", pa.date32()),
        ("window_end", pa.date32()),
        ("days_observed", pa.int64()),
        ("anomaly_iforest_max", pa.float64()),
        ("anomaly_iforest_alert_hours", pa.int64()),
        ("anomaly_sequence_max", pa.float64()),
        ("anomaly_sequence_alert_hours", pa.int64()),
        ("anomaly_top_features", pa.string()),
        ("anomaly_iforest_weather_explained_hours", pa.int64()),
        ("anomaly_sequence_top_features", pa.string()),
        ("anomaly_sequence_weather_explained_hours", pa.int64()),
        ("rough_weather_hours", pa.int64()),
        ("wind_gusts_max_ms", pa.float64()),
        ("wave_height_max_m", pa.float64()),
        ("ais_quality_driven", pa.bool_()),
        ("dark_events", pa.int64()),
        ("dark_hours_total", pa.float64()),
        ("spoofing_position_jumps", pa.int64()),
        ("spoofing_max_calculated_speed_kn", pa.float64()),
        ("sts_candidates", pa.int64()),
        ("sts_candidates_excluded", pa.int64()),
        ("identity_events", pa.int64()),
        ("sanction_matches", pa.int64()),
        ("sanction_authorities", pa.string()),
        ("sanction_best_confidence", pa.float64()),
        ("russia_regime_designation", pa.bool_()),
        ("third_party_flags", pa.int64()),
        ("port_state_detentions", pa.int64()),
        ("matches_pending_review", pa.int64()),
        ("matches_confirmed", pa.int64()),
        ("matches_rejected", pa.int64()),
        ("evidence_sources", pa.string()),
        ("profile_version", pa.string()),
    ]
)


def _rows(
    conn: sa.Connection, schema: str | None, table: str, start: date | None, end: date | None
) -> list[dict]:
    """Rows of a table (of [start, end] when given), or [] when it does not exist yet.

    The table is reflected so dates and timestamps come back typed on every database.
    """
    if not sa.inspect(conn).has_table(table, schema=schema):
        return []
    target = sa.Table(table, sa.MetaData(schema=schema), autoload_with=conn)
    query = sa.select(target)
    if start is not None:
        query = query.where(target.c.day >= start, target.c.day <= end)
    return [dict(row) for row in conn.execute(query).mappings()]


def read_inputs(engine: sa.Engine, start: date, end: date) -> dict[str, list[dict]]:
    """Daily aggregates, events and scores of [start, end], current matches and reviews."""
    schema = "ml" if engine.dialect.name == "postgresql" else None
    with engine.connect() as conn:
        return {
            name: _rows(conn, schema, name, start, end)
            for name in ("gold_vessel_day", "dark_events", "sts_candidates", "identity_events",
                         "vessel_scores_day")
        } | {
            "sanctions_matches": _rows(conn, schema, "sanctions_matches", None, None),
            "match_reviews": _rows(conn, schema, "match_reviews", None, None),
        }  # fmt: skip


def _latest_reviews(reviews: list[dict]) -> dict[str, str]:
    """Latest decision per match_id."""
    latest: dict[str, tuple] = {}
    for review in reviews:
        key = (review["decided_at"], review["review_id"])
        if review["match_id"] not in latest or key > latest[review["match_id"]][0]:
            latest[review["match_id"]] = (key, review["status"])
    return {match_id: value[1] for match_id, value in latest.items()}


def _is_russia_regime(programme: str | None) -> bool:
    return "RUSSIA" in (programme or "").upper()


def _blank(mmsi: int, start: date, end: date) -> dict[str, Any]:
    row = {field.name: None for field in PROFILE_SCHEMA}
    counters = [f.name for f in PROFILE_SCHEMA if pa.types.is_int64(f.type) and f.name != "mmsi"]
    row.update(dict.fromkeys(counters, 0))
    row.update(mmsi=mmsi, window_start=start, window_end=end, profile_version=PROFILE_VERSION,
               russia_regime_designation=False, ais_quality_driven=False,
               dark_hours_total=0.0)  # fmt: skip
    return row


def _max(a: float | None, b: float | None) -> float | None:
    return b if a is None else a if b is None else max(a, b)


def _beats(value: float | None, best: float | None) -> bool:
    return value is not None and (best is None or value > best)


def _add_scores(p: dict, row: dict) -> None:
    """One vessel-day of model scores into its profile: worst score of each model with its
    explanation, alert hours, those the weather explains, and the weather met.

    Days loaded before the weather context lack its columns: they count as zero or unknown.
    """
    if _beats(row["iforest_max_score"], p["anomaly_iforest_max"]):
        p["anomaly_iforest_max"] = row["iforest_max_score"]
        p["anomaly_top_features"] = row["iforest_top_features"]
    if _beats(row["sequence_max_score"], p["anomaly_sequence_max"]):
        p["anomaly_sequence_max"] = row["sequence_max_score"]
        p["anomaly_sequence_top_features"] = row.get("sequence_top_features")
    p["anomaly_iforest_alert_hours"] += row["iforest_alert_hours"] or 0
    p["anomaly_sequence_alert_hours"] += row["sequence_alert_hours"] or 0
    for model in ("iforest", "sequence"):
        p[f"anomaly_{model}_weather_explained_hours"] += (
            row.get(f"{model}_weather_explained_hours") or 0
        )
    p["rough_weather_hours"] += row.get("rough_weather_hours") or 0
    for name in ("wind_gusts_max_ms", "wave_height_max_m"):
        p[name] = _max(p[name], row.get(name))


def _ais_quality_driven(p: dict) -> bool:
    """Whether the ML alerts of a vessel come from its AIS data quality, not its behaviour.

    True when at least one model alerted and every model that did is led, at its worst hour, by
    a data-quality feature (e.g. all its messages flagged as invalid). The alerts stay counted:
    they are only sorted apart from the behavioural ones.

    Args:
        p: A finished profile row.

    Returns:
        True for a vessel whose alerts are a data-quality matter.
    """
    explanations = [
        p[top]
        for hours, top in (("anomaly_iforest_alert_hours", "anomaly_top_features"),
                           ("anomaly_sequence_alert_hours", "anomaly_sequence_top_features"))
        if p[hours] > 0
    ]  # fmt: skip
    return bool(explanations) and all(
        leading_feature(text) in AIS_QUALITY_FEATURES for text in explanations
    )


def _add_behaviour(profiles: dict, inputs: dict, new: Any) -> None:
    """Daily aggregates, scores and events into the per-vessel rows."""
    for row in inputs["gold_vessel_day"]:
        p = new(row["mmsi"])
        p["days_observed"] += 1
        p["spoofing_position_jumps"] += row["n_jumps"] or 0
        p["spoofing_max_calculated_speed_kn"] = _max(
            p["spoofing_max_calculated_speed_kn"], row["max_calculated_speed_kn"]
        )
    for row in inputs["vessel_scores_day"]:
        _add_scores(new(row["mmsi"]), row)
    for row in inputs["dark_events"]:
        p = new(row["mmsi"])
        p["dark_events"] += 1
        p["dark_hours_total"] += (row["duration_s"] or 0) / 3600
    for row in inputs["sts_candidates"]:
        key = "sts_candidates_excluded" if row.get("excluded") else "sts_candidates"
        for mmsi in (row["mmsi_a"], row["mmsi_b"]):
            new(mmsi)[key] += 1
    for row in inputs["identity_events"]:
        new(row["mmsi"])["identity_events"] += 1


def _add_matches(profiles: dict, inputs: dict, new: Any) -> None:
    """Documentary matches by nature, with their review status."""
    reviews = _latest_reviews(inputs["match_reviews"])
    authorities: dict[int, set] = defaultdict(set)
    sources: dict[int, set] = defaultdict(set)
    for match in inputs["sanctions_matches"]:
        status = reviews.get(match["match_id"], "pending")
        if status == "rejected":
            new(match["mmsi"])["matches_rejected"] += 1
            continue  # a rejected match is a false positive: it no longer counts
        p = new(match["mmsi"])
        p["matches_confirmed" if status == "confirmed" else "matches_pending_review"] += 1
        sources[match["mmsi"]].add(match["evidence_url"] or match["source"])
        if match["nature"] == "sanction":
            p["sanction_matches"] += 1
            authorities[match["mmsi"]].add(match["authority"])
            p["sanction_best_confidence"] = _max(p["sanction_best_confidence"], match["confidence"])
            p["russia_regime_designation"] |= _is_russia_regime(match["programme"])
        elif match["nature"] == "shadow_fleet_flag":
            p["third_party_flags"] += 1
        elif match["nature"] == "port_state_detention":
            p["port_state_detentions"] += 1
    for mmsi, names in authorities.items():
        profiles[mmsi]["sanction_authorities"] = "; ".join(sorted(names))
    for mmsi, urls in sources.items():
        profiles[mmsi]["evidence_sources"] = json.dumps(sorted(u for u in urls if u))


def build_profiles(inputs: dict[str, list[dict]], start: date, end: date) -> pa.Table:
    """One row per vessel seen in the window (or matched), dimensions kept apart.

    Args:
        inputs: Output of ``read_inputs``.
        start: First day of the window.
        end: Last day of the window.

    Returns:
        A table with PROFILE_SCHEMA, sorted by MMSI.
    """
    profiles: dict[int, dict] = {}

    def new(mmsi: int) -> dict:
        return profiles.setdefault(mmsi, _blank(mmsi, start, end))

    _add_behaviour(profiles, inputs, new)
    _add_matches(profiles, inputs, new)
    for p in profiles.values():
        p["ais_quality_driven"] = _ais_quality_driven(p)
    return pa.Table.from_pylist([profiles[m] for m in sorted(profiles)], schema=PROFILE_SCHEMA)


KPI_DAILY_SCHEMA = pa.schema(
    [
        ("day", pa.date32()),
        ("vessels_observed", pa.int64()),
        ("vessels_scored", pa.int64()),
        ("vessels_with_ml_alert", pa.int64()),
        ("share_with_ml_alert", pa.float64()),
        ("dark_events", pa.int64()),
        ("vessels_with_dark_event", pa.int64()),
        ("share_with_dark_event", pa.float64()),
        ("sts_candidates_kept", pa.int64()),
        ("sts_candidates_excluded", pa.int64()),
        ("identity_events", pa.int64()),
        ("vessels_with_position_jump", pa.int64()),
        ("ml_alert_hours", pa.int64()),
        ("ml_alert_hours_weather_explained", pa.int64()),
        ("vessels_with_unexplained_ml_alert", pa.int64()),
    ]
)


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _alert_hours(row: dict) -> int:
    """Alert hours of both models in a vessel-day of scores."""
    return (row["iforest_alert_hours"] or 0) + (row["sequence_alert_hours"] or 0)


def _explained_hours(row: dict) -> int:
    """Alert hours of both models the rough weather explains (zero before the weather context)."""
    return (row.get("iforest_weather_explained_hours") or 0) + (
        row.get("sequence_weather_explained_hours") or 0
    )


def kpi_daily(inputs: dict[str, list[dict]], start: date, end: date) -> pa.Table:
    """Daily KPIs with their denominators (vessels observed or scored that day)."""
    rows = []
    day = start
    while day <= end:

        def today(name: str, day: date = day) -> list[dict]:
            return [r for r in inputs[name] if r["day"] == day]

        observed = {r["mmsi"] for r in today("gold_vessel_day")}
        scored = today("vessel_scores_day")
        alerted = {r["mmsi"] for r in scored if _alert_hours(r) > 0}
        explained = sum(_explained_hours(r) for r in scored)
        unexplained = {r["mmsi"] for r in scored if _alert_hours(r) > _explained_hours(r)}
        dark = today("dark_events")
        dark_vessels = {r["mmsi"] for r in dark}
        sts = today("sts_candidates")
        if observed:
            rows.append({
                "day": day,
                "vessels_observed": len(observed),
                "vessels_scored": len(scored),
                "vessels_with_ml_alert": len(alerted),
                "share_with_ml_alert": _share(len(alerted), len(scored)),
                "dark_events": len(dark),
                "vessels_with_dark_event": len(dark_vessels),
                "share_with_dark_event": _share(len(dark_vessels), len(observed)),
                "sts_candidates_kept": sum(1 for r in sts if not r.get("excluded")),
                "sts_candidates_excluded": sum(1 for r in sts if r.get("excluded")),
                "identity_events": len(today("identity_events")),
                "vessels_with_position_jump": sum(
                    1 for r in today("gold_vessel_day") if (r["n_jumps"] or 0) > 0
                ),
                "ml_alert_hours": sum(_alert_hours(r) for r in scored),
                "ml_alert_hours_weather_explained": explained,
                "vessels_with_unexplained_ml_alert": len(unexplained),
            })  # fmt: skip
        day += timedelta(days=1)
    return pa.Table.from_pylist(rows, schema=KPI_DAILY_SCHEMA)


KPI_SANCTIONS_SCHEMA = pa.schema(
    [
        ("nature", pa.string()),
        ("review_status", pa.string()),
        ("match_method", pa.string()),
        ("vessels", pa.int64()),
        ("matches", pa.int64()),
        ("vessels_russia_regime", pa.int64()),
        ("fleet_size", pa.int64()),
        ("snapshot_date", pa.date32()),
    ]
)


def kpi_sanctions(inputs: dict[str, list[dict]], fleet_size: int) -> pa.Table:
    """Matches counted per nature, review status and method, never summed across natures.

    Args:
        inputs: Output of ``read_inputs``.
        fleet_size: Vessels observed in the window (the denominator).

    Returns:
        One row per (nature, review status, method), with KPI_SANCTIONS_SCHEMA.
    """
    reviews = _latest_reviews(inputs["match_reviews"])
    groups: dict[tuple, dict] = {}
    for match in inputs["sanctions_matches"]:
        key = (match["nature"], reviews.get(match["match_id"], "pending"), match["match_method"])
        group = groups.setdefault(key, {"vessels": set(), "matches": 0, "russia": set(),
                                        "snapshot": match["snapshot_date"]})  # fmt: skip
        group["vessels"].add(match["mmsi"])
        group["matches"] += 1
        if match["nature"] == "sanction" and _is_russia_regime(match["programme"]):
            group["russia"].add(match["mmsi"])
    rows = [
        {"nature": k[0], "review_status": k[1], "match_method": k[2],
         "vessels": len(g["vessels"]), "matches": g["matches"],
         "vessels_russia_regime": len(g["russia"]), "fleet_size": fleet_size,
         "snapshot_date": g["snapshot"]}
        for k, g in sorted(groups.items())
    ]  # fmt: skip
    return pa.Table.from_pylist(rows, schema=KPI_SANCTIONS_SCHEMA)


def refresh(engine: sa.Engine, end: date, window_days: int) -> dict[str, int]:
    """Rebuild the per-vessel profile and the KPIs of the window ending at ``end``.

    Args:
        engine: Database holding the ``ml`` tables.
        end: Last day of the window (normally the last processed day).
        window_days: Window length.

    Returns:
        Row counts of the three outputs.
    """
    from services.dma_pipeline.src.ais_dma import serving

    start = end - timedelta(days=window_days - 1)
    inputs = read_inputs(engine, start, end)
    profiles = build_profiles(inputs, start, end)
    daily = kpi_daily(inputs, start, end)
    fleet = len({row["mmsi"] for row in inputs["gold_vessel_day"]})
    sanctions = kpi_sanctions(inputs, fleet)
    sanctions = sanctions.append_column(
        "kpi_id",
        pa.array([f"{n}|{s}|{m}" for n, s, m in zip(
            sanctions["nature"].to_pylist(), sanctions["review_status"].to_pylist(),
            sanctions["match_method"].to_pylist(), strict=True)], pa.string()),
    )  # fmt: skip
    return {
        "vessel_risk_profile": serving.replace_table(
            engine, "vessel_risk_profile", profiles, "mmsi"
        ),
        "kpi_daily": serving.replace_days(engine, "kpi_daily", daily, start, end),
        "kpi_sanctions": serving.replace_table(engine, "kpi_sanctions", sanctions, "kpi_id"),
    }
