"""1.1.0: repair defaults to 0.65; unsound-tier matches are not normalized; PERMISSIVE verifies only."""

import dataclasses
import warnings

import pytest

from gtrex import (
    DEFAULT,
    DEFAULT_REPAIR_THRESHOLD,
    LEGACY_REPAIR_THRESHOLD,
    PERMISSIVE,
    STRICT,
    VERIFIER_REVISION,
    DefaultThresholdWarning,
    Policy,
    Repairer,
)
from gtrex.policy import _digest

SOURCE = "Operating loss was ($10.0 million) in 2024. Revenue was flat."
# Collides with the source at the unsound `skeleton` tier: operatinglosswas100million...
COLLISION = "Operating loss was $100 million in 2024."


def test_release_fingerprints():
    assert VERIFIER_REVISION == 7
    # 1.0.0 (revision 6): 7a19cc958fa6d43b, 4729e40976339c97, 23914b431df756e3.
    assert (STRICT.fingerprint, DEFAULT.fingerprint, PERMISSIVE.fingerprint) == (
        "5d19090f1289b5d1",
        "e7f3cb264417247b",
        "1c08d07c06721bdd",
    )


def test_default_threshold_keeps_its_old_name():
    assert DEFAULT_REPAIR_THRESHOLD == LEGACY_REPAIR_THRESHOLD == 0.65
    # The field stays unset, so the fingerprint says nobody chose a threshold.
    assert DEFAULT.repair_threshold is None


def test_permissive_only_verifies():
    assert PERMISSIVE.repair_mode == "off"
    result = Repairer(SOURCE, PERMISSIVE).repair(COLLISION)
    # Counted as grounded (that inflation is what PERMISSIVE measures), but the
    # record keeps the model's wording: nothing is rewritten to the source.
    assert result.action == "accepted"
    assert result.text == COLLISION
    assert result.threshold is None


def test_unsound_tier_match_goes_through_the_guards():
    policy = Policy(accept_through="skeleton", allow_unsound=True, repair_threshold=0.65)
    assert policy.watched_polarity()  # guards on
    result = Repairer(SOURCE, policy).repair(COLLISION)
    assert result.before.grounded and not result.before.tier_sound
    # 1.0.0 normalized this to "($10.0 million)" without consulting any guard.
    assert result.action == "rejected"
    assert result.stage == "numeric_guard"


def test_sound_tier_match_is_still_normalized():
    policy = Policy(accept_through="skeleton", allow_unsound=True, repair_threshold=0.65)
    result = Repairer(SOURCE, policy).repair("operating loss was ($10.0 MILLION) in 2024.")
    assert result.before.tier == "case"
    assert result.action == "normalized"
    assert result.text == "Operating loss was ($10.0 million) in 2024."


def test_unguarded_unsound_substitution_warns():
    with pytest.warns(UserWarning, match="unsound tier, substitutes"):
        Policy(accept_through="skeleton", allow_unsound=True, numeric_guard=False)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Policy(accept_through="skeleton", allow_unsound=True)  # guards on
        Policy(accept_through="skeleton", allow_unsound=True, numeric_guard=False,
               repair_mode="annotate")
        PERMISSIVE.with_threshold(0.9)


def test_default_threshold_matches_an_explicit_one():
    claim = "Operating loss was ($10.0 million) for 2024."
    with pytest.warns(DefaultThresholdWarning):
        implicit = Repairer(SOURCE, DEFAULT).repair(claim)
    explicit = Repairer(SOURCE, DEFAULT.with_threshold(0.65)).repair(claim)
    assert (implicit.action, implicit.stage, implicit.text) == (
        explicit.action, explicit.stage, explicit.text
    )
    assert (implicit.threshold_source, explicit.threshold_source) == ("default", "policy")


def test_revision_6_policy_migrates_with_its_fields_unchanged():
    written = Policy(match_boundaries=False, polarity_tokens=("not", "no"), repair_threshold=0.8)
    document = written.as_dict()
    document["verifier_revision"] = 6
    identity = dict(document)
    identity["ladder"] = [
        {key: value for key, value in tier.items() if key != "rationale"}
        for tier in document["ladder"]
    ]
    document["fingerprint"] = _digest(identity)
    with pytest.warns(UserWarning, match="0.1.0b1-1.0.0 policy"):
        loaded = Policy.from_dict(document)
    assert loaded.migrated_from["verifier_revision"] == 6
    assert loaded.migrated_from["fingerprint"] == document["fingerprint"]
    # Revision 6 already had every field; none is replaced by a later default.
    assert dataclasses.replace(loaded, migrated_from=None) == written
    assert loaded.fingerprint == written.fingerprint
