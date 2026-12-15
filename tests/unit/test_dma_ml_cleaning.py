import numpy as np
import pytest

from services.dma_pipeline.src.ais_dma.ml import cleaning, exploration, features

NAMES = features.AIS_FEATURES


def _row(**values: float) -> np.ndarray:
    """One vessel-hour under way, typical values, with ``values`` overridden."""
    row = dict.fromkeys(NAMES, 1.0)
    row.update({"sog_mean": 10.0, "sog_max": 12.0, "quality_flag_rate": 0.0, **values})
    return np.array([[row[name] for name in NAMES]])


def _value(x: np.ndarray, name: str) -> float:
    return float(x[0, NAMES.index(name)])


@pytest.mark.parametrize(
    ("given", "feature", "expected"),
    [
        ({"calc_speed_max": 2.6e7}, "calc_speed_max", cleaning.MAX_COMPUTED_KNOTS),
        ({"speed_inconsistency_abs_mean": 1e5}, "speed_inconsistency_abs_mean", 80.0),
        ({"distance_m_sum": 1.28e8}, "distance_m_sum", 80.0 * 1852.0),
        ({"calc_speed_max": 25.0}, "calc_speed_max", 25.0),
        ({"sog_max": 0.1, "course_change_max_deg": 170.0}, "course_change_max_deg", 0.0),
        ({"sog_max": 0.1, "course_change_rate_mean": 3.0}, "course_change_rate_mean", 0.0),
        ({"sog_max": 12.0, "course_change_max_deg": 170.0}, "course_change_max_deg", 170.0),
    ],
    ids=["jump-capped", "inconsistency-capped", "distance-capped", "real-speed-kept",
         "turn-at-rest-is-jitter", "turn-rate-at-rest", "turn-under-way-kept"],
)  # fmt: skip
def test_receiver_noise_is_corrected_and_real_behaviour_kept(
    given: dict[str, float], feature: str, expected: float
) -> None:
    # Given a vessel-hour
    row = _row(**given)
    # When it is corrected
    corrected = cleaning.correct(row, NAMES)
    # Then only the values no ship can produce change
    assert _value(corrected, feature) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("given", "feature"),
    [({"sog_max": 0.2, "heading_cog_diff_mean": 90.0}, "heading_cog_diff_mean"),
     ({"sog_max": 102.3}, "sog_max")],
    ids=["heading-vs-course-at-rest", "speed-not-available"],
)  # fmt: skip
def test_meaningless_values_become_missing(given: dict[str, float], feature: str) -> None:
    assert np.isnan(_value(cleaning.correct(_row(**given), NAMES), feature))


def test_windows_are_corrected_hour_by_hour_and_correction_is_idempotent() -> None:
    # Given two hours of one window, the first one with a position jump
    window = np.concatenate([_row(calc_speed_max=500.0), _row()])[None, :, :]
    # When corrected (twice, as the evaluation and the scorer both do)
    once = cleaning.correct(window, NAMES)
    twice = cleaning.correct(once, NAMES)
    # Then the jump is capped in its own hour only, and a second pass changes nothing
    k = NAMES.index("calc_speed_max")
    assert once[0, 0, k] == 80.0 and once[0, 1, k] == 1.0
    np.testing.assert_array_equal(once, twice)


@pytest.mark.parametrize(("rate", "kept"), [(0.0, True), (0.5, True), (0.51, False), (1.0, False)])
def test_hours_mostly_flagged_are_not_learnt(rate: float, kept: bool) -> None:
    assert cleaning.keep_for_training(_row(quality_flag_rate=rate), NAMES)[0] == kept


def test_only_models_trained_on_cleaned_inputs_get_corrected_inputs() -> None:
    assert cleaning.applies({"cleaning": cleaning.CLEANING_VERSION})
    assert not cleaning.applies({})  # v2 forest, v4 attention: trained on raw inputs


def test_the_exploration_measures_what_the_cleaning_rules_rely_on() -> None:
    # Given hours at rest with jittering courses, hours under way, a jump, a flagged hour
    rng = np.random.default_rng(0)
    rest = [_row(sog_max=0.1, heading_cog_diff_mean=float(rng.uniform(0, 180))) for _ in range(50)]
    moving = [_row(heading_cog_diff_mean=3.0) for _ in range(48)]
    odd = [_row(calc_speed_max=5000.0), _row(quality_flag_rate=1.0)]
    x = np.concatenate(rest + moving + odd)
    # When they are profiled
    stats = exploration.describe(x, NAMES)
    at_rest = exploration.stationary_noise(x, NAMES)
    # Then the profile shows the noise each rule removes
    assert exploration.implausible(x, NAMES)["calc_speed_max_over_80kn"] == pytest.approx(0.01)
    assert exploration.quality_profile(x, NAMES)["rate_bins"]["all (1)"] == pytest.approx(0.01)
    assert at_rest["share_at_rest"] == pytest.approx(0.5)
    medians = at_rest["course_medians"]["heading_cog_diff_mean"]
    assert medians["at_rest"] > 30 and medians["under_way"] == 3.0
    assert stats["calc_speed_max"]["max"] == 5000.0 and stats["sog_max"]["missing"] == 0.0


def test_redundant_features_and_short_lived_vessels_are_reported() -> None:
    # Given two features that say the same thing, and vessels seen 2 h and 100 h
    rng = np.random.default_rng(1)
    a = rng.normal(size=(200, 1))
    x = np.hstack([a, 2 * a + 1, rng.normal(size=(200, 1))])
    coverage = exploration.vessel_coverage({1: 2, 2: 100})
    # Then the pair is flagged and the short-lived vessel counted
    pairs = exploration.redundant_pairs(x, ["a", "b", "c"])
    assert [(p["a"], p["b"]) for p in pairs] == [("a", "b")]
    assert coverage["share_vessels_under_24h"] == 0.5
