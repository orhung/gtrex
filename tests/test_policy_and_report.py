import json

import pytest

from gtrex import (
    DEFAULT,
    DEFAULT_POLARITY_TOKENS,
    LEGACY_REPAIR_THRESHOLD,
    PERMISSIVE,
    SCHEMA_VERSION,
    STRICT,
    VERIFIER_REVISION,
    Manifest,
    Policy,
    Verifier,
    profile_certificates,
    repair_all,
    sensitivity,
    summarize_repairs,
)
from gtrex.align import AlignmentParams

LEGACY = DEFAULT.with_threshold(LEGACY_REPAIR_THRESHOLD)

SOURCE = (
    "We depend on a limited number of suppliers for key components. "
    "Operating loss was ($10.0 million) for the year ended December 31, 2023. "
    "Our “Advanced Materials” segment generated revenue of $88.5 million."
)

CLAIMS = [
    "We depend on a limited number of suppliers for key components.",      # exact
    "We depend on  a limited number of suppliers",                          # whitespace
    'Our "Advanced Materials" segment generated revenue of $88.5 million.',  # typography
    "we depend on a limited number of suppliers",                           # case
    "Operating loss was $100 million",                                      # skeleton (unsound)
    "The Company plans to open twelve new distribution centres.",           # unlocated
]


# -- policy ---------------------------------------------------------------


def test_fingerprint_is_stable_and_sensitive():
    assert Policy().fingerprint == Policy().fingerprint
    assert Policy().fingerprint != Policy(repair_threshold=0.66).fingerprint
    assert Policy().fingerprint != Policy(ellipsis_policy="reject").fingerprint
    assert Policy().fingerprint != Policy(min_fragment_tokens=6).fingerprint


def test_fingerprint_covers_the_resolved_polarity_vocabulary():
    """Spelling out the default vocabulary is the same policy; changing it is not."""
    assert Policy(polarity_tokens=tuple(DEFAULT_POLARITY_TOKENS)).fingerprint == Policy().fingerprint
    assert Policy(polarity_tokens=("not",)).fingerprint != Policy().fingerprint


def test_policy_is_hashable_and_its_provenance_read_only():
    policy = Policy(upstream={"prompt_sha256": "aaaa"})
    assert hash(policy) == hash(Policy(upstream={"prompt_sha256": "aaaa"}))
    before = policy.fingerprint
    with pytest.raises(TypeError):
        policy.upstream["prompt_sha256"] = "bbbb"
    assert policy.fingerprint == before


def test_enumerated_fields_are_validated():
    with pytest.raises(ValueError, match="repair_mode"):
        Policy(repair_mode="of")
    with pytest.raises(ValueError, match="ellipsis_policy"):
        Policy(ellipsis_policy="drop")


def test_unknown_schema_is_rejected():
    document = json.loads(Policy().to_json())
    document["schema"] = "someone-else/policy/9"
    with pytest.raises(ValueError, match="unsupported policy schema"):
        Policy.from_dict(document)


def test_stored_fingerprint_must_match_the_policy():
    document = json.loads(Policy(repair_threshold=0.9).to_json())
    document["repair_threshold"] = 0.5  # edited after the fingerprint was taken
    with pytest.raises(ValueError, match="does not match"):
        Policy.from_dict(document)


def test_policy_from_another_verifier_revision_is_rejected():
    document = json.loads(Policy().to_json())
    document["verifier_revision"] = VERIFIER_REVISION + 1
    with pytest.raises(ValueError, match="verifier revision"):
        Policy.from_dict(document)


def test_legacy_groundcheck_policy_migrates_with_a_warning():
    legacy = {
        "schema": "groundcheck/policy/1",
        "ladder_name": "default",
        "accept_through": "case",
        "ellipsis_policy": "fragments",
        "max_claim_tokens": 60,
        "polarity_tokens": "<default>",
        "repair_threshold": 0.65,
        "fingerprint": "e09fa0368a117414",
    }
    with pytest.warns(UserWarning, match="legacy"):
        policy = Policy.from_dict(legacy)
    assert policy.repair_threshold == 0.65
    assert policy.fingerprint != "e09fa0368a117414"


def test_fingerprint_covers_alignment_parameters():
    a = Policy()
    b = Policy(alignment=AlignmentParams(seed_ngram=4))
    assert a.fingerprint != b.fingerprint


def test_fingerprint_covers_upstream_provenance():
    """Two runs with different prompts are not poolable, and the hash says so."""
    a = Policy(upstream={"prompt_sha256": "aaaa", "model": "gemma-4-31b"})
    b = Policy(upstream={"prompt_sha256": "bbbb", "model": "gemma-4-31b"})
    assert a.fingerprint != b.fingerprint


def test_policy_round_trips_through_json():
    original = Policy(
        marker_pattern=r"\[\[X\]\]",
        ellipsis_policy="reject",
        repair_threshold=0.71,
        upstream={"schema_sha256": "deadbeef"},
    )
    restored = Policy.from_dict(json.loads(original.to_json()))
    assert restored.fingerprint == original.fingerprint


