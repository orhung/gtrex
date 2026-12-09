import random

import pytest

from gtrex.conformal import (
    CalibrationError,
    LabelledRepair,
    _binomial_p_value,
    _log_binom_tail_le,
    calibrate_coverage,
    calibrate_risk,
    evaluate_threshold,
)


def _synthetic(n: int, seed: int = 0) -> list[LabelledRepair]:
    """Faithful repairs score high, unfaithful ones low, with overlap."""
    rng = random.Random(seed)
    examples = []
    for _ in range(n):
        faithful = rng.random() < 0.7
        if faithful:
            score = min(1.0, max(0.0, rng.gauss(0.80, 0.10)))
        else:
            score = min(1.0, max(0.0, rng.gauss(0.45, 0.12)))
        examples.append(LabelledRepair(score=score, faithful=faithful))
    return examples


# -- binomial machinery ---------------------------------------------------


def test_binomial_tail_matches_closed_form():
    # P(Bin(3, 0.5) <= 1) = (1 + 3) / 8
    assert pytest.approx(0.5, abs=1e-12) == _binomial_p_value(1, 3, 0.5)


def test_binomial_tail_edges():
    assert _log_binom_tail_le(-1, 10, 0.3) == float("-inf")
    assert _log_binom_tail_le(10, 10, 0.3) == 0.0
    assert pytest.approx(1.0) == _binomial_p_value(10, 10, 0.3)


def test_binomial_tail_is_monotone_in_k():
    values = [_binomial_p_value(k, 50, 0.1) for k in range(0, 15)]
    assert values == sorted(values)


# -- coverage calibration -------------------------------------------------


def test_coverage_threshold_accepts_the_promised_share():
    scores = [i / 1000 for i in range(1, 1001)]
    calibration = calibrate_coverage(scores, alpha=0.1)
    accepted = sum(1 for s in scores if s >= calibration.threshold)
    assert accepted / len(scores) >= 0.9
    assert calibration.method == "split_conformal_coverage"
    assert "0.900" in calibration.guarantee


def test_coverage_needs_enough_calibration_data():
    with pytest.raises(CalibrationError, match="too small"):
        calibrate_coverage([0.5, 0.6], alpha=0.01)


def test_coverage_rejects_bad_alpha():
    with pytest.raises(ValueError):
        calibrate_coverage([0.5], alpha=0.0)


def test_coverage_guarantee_holds_empirically():
    """Split-conformal coverage on held-out faithful repairs."""
    rng = random.Random(7)
    alpha = 0.10
    misses = 0
    trials = 300
    for _ in range(trials):
        pool = [min(1.0, max(0.0, rng.gauss(0.8, 0.1))) for _ in range(200)]
        calibration = calibrate_coverage(pool, alpha=alpha)
        held_out = min(1.0, max(0.0, rng.gauss(0.8, 0.1)))
        if held_out < calibration.threshold:
            misses += 1
    # Marginal coverage should be at least 1 - alpha, up to sampling noise.
    assert misses / trials <= alpha + 0.04


# -- risk calibration -----------------------------------------------------


def test_risk_calibration_returns_a_usable_threshold():
    examples = _synthetic(800, seed=1)
    calibration = calibrate_risk(examples, alpha=0.05, delta=0.05)
    assert 0.0 < calibration.threshold <= 1.0
    assert calibration.method == "learn_then_test_binomial"
    assert calibration.empirical["marginal_false_acceptance"] <= 0.05
    assert calibration.empirical["acceptance_rate"] > 0.0


def test_risk_threshold_tightens_as_alpha_falls():
    examples = _synthetic(1500, seed=2)
    loose = calibrate_risk(examples, alpha=0.20, delta=0.05)
    tight = calibrate_risk(examples, alpha=0.02, delta=0.05)
    assert tight.threshold >= loose.threshold
    assert tight.empirical["acceptance_rate"] <= loose.empirical["acceptance_rate"]


