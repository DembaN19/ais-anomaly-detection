"""Cleaning of the model inputs, chosen from the exploration report (``exploration``).

Two kinds of rules, both versioned with the model that uses them (``params["cleaning"]``):

- **Corrections**, applied identically when training and when scoring: they remove values that
  measure the receivers, not the vessel. A model trained on corrected inputs must score
  corrected inputs, otherwise it sees in production values it never learnt.
- **Training exclusions**: hours that are scored (and shown, in the "AIS data quality"
  category) but not learnt as normal behaviour.

Version 1, from the exploration of 2025 (730,000 sampled vessel-hours of the Danish waters):

1. *At rest, the course is GPS jitter.* 66 % of the hours have ``sog_max`` under 0.5 kn; their
   median heading/course difference is 86 degrees (3 degrees under way): a random direction.
   At rest, the course changes are set to 0 and the heading/course difference to missing.
2. *Speeds above any ship.* 7.1 % of the hours have a speed computed between two positions
   above 80 kn (up to 2.6e7 kn): positions of two receivers, or a wrong timestamp. The jump is
   kept (``n_jumps``, and the capped values still stand out) but its size, which only measures
   the receiver error, is capped at 80 kn, and the distance at 80 kn for an hour. A reported
   speed over 60 kn (0.05 %, mostly 102.3, "not available") is missing.
3. *Hours mostly flagged.* 0.4 % of the hours have more than half their positions with a
   quality flag (invalid timestamp, sentinel coordinates or speed, invalid MMSI): excluded from
   training only.
"""

from __future__ import annotations

from typing import Any

import numpy as np

CLEANING_VERSION = "1"
AT_REST_KNOTS = 0.5
MAX_COMPUTED_KNOTS = 80.0
MAX_REPORTED_KNOTS = 60.0
METRES_PER_NM = 1852.0
MAX_FLAGGED_SHARE = 0.5

_ZEROED_AT_REST = ("course_change_rate_mean", "course_change_max_deg")
_MISSING_AT_REST = ("heading_cog_diff_mean",)
_CAPPED = {
    "calc_speed_max": MAX_COMPUTED_KNOTS,
    "speed_inconsistency_abs_mean": MAX_COMPUTED_KNOTS,
    "distance_m_sum": MAX_COMPUTED_KNOTS * METRES_PER_NM,
}
_REPORTED_SPEEDS = ("sog_mean", "sog_max")


def correct(values: np.ndarray, names: list[str]) -> np.ndarray:
    """Inputs with the corrections of version 1 (training and scoring alike).

    Args:
        values: Rows (n, f) or windows (n, window, f) of raw features, NaN where missing.
        names: Feature order of the last axis (features absent from it are left alone).

    Returns:
        A corrected copy, same shape.
    """
    out = np.array(values, dtype=np.float64 if values.dtype == np.float64 else values.dtype)
    index = {name: k for k, name in enumerate(names)}
    for name in _REPORTED_SPEEDS:
        if name in index:
            column = out[..., index[name]]
            with np.errstate(invalid="ignore"):
                column[column > MAX_REPORTED_KNOTS] = np.nan
    for name, cap in _CAPPED.items():
        if name in index:
            np.minimum(out[..., index[name]], cap, out=out[..., index[name]])
    if "sog_max" in index:
        with np.errstate(invalid="ignore"):
            rest = out[..., index["sog_max"]] < AT_REST_KNOTS
        for name in _ZEROED_AT_REST:
            if name in index:
                out[..., index[name]][rest] = 0.0
        for name in _MISSING_AT_REST:
            if name in index:
                out[..., index[name]][rest] = np.nan
    return out


def keep_for_training(rows: np.ndarray, names: list[str]) -> np.ndarray:
    """Which hours a model may learn as normal behaviour.

    Args:
        rows: Hours (n, f) (for windows: their last hour).
        names: Feature order (with ``quality_flag_rate``; without it every hour is kept).

    Returns:
        Boolean mask of the hours kept.
    """
    if "quality_flag_rate" not in names:
        return np.ones(len(rows), dtype=bool)
    flagged = rows[:, names.index("quality_flag_rate")]
    with np.errstate(invalid="ignore"):
        return ~(flagged > MAX_FLAGGED_SHARE)


def training_rows(rows: np.ndarray, names: list[str]) -> tuple[np.ndarray, dict[str, Any]]:
    """Training hours corrected and filtered, with what the cleaning did.

    Args:
        rows: Raw training hours (n, f).
        names: Feature order.

    Returns:
        The rows to train on, and a summary (version, rows before and after, share excluded).
    """
    keep = keep_for_training(rows, names)
    return correct(rows[keep], names), summary(len(rows), int(keep.sum()))


def summary(before: int, after: int) -> dict[str, Any]:
    """What the training exclusions removed.

    Args:
        before: Training rows (or windows) read.
        after: Rows kept.

    Returns:
        Version, counts and excluded share (stored with the model).
    """
    return {
        "version": CLEANING_VERSION,
        "rows_read": before,
        "rows_kept": after,
        "excluded_share": (before - after) / before if before else 0.0,
    }


def applies(params: dict[str, Any]) -> bool:
    """Whether a stored model was trained on cleaned inputs (models before v1 were not)."""
    return params.get("cleaning") == CLEANING_VERSION
