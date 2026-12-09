"""Regressions from the independent stress pass on published 0.1.0a3."""

import json
from pathlib import Path

import pytest

from gtrex import Calibration, LabelledRepair, Policy, calibrate_risk, repair
from gtrex.cli import main

POLICY = Policy(repair_threshold=0.65)


@pytest.mark.parametrize("spelling", ["ｎｏｔ", "𝐧𝐨𝐭", "𝗻𝗼𝘁"])
def test_compatibility_negation_cannot_evade_guard(spelling):
    source = "We do {} expect revenue growth in the coming fiscal year.".format(spelling)
    claim = "We expect revenue growth in the coming fiscal year ahead."
    result = repair(claim, source, POLICY)
    assert result.action == "rejected" and result.stage == "polarity_guard"
    assert result.alignment is not None and result.alignment.score >= 0.65


@pytest.mark.parametrize("entity", ["&nbsp;", "&#32;", "&#x20;", "&thinsp;", "&ZeroWidthSpace;"])
def test_entity_terminator_is_not_a_clause_boundary(entity):
    source = "We do not {} expect revenue growth in the coming fiscal year.".format(entity)
    claim = "We expect revenue growth in the coming fiscal year ahead."
    result = repair(claim, source, POLICY)
    assert result.action == "rejected" and result.stage == "polarity_guard"


def test_abbreviation_period_inside_clause_keeps_prior_negation():
    source = (
        "We do not (e.g. under any circumstances) expect revenue growth "
        "in the coming fiscal year."
    )
    claim = "We expect revenue growth in the coming fiscal year ahead."
    result = repair(claim, source, POLICY)
    assert result.action == "rejected" and result.stage == "polarity_guard"


@pytest.mark.parametrize("aside", [
    "(for any reason, etc.)",
    ", according to Dr. Smith,",
])
def test_parenthetical_period_and_title_keep_prior_negation(aside):
    source = "We do not {} expect revenue growth in the coming fiscal year.".format(aside)
    claim = "We expect revenue growth in the coming fiscal year ahead."
    result = repair(claim, source, POLICY)
    assert result.action == "rejected" and result.stage == "polarity_guard"


@pytest.mark.parametrize("sign,digit", [
    ("-", "５"), ("－", "5"), ("﹣", "5"), ("&#45;", "5"),
    ("-", "٥"), ("-", "𝟓"),
])
def test_compatibility_sign_and_digit_cannot_be_clipped(sign, digit):
    source = "{}{}% growth was recorded during the current fiscal year.".format(sign, digit)
    claim = "{}% growth was recorded during the current fiscal year ahead.".format(digit)
    result = repair(claim, source, POLICY)
    assert result.action == "rejected" and result.stage == "numeric_guard"
    assert result.alignment is not None and result.alignment.score >= 0.65


@pytest.mark.parametrize("ignored_count", [40, 41, 100])
@pytest.mark.parametrize("sign", ["-", "&#45;"])
def test_unbounded_ignorable_run_cannot_hide_clipped_sign(ignored_count, sign):
    source = sign + "\u200b" * ignored_count + "5% growth was recorded during the current fiscal year."
    claim = "5% growth was recorded during the current fiscal year ahead."
    result = repair(claim, source, POLICY)
    assert result.action == "rejected" and result.stage == "numeric_guard"


def test_reordered_watched_words_are_rejected_even_with_equal_counts():
    result = repair(
        "It is likely that revenue will not rise this year.",
        "It is not likely that revenue will rise this year.",
        POLICY,
    )
    assert result.action == "rejected" and result.stage == "polarity_guard"


def test_swapped_figures_are_rejected_even_with_equal_sets():
    result = repair(
        "Revenue rose 10% and profit fell 5% in 2025.",
        "Revenue rose 5% and profit fell 10% in 2025.",
        POLICY,
    )
    assert result.action == "rejected" and result.stage == "numeric_guard"


def test_swapped_signs_on_repeated_magnitude_are_rejected():
    result = repair(
        "Revenue grew -5% and profit changed +5% in the fiscal year ahead.",
        "Revenue grew +5% and profit changed -5% in the fiscal year.",
        POLICY,
    )
    assert result.action == "rejected" and result.stage == "numeric_guard"