def test_risk_calibration_fails_loudly_when_it_cannot_certify():
    # Every repair is unfaithful: no threshold can control risk except one
    # that accepts nothing, and with n this small nothing can be certified.
    examples = [LabelledRepair(score=0.9, faithful=False) for _ in range(5)]
    with pytest.raises(CalibrationError, match="no threshold could be certified"):
        calibrate_risk(examples, alpha=0.01, delta=0.01)


def test_risk_calibration_rejects_bad_levels():
    examples = _synthetic(50)
    with pytest.raises(ValueError):
        calibrate_risk(examples, alpha=1.5)
    with pytest.raises(ValueError):
        calibrate_risk(examples, delta=0.0)


def test_risk_guarantee_holds_on_held_out_draws():
    """The certified threshold's true risk must sit under alpha most of the time.

    This is the property the Learn-then-Test construction promises: over
    repeated calibration draws, at most a delta fraction should yield a
    threshold whose true risk exceeds alpha.
    """
    alpha, delta = 0.05, 0.05
    breaches = 0
    trials = 120
    for seed in range(trials):
        calibration_set = _synthetic(600, seed=seed)
        evaluation_set = _synthetic(3000, seed=seed + 10_000)
        try:
            calibration = calibrate_risk(calibration_set, alpha=alpha, delta=delta)
        except CalibrationError:
            continue
        true_risk = sum(
            1
            for e in evaluation_set
            if e.score >= calibration.threshold and not e.faithful
        ) / len(evaluation_set)
        if true_risk > alpha:
            breaches += 1
    assert breaches / trials <= delta + 0.05, (
        "certified thresholds breached the risk level too often: "
        "{}/{}".format(breaches, trials)
    )


def test_hand_picked_threshold_can_be_measured_against_a_calibrated_one():
    examples = _synthetic(1200, seed=3)
    measured = evaluate_threshold(examples, 0.65)
    calibration = calibrate_risk(examples, alpha=0.05, delta=0.05)
    assert set(measured) >= {
        "acceptance_rate",
        "marginal_false_acceptance",
        "conditional_false_acceptance",
        "faithful_recall",
    }
    # The calibrated threshold must respect the level; the hand-picked one
    # carries no such promise -- that is the whole point of calibrating.
    assert calibration.empirical["marginal_false_acceptance"] <= 0.05


def test_evaluate_threshold_on_empty_input():
    assert evaluate_threshold([], 0.5) == {}


def test_calibration_serializes():
    import json

    calibration = calibrate_risk(_synthetic(400, seed=4), alpha=0.1, delta=0.1)
    payload = json.loads(json.dumps(calibration.as_dict()))
    assert payload["method"] == "learn_then_test_binomial"
    assert "guarantee" in payload


# -- input validation and independence -----------------------------------


def test_labels_must_be_booleans_and_scores_in_range():
    with pytest.raises(TypeError):
        LabelledRepair(score=0.9, faithful="false")
    with pytest.raises(ValueError):
        LabelledRepair(score=1.5, faithful=True)
    with pytest.raises(ValueError):
        LabelledRepair(score=float("nan"), faithful=True)


def test_repeated_groups_are_refused_because_examples_must_be_independent():
    examples = [
        LabelledRepair(score=0.95, faithful=True, group="doc1"),
        LabelledRepair(score=0.94, faithful=True, group="doc1"),
        *_synthetic(400),
    ]
    with pytest.raises(CalibrationError, match="independent"):
        calibrate_risk(examples, alpha=0.1, delta=0.1)
    # Allowed explicitly, it runs -- and the caller owns the consequences.
    assert calibrate_risk(examples, alpha=0.1, delta=0.1, allow_repeated_groups=True)


def test_certified_threshold_is_stored_at_full_precision():
    calibration = calibrate_risk(_synthetic(2000), alpha=0.1, delta=0.1)
    assert calibration.as_dict()["threshold"] == calibration.threshold
