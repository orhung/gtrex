"""Regression contracts for the 0.1.0a3 repair safeguards."""

import json
from pathlib import Path

import pytest

from gtrex import Calibration, Policy, SourceIndex, repair
from gtrex.align import polarity_profile


@pytest.mark.parametrize("claim,source", [
    (
        "We expect revenue to grow in 2024.",
        "We do not expect revenue to grow in 2024.",
    ),
    (
        "Management believes the controls were effective as of December 31, 2023.",
        "Management no longer believes the controls were effective as of December 31, 2023.",
    ),
    (
        "We expect revenue to grow in 2024.",
        "We do not, in fact, expect revenue to grow in 2024.",
    ),
    (
        "We expect revenue to grow in 2024.",
        "We do not, however, expect revenue to grow in 2024.",
    ),
    (
        "We expect revenue to grow in 2024.",
        "We do not, and frankly, expect revenue to grow in 2024.",
    ),
    (
        "We expect revenue to grow in 2024.",
        "We do not\nexpect revenue to grow in 2024.",
    ),
    (
        "We expect revenue to grow in 2024.",
        "We do not\r\nexpect revenue to grow in 2024.",
    ),
])
def test_clipped_negation_cannot_pass_polarity_guard(claim, source):
    result = repair(claim, source, Policy(repair_threshold=0.65))
    assert result.action == "rejected"
    assert result.stage == "polarity_guard"
    assert result.alignment is not None and result.alignment.score >= 0.65


@pytest.mark.parametrize("spelling", [
    "un\u00adlikely", "un\u200blikely", "un&shy;likely",
    "un\u2060likely", "un&NoBreak;likely", "un\u034flikely", "un-\nlikely",
])
def test_layout_character_cannot_hide_unlikely(spelling):
    source = "The plant is {} to close in 2025.".format(spelling)
    result = repair(
        "The plant is likely to close in 2025.", source,
        Policy(repair_threshold=0.65),
    )
    assert result.action == "rejected"
    assert result.stage == "polarity_guard"
    assert result.alignment is not None and result.alignment.score >= 0.65


def test_clause_boundary_keeps_unrelated_negation_out_of_guard():
    source = "We do not expect a rebound, but analysts anticipate stable growth in 2024."
    claim = "analysts anticipate steady growth in 2024"
    result = repair(claim, source, Policy(repair_threshold=0.65))
    assert result.accepted
    assert result.stage == "alignment"
    assert result.text is not None and "analysts anticipate" in result.text


@pytest.mark.parametrize("decimal", [".5", ".05", ".75"])
def test_alignment_preserves_leading_decimal(decimal):
    source = "Yield: {}% in 2023 was the lowest in a decade.".format(decimal)
    claim = "{}% in 2023 was the lowest in the decade".format(decimal)
    aligned = SourceIndex(source).best_span(claim)
    assert aligned is not None
    assert aligned.text.startswith(decimal + "%")
    assert source[aligned.start:aligned.end] == aligned.text
    result = repair(claim, source, Policy(repair_threshold=0.65))
    assert result.accepted and result.text is not None
    assert result.text.startswith(decimal + "%")


def test_disabled_numeric_guard_still_preserves_source_decimal():
    source = "Yield: .5% in 2023 was the lowest in a decade."
    claim = ".5% in 2023 was the lowest in the decade"
    result = repair(claim, source, Policy(repair_threshold=0.65, numeric_guard=False))
    assert result.text is not None and result.text.startswith(".5%")


@pytest.mark.parametrize("sign", ["-", "\u2212", "+"])
def test_clipped_unary_sign_cannot_be_repaired_away(sign):
    source = "Guidance: {}5% revenue growth is expected this year.".format(sign)
    claim = "5% revenue growth expected this year"
    result = repair(claim, source, Policy(repair_threshold=0.65))
    assert result.action == "rejected"
    assert result.stage == "numeric_guard"


def test_numeric_guard_still_accepts_equal_negative_figures():
    result = repair(
        "Guidance: -5% revenue growth expected this year",
        "Guidance: -5% revenue growth is expected this year.",
        Policy(repair_threshold=0.65),
    )
    assert result.accepted and result.text is not None
    assert "-5%" in result.text


@pytest.mark.parametrize("entry", ["didn't", "no longer", "non-compliant", "m0"])
def test_custom_polarity_entry_must_be_matchable(entry):
    with pytest.raises(ValueError, match="single words"):
        Policy(polarity_tokens=("not", entry))


def test_valid_custom_polarity_entries_remain_supported():
    policy = Policy(polarity_tokens=("not", "MAY"))
    assert policy.watched_polarity() == {"not", "may"}
    assert polarity_profile("MAY not", policy.watched_polarity()) == {"may": 1, "not": 1}


FIXTURES = Path(__file__).parent / "fixtures"


def test_previous_release_policy_migrates_with_a_new_identity():
    document = json.loads((FIXTURES / "gtrex-0.1.0a2-policy.json").read_text(encoding="utf-8"))
    with pytest.warns(UserWarning, match="0.1.0a2"):
        migrated = Policy.from_dict(document)
    assert migrated.fingerprint != document["fingerprint"]
    assert migrated.migrated_from["fingerprint"] == document["fingerprint"]
    assert migrated.repair_threshold == document["repair_threshold"]
    assert Policy.from_dict(json.loads(migrated.to_json())).fingerprint == migrated.fingerprint


def test_previous_release_policy_tamper_is_rejected():
    document = json.loads((FIXTURES / "gtrex-0.1.0a2-policy.json").read_text(encoding="utf-8"))
    document["numeric_guard"] = False
    with pytest.raises(ValueError, match="stored fingerprint"):
        Policy.from_dict(document)


def test_previous_release_policy_needs_saved_fingerprint():
    document = json.loads((FIXTURES / "gtrex-0.1.0a2-policy.json").read_text(encoding="utf-8"))
    document.pop("fingerprint")
    with pytest.raises(ValueError, match="missing its stored fingerprint"):
        Policy.from_dict(document)


def test_old_bound_calibration_is_not_reused_under_new_scorer():
    old_policy = json.loads((FIXTURES / "gtrex-0.1.0a2-policy.json").read_text(encoding="utf-8"))
    old_calibration = json.loads(
        (FIXTURES / "gtrex-0.1.0a2-calibration-bound.json").read_text(encoding="utf-8")
    )
    with pytest.warns(UserWarning, match="0.1.0a2"):
        migrated = Policy.from_dict(old_policy)
    calibration = Calibration.from_dict(old_calibration)
    with pytest.raises(ValueError, match="pre-threshold configuration"):
        calibration.check_binding(migrated)
