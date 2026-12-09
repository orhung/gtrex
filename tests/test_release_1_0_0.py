"""1.0.0: the default policy watches higher/lower; beta policy files keep their fields.

The 1.0.0 fingerprints themselves are pinned, with their 1.1.0 successors, in
test_release_1_1_0.py.
"""

import json
from pathlib import Path

import pytest

from gtrex import DEFAULT, Policy, Repairer
from gtrex.policy import _PREVIOUS_DEFAULT_POLARITY_TOKENS

FIXTURES = Path(__file__).parent / "fixtures"
SOURCE = (
    "Gross margin was higher in fiscal 2023 than in fiscal 2022, primarily because of "
    "pricing. Operating expenses were lower than planned."
)


@pytest.mark.parametrize(
    "claim",
    [
        "Gross margin was lower in fiscal 2023 than in fiscal 2022, primarily because of "
        "pricing.",
        "Operating expenses were higher than planned.",
    ],
)
def test_higher_lower_swap_is_not_substituted(claim):
    result = Repairer(SOURCE, DEFAULT.with_threshold(0.65)).repair(claim)
    assert result.action == "rejected"
    assert result.stage == "polarity_guard"


@pytest.mark.parametrize(
    "claim",
    [
        "Gross margin was higher in fiscal 2023 than fiscal 2022, primarily because of "
        "pricing.",
        "Operating expenses were lower than we planned.",
    ],
)
def test_unchanged_direction_still_repairs(claim):
    result = Repairer(SOURCE, DEFAULT.with_threshold(0.65)).repair(claim)
    assert result.action == "substituted"
    assert result.after is not None and result.after.grounded


def test_source_extra_direction_word_follows_existing_direction_rule():
    result = Repairer(
        "Revenue was higher than planned in 2024.", DEFAULT.with_threshold(0.65)
    ).repair("Revenue was than planned in 2024.")
    assert result.action == "substituted"
    assert result.text == "Revenue was higher than planned in 2024."


def test_default_watches_higher_and_lower():
    assert {"higher", "lower"} <= DEFAULT.watched_polarity()
    # Pre-release policies from 0.1.0a2 to 0.1.0a5 migrate to the current default.
    assert not {"higher", "lower"} & _PREVIOUS_DEFAULT_POLARITY_TOKENS


def test_beta_policy_file_keeps_its_fields():
    document = json.loads((FIXTURES / "gtrex-0.1.0b4-policy.json").read_text(encoding="utf-8"))
    # Written at verifier revision 6; 1.1.0 re-fingerprints it under revision 7
    # without touching any field.
    with pytest.warns(UserWarning, match="verifier revision 6"):
        policy = Policy.from_dict(document)
    assert document["fingerprint"] == "63c0146e38cdb3cd"
    assert policy.migrated_from["fingerprint"] == "63c0146e38cdb3cd"
    assert policy.fingerprint == "df7bcdec27c3b89e"
    assert not {"higher", "lower"} & policy.watched_polarity()
    assert policy != DEFAULT
    # The file reproduces the beta's decisions, including the swap it did not watch.
    result = Repairer(SOURCE, policy.with_threshold(0.65)).repair(
        "Operating expenses were higher than planned."
    )
    assert result.action == "substituted"
