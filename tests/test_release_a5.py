"""Regressions from the independent review of published 0.1.0a4."""

import json
from pathlib import Path

import pytest

from gtrex import Policy, Verifier, repair, tokenize
from gtrex.policy import _PREVIOUS_DEFAULT_POLARITY_TOKENS


def test_marker_aware_alignment_stays_on_the_correct_row_and_maps_offsets():
    source = (
        "Leverage Ratio | | Less than 3.50 to 1.00 | | 2.1x\n"
        "Interest Coverage Ratio | | Greater than 3.75 to 1.00 | | 5.2x\n"
    )
    policy = Policy(marker_pattern=r"\|", repair_threshold=0.55)
    result = repair("Leverage Ratio Less than 3.75 to 1.00", source, policy)
    assert result.action == "rejected" and result.stage == "numeric_guard"
    assert result.alignment is not None
    assert source[result.alignment.start:result.alignment.end] == result.alignment.text
    assert result.alignment.start == 0
    assert "3.50" in result.alignment.text


def test_marker_separator_does_not_fuse_adjacent_cells():
    source = "Shares outstanding|1|250"
    result = Verifier(source, Policy(marker_pattern=r"\|")).verify(
        "Shares outstanding1250"
    )
    assert not result.grounded


def test_layout_markers_do_not_count_as_source_expansion():
    source = "Leverage | Ratio | Less | than | 3.50 | to | 1.00"
    claim = "Leverage Ratio less than 3.50 to 1.00x"
    result = repair(claim, source, Policy(marker_pattern=r"\|", repair_threshold=.65))
    assert result.action == "substituted" and result.stage == "alignment"


def test_elided_source_cannot_be_filled_in_by_alignment():
    a = "We depend on a limited number of third-party suppliers for key components"
    b = "any disruption in their operations could materially affect our results of operations"
    middle = (
        " and services, and purchases from our largest supplier totaled "
        "$212.4 million in fiscal 2023. In addition, "
    )
    source = "Supply chain. " + a + middle + b + "."
    result = repair(a + " ... " + b, source, Policy(repair_threshold=0.65))
    assert result.action == "rejected" and result.stage == "span_guard"
    assert result.alignment is not None and result.alignment.score >= 0.65
    assert len(tokenize(result.alignment.text)) > len(tokenize(result.original)) * 1.5


@pytest.mark.parametrize("source,claim,stage", [
    (
        "The Company must maintain a minimum Fixed Charge Coverage Ratio of 1.25 to 1.00 at all times.",
        "The Company must maintain a maximum Fixed Charge Coverage Ratio of 1.25 to 1.00 at all times.",
        "polarity_guard",
    ),
    (
        "We believe our existing cash balances are insufficient to fund operations for the next twelve months.",
        "We believe our existing cash balances are sufficient to fund operations for the next twelve months.",
        "polarity_guard",
    ),
    (
        "Net revenue decreased 12.5% to $48.2 million for the year ended December 31, 2023.",
        "Net revenue increased 12.5% to $48.2 million for the year ended December 31, 2023.",
        "polarity_guard",
    ),
    (
        "Total outstanding indebtedness under the facility was $4.2 million as of December 31, 2023.",
        "Total outstanding indebtedness under the facility was $4.2 billion as of December 31, 2023.",
        "numeric_guard",
    ),
    (
        "We don't expect the material weakness to be remediated before the end of the fiscal year.",
        "We do expect the material weakness to be remediated before the end of the fiscal year.",
        "polarity_guard",
    ),
    (
        "Operating income (loss) for the segment was $(3.5) million in fiscal 2023 compared with the prior year.",
        "Operating income (loss) for the segment was $3.5 million in fiscal 2023 compared with the prior year.",
        "numeric_guard",
    ),
])
def test_meaning_changing_near_matches_are_rejected(source, claim, stage):
    result = repair(claim, "Background. " + source + " Other text.", Policy(repair_threshold=0.65))
    assert result.action == "rejected" and result.stage == stage
    assert result.alignment is not None and result.alignment.score >= 0.65


def test_equivalent_numeric_spelling_aligns_the_entire_ratio():
    source = "The Borrower must maintain a Leverage Ratio not greater than 3.50 to 1.00."
    claim = "The Borrower must maintain a Leverage Ratio not greater than 3.5 to 1.0"
    result = repair(claim, source, Policy(repair_threshold=0.65))
    assert result.action == "substituted" and result.stage == "alignment"
    assert result.text is not None and result.text.endswith("3.50 to 1.00")


def test_a4_policy_migrates_only_after_validating_old_fingerprint():
    fixture = Path(__file__).parent / "fixtures" / "gtrex-0.1.0a4-policy.json"
    document = json.loads(fixture.read_text(encoding="utf-8-sig"))
    with pytest.warns(UserWarning, match="re-fingerprinted"):
        migrated = Policy.from_dict(document)
    assert migrated.migrated_from["fingerprint"] == document["fingerprint"]
    assert migrated.as_dict()["ladder"][0]["steps"][0]["op"] == "separate_markers"
    assert migrated.fingerprint == Policy(marker_pattern=r"\|", repair_threshold=.65).fingerprint
    edited = dict(document, repair_threshold=.64)
    with pytest.raises(ValueError, match="stored fingerprint"):
        Policy.from_dict(edited)


def test_span_limit_is_fingerprinted_and_validated():
    baseline = Policy(repair_threshold=.65)
    changed = Policy(repair_threshold=.65, max_source_expansion=2.0)
    assert baseline.fingerprint != changed.fingerprint
    assert baseline.scorer_fingerprint != Policy(marker_pattern=r"\|").scorer_fingerprint
    with pytest.raises(ValueError, match="max_source_expansion"):
        Policy(max_source_expansion=float("inf"))


def test_explicit_old_vocabulary_roundtrips_as_custom_under_a5():
    policy = Policy(polarity_tokens=tuple(sorted(_PREVIOUS_DEFAULT_POLARITY_TOKENS)))
    assert Policy.from_dict(json.loads(policy.to_json())) == policy