def test_cli_rejects_conflicting_source_locators_before_output(tmp_path):
    path = tmp_path / "claims.jsonl"
    other = tmp_path / "other.txt"
    other.write_text("The opposite source.", encoding="utf-8")
    path.write_text(
        json.dumps({"claim": "Revenue grew", "source": "Revenue grew", "source_path": str(other)})
        + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "out.jsonl"
    with pytest.raises(SystemExit, match="both 'source' and 'source_path'"):
        main(["verify", str(path), "-o", str(output)])
    assert not output.exists()


@pytest.mark.parametrize("field,value", [
    ("method_revision", 1),
    ("method_revision", 999),
    ("acceptance_rule", "score > threshold"),
    ("stage", "verification"),
    ("target", "conditional_false_acceptance"),
    ("delta", None),
    ("unknown_claim", "safe"),
])
def test_incompatible_risk_calibration_metadata_is_rejected(field, value):
    policy = Policy()
    valid = calibrate_risk(
        [LabelledRepair(0.8, True, str(index)) for index in range(100)],
        policy=policy,
    ).as_dict()
    valid[field] = value
    with pytest.raises((TypeError, ValueError)):
        Calibration.from_dict(valid)


def test_current_calibration_requires_explicit_stage():
    valid = calibrate_risk(
        [LabelledRepair(0.8, True, str(index)) for index in range(100)],
        policy=Policy(),
    ).as_dict()
    del valid["stage"]
    with pytest.raises(ValueError, match="missing the field 'stage'"):
        Calibration.from_dict(valid)


def test_cli_refuses_tampered_calibration_before_writing(tmp_path):
    policy = Policy()
    document = calibrate_risk(
        [LabelledRepair(0.8, True, str(index)) for index in range(100)],
        policy=policy,
    ).as_dict()
    document["acceptance_rule"] = "score > threshold"
    calibration_path = tmp_path / "calibration.json"
    calibration_path.write_text(json.dumps(document), encoding="utf-8")
    claim_path = tmp_path / "claims.jsonl"
    claim_path.write_text('{"claim":"revenue grew","source":"revenue grew"}\n', encoding="utf-8")
    output = tmp_path / "out.jsonl"
    with pytest.raises(SystemExit, match="not a usable calibration"):
        main(["repair", str(claim_path), "-o", str(output), "--calibration", str(calibration_path)])
    assert not output.exists()


@pytest.mark.parametrize("key,value", [
    ("verifier_revision", 999),
    ("scorer_revision", 999),
    ("scorer_fingerprint", "not-the-scorer"),
])
def test_binding_metadata_must_match_policy(key, value):
    policy = Policy()
    document = calibrate_risk(
        [LabelledRepair(0.8, True, str(index)) for index in range(100)],
        policy=policy,
    ).as_dict()
    document["binding"][key] = value
    calibration = Calibration.from_dict(document)
    with pytest.raises(ValueError, match="incompatible"):
        calibration.check_binding(policy)


FIXTURES = Path(__file__).parent / "fixtures"


def test_published_a3_policy_migrates_with_checked_old_identity():
    document = json.loads((FIXTURES / "gtrex-0.1.0a3-policy.json").read_text(encoding="utf-8"))
    with pytest.warns(UserWarning, match="0.1.0a3"):
        migrated = Policy.from_dict(document)
    assert migrated.migrated_from["fingerprint"] == document["fingerprint"]
    assert migrated.migrated_from["verifier_revision"] == 3
    assert migrated.fingerprint != document["fingerprint"]
    assert migrated.repair_threshold == document["repair_threshold"]
    assert Policy.from_dict(json.loads(migrated.to_json())).fingerprint == migrated.fingerprint


def test_published_a3_policy_tamper_is_rejected():
    document = json.loads((FIXTURES / "gtrex-0.1.0a3-policy.json").read_text(encoding="utf-8"))
    document["numeric_guard"] = False
    with pytest.raises(ValueError, match="stored fingerprint"):
        Policy.from_dict(document)


def test_published_a3_bound_calibration_is_not_reused():
    old_policy = json.loads((FIXTURES / "gtrex-0.1.0a3-policy.json").read_text(encoding="utf-8"))
    old_calibration = json.loads(
        (FIXTURES / "gtrex-0.1.0a3-calibration-bound.json").read_text(encoding="utf-8")
    )
    with pytest.warns(UserWarning, match="0.1.0a3"):
        migrated = Policy.from_dict(old_policy)
    with pytest.raises(ValueError, match="pre-threshold configuration"):
        Calibration.from_dict(old_calibration).check_binding(migrated)