def test_policy_rejects_unknown_fields_rather_than_ignoring_them():
    document = json.loads(Policy().to_json())
    document["reparir_threshold"] = 0.9  # typo that would silently do nothing
    with pytest.raises(ValueError, match="unknown policy fields"):
        Policy.from_dict(document)


def test_unsound_acceptance_requires_explicit_opt_in():
    with pytest.raises(ValueError, match="allow_unsound"):
        Policy(accept_through="skeleton")
    assert Policy(accept_through="skeleton", allow_unsound=True).allow_unsound


def test_default_accepts_through_the_last_sound_tier():
    ladder = DEFAULT.resolved_ladder()
    assert ladder.tiers[DEFAULT.acceptance_index()].name == "case"
    assert ladder.tiers[DEFAULT.acceptance_index()].sound


def test_invalid_threshold_is_rejected():
    with pytest.raises(ValueError, match="repair_threshold"):
        Policy(repair_threshold=1.5)


def test_unknown_ladder_name_is_rejected():
    with pytest.raises(ValueError, match="unknown ladder"):
        Policy(ladder_name="nope").resolved_ladder()


def test_with_threshold_returns_a_new_policy():
    base = Policy()
    tuned = base.with_threshold(0.82)
    assert tuned.repair_threshold == 0.82
    assert base.repair_threshold is None  # no default: calibrate or choose one
    assert tuned.fingerprint != base.fingerprint


# -- reporting ------------------------------------------------------------


def _certificates(policy: Policy):
    verifier = Verifier(SOURCE, policy)
    return [verifier.verify(claim) for claim in CLAIMS]


def test_profile_counts_every_claim_once():
    profile = profile_certificates(_certificates(DEFAULT), DEFAULT)
    assert profile.total == len(CLAIMS)
    assert sum(profile.counts.values()) == len(CLAIMS)


def test_profile_cumulative_is_monotone():
    profile = profile_certificates(_certificates(DEFAULT), DEFAULT)
    running = [row[2] for row in profile.cumulative()]
    assert running == sorted(running)


def test_rate_at_each_tier_increases_up_the_ladder():
    profile = profile_certificates(_certificates(DEFAULT), DEFAULT)
    rates = [profile.rate_at(tier) for tier in profile.tiers]
    assert rates == sorted(rates)
    assert rates[0] < rates[-1]  # normalization is doing real work


def test_profile_table_renders():
    profile = profile_certificates(_certificates(DEFAULT), DEFAULT)
    table = profile.table()
    assert "exact" in table and "cumulative" in table
    assert "%" in table


def test_manifest_headline_reports_policy_and_floor():
    profile = profile_certificates(_certificates(DEFAULT), DEFAULT)
    manifest = Manifest(policy=DEFAULT, profile=profile)
    headline = manifest.headline()
    assert DEFAULT.fingerprint in headline
    assert "floor" in headline


def test_manifest_serializes_everything_needed_to_reproduce():
    # One policy for the profile, the repairs and the manifest: a manifest
    # refuses repairs made under a policy other than the one it reports.
    repaired = repair_all(CLAIMS, SOURCE, LEGACY)
    profile = profile_certificates([item.before for item in repaired], LEGACY)
    repairs = summarize_repairs(repaired, LEGACY)
    document = json.loads(Manifest(policy=LEGACY, profile=profile, repairs=repairs).to_json())
    assert document["policy_fingerprint"] == LEGACY.fingerprint
    assert document["policy"]["repair_threshold"] == LEGACY_REPAIR_THRESHOLD
    assert document["tool"]["name"] == "gtrex"
    assert document["policy"]["schema"] == SCHEMA_VERSION == "gtrex/policy/2"
    assert document["policy"]["verifier_revision"] == VERIFIER_REVISION
    assert next(t["name"] for t in document["policy"]["ladder"]) == "exact"
    # Every tier's soundness rationale travels with the data.
    assert all("rationale" in tier for tier in document["policy"]["ladder"])
    assert document["repairs"]["total"] == len(CLAIMS)


def test_sensitivity_shows_the_spread_across_policies():
    """The paper's central experiment, in miniature."""
    results = sensitivity(
        [(SOURCE, CLAIMS)],
        {"strict": STRICT, "default": DEFAULT, "permissive": PERMISSIVE},
    )
    rates = {name: payload["grounded_rate"] for name, payload in results.items()}
    assert rates["strict"] < rates["default"] < rates["permissive"]
    # Same claims, same source; only the verifier changed.
    assert len({payload["fingerprint"] for payload in results.values()}) == 3


def test_repair_summary_tracks_changes():
    summary = summarize_repairs(repair_all(CLAIMS, SOURCE, LEGACY))
    assert summary.total == len(CLAIMS)
    assert summary.changed >= 1
    assert 0.0 <= summary.acceptance_rate <= 1.0
    assert sum(summary.actions.values()) == summary.total
