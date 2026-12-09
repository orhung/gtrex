"""Regression tests for the 0.1.0a2 reliability fixes (F01-F11).

`test_release_contracts.py` is the independent contract suite these fixes were
written against. This file adds the follow-on cases each fix called for:
multiple occurrences, mutation and round trips, zero/one/tie calibration
edges, non-finite inputs, identity mismatches, and CLI error paths.

Special characters are built with chr() so that no editor can silently turn
an escape into the character or back.
"""

import itertools
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from gtrex import (
    DEFAULT,
    LEGACY_REPAIR_THRESHOLD,
    PERMISSIVE,
    SCHEMA_VERSION,
    VERIFIER_REVISION,
    AlignmentParams,
    Calibration,
    CalibrationError,
    LabelledRepair,
    Ladder,
    LadderProfile,
    Manifest,
    Policy,
    Tier,
    Transform,
    calibrate_coverage,
    calibrate_risk,
    check_calibration,
    evaluate_threshold,
    numeric_keys,
    profile_certificates,
    register_transform,
    repair,
    repair_all,
    summarize_repairs,
    tokenize,
    verify,
)
from gtrex.cli import main
from gtrex.normalize import (
    NormalizedText,
    casefold,
    default_ladder,
    nfkc,
)

QUARTER = chr(0x00BC)
HALF = chr(0x00BD)
FRACTION_SLASH = chr(0x2044)
FI = chr(0xFB01)
SHARP_S = chr(0x00DF)
CIRCLED_ONE = chr(0x2460)
FULLWIDTH_ONE, FULLWIDTH_TWO = chr(0xFF11), chr(0xFF12)
ELLIPSIS = chr(0x2026)
LEFT_QUOTE, RIGHT_QUOTE = chr(0x201C), chr(0x201D)

FIXTURES = Path(__file__).parent / "fixtures"
LEGACY = DEFAULT.with_threshold(LEGACY_REPAIR_THRESHOLD)

SOURCE = (
    "We depend on a limited number of suppliers for key components. "
    "Operating loss was ($10.0 million) for the year ended December 31, 2023. "
    "Revenue increased .5% over the prior year."
)


def _identity(text):
    return NormalizedText.identity(text)


# -- F01: normalization boundaries and numeric collisions -----------------


def test_f01_region_boundaries_are_detected():
    projected = nfkc(_identity("a" + QUARTER + "b"))
    assert projected.text == "a1" + FRACTION_SLASH + "4b"
    assert projected.splits_region(0, 2)       # ends inside the expansion
    assert projected.splits_region(2, 5)       # starts inside it
    assert not projected.splits_region(1, 4)   # the whole expansion
    assert not projected.splits_region(0, 5)


def test_f01_composite_numeric_forms_do_not_fuse_with_digits():
    assert nfkc(_identity("1" + HALF)).text == "1" + HALF
    assert nfkc(_identity(HALF + "2")).text == HALF + "2"
    assert nfkc(_identity(CIRCLED_ONE + "0")).text == CIRCLED_ONE + "0"
    # Away from digits they still fold.
    assert nfkc(_identity(HALF + " cup")).text == "1" + FRACTION_SLASH + "2 cup"
    assert nfkc(_identity(CIRCLED_ONE + " item")).text == "1 item"


def test_f01_plain_digits_in_other_scripts_still_fold():
    assert nfkc(_identity(FULLWIDTH_ONE + FULLWIDTH_TWO)).text == "12"


def test_f01_a_mixed_number_with_a_space_still_matches_its_folded_spelling():
    claim = "1 1" + FRACTION_SLASH + "2 cups"
    certificate = verify(claim, "1 " + HALF + " cups")
    assert certificate.grounded
    assert certificate.span_text == "1 " + HALF + " cups"


def test_f01_whole_sharp_s_matches_but_half_of_it_does_not():
    source = SHARP_S + "e"
    whole = verify("sse", source)
    assert whole.grounded and whole.span_text == SHARP_S + "e"
    assert not verify("se", source).grounded


def test_f01_the_unsound_tier_does_not_rescue_a_partial_expansion():
    certificate = verify("Profit f", "Profit " + FI + "ne", PERMISSIVE)
    assert not certificate.grounded
    assert certificate.verdict == "unlocated"


def test_f01_every_later_occurrence_is_tried():
    source = "Ownership: " + QUARTER + "; Ownership: " + QUARTER + "; Ownership: 1."
    certificate = verify("Ownership: 1", source)
    assert certificate.grounded
    assert certificate.start == source.rindex("Ownership: 1")
    assert source[certificate.start : certificate.end] == "Ownership: 1"


def test_f01_located_span_normalizes_back_to_the_claim():
    ladder = default_ladder()
    source = "The " + LEFT_QUOTE + "Company" + RIGHT_QUOTE + " &amp;  its\n suppliers."
    claim = 'the "company" & its suppliers'
    certificate = verify(claim, source)
    assert certificate.grounded and certificate.tier == "case"
    index = ladder.index_of("case")

    def project(text):
        current = _identity(text)
        for tier in ladder.tiers[: index + 1]:
            current = tier.apply(current)
        return current.text

    assert project(certificate.span_text) == project(claim)


# -- F02: repair modes, salvage and annotation evidence ------------------

SPLICED = (
    "We depend on a limited number of suppliers for key components ... "
    "we never earned $999 billion."
)
STITCHED = (
    "We depend on a limited number of suppliers ... "
    "for the year ended December 31, 2023."
)


def test_f02_salvage_is_off_by_default_and_in_the_fingerprint():
    assert Policy().salvage_policy == "off"
    opted = Policy(salvage_policy="longest_grounded")
    assert opted.fingerprint != Policy().fingerprint
    with pytest.raises(ValueError, match="salvage_policy"):
        Policy(salvage_policy="always")


def test_f02_opted_in_salvage_records_the_discarded_fragment():
    policy = Policy(repair_threshold=0.65, salvage_policy="longest_grounded")
    result = repair(SPLICED, SOURCE, policy)
    assert result.action == "salvaged"
    assert result.text in SOURCE
    assert result.before.claim == SPLICED
    assert result.grounded and result.after is not None and result.after.grounded
    payload = json.loads(json.dumps(result.as_dict()))
    assert payload["salvage"]["discarded"] == ["we never earned $999 billion."]
    assert "not" in payload["salvage"]["caveat"]
    assert payload["salvage"]["kept"].startswith("We depend on")


def test_f02_opted_in_salvage_under_annotate_keeps_the_claim():
    policy = Policy(
        repair_mode="annotate", repair_threshold=0.65, salvage_policy="longest_grounded"
    )
    result = repair(SPLICED, SOURCE, policy)
    assert result.action == "annotated"
    assert result.stage == "fragment_salvage"
    assert result.text == SPLICED
    assert result.accepted and not result.grounded
    assert result.after is None
    assert result.salvage is not None


def test_f02_unchanged_text_carries_no_after_certificate():
    result = repair("We depend on a limited number of suppliers", SOURCE, LEGACY)
    assert result.action == "accepted"
    assert result.after is None
    assert result.as_dict()["changed"] is False
    assert result.grounded and result.certificate is result.before


def test_f02_off_mode_keeps_a_stitched_claim_the_policy_accepts():
    policy = Policy(repair_mode="off", require_contiguous=False)
    result = repair(STITCHED, SOURCE, policy)
    assert result.before.verdict == "stitched" and result.before.grounded
    assert result.accepted and result.text == STITCHED
    assert result.action == "accepted" and not result.changed


def test_f02_substitute_mode_never_stores_a_stitched_claim():
    policy = Policy(require_contiguous=False, repair_threshold=0.65)
    result = repair(STITCHED, SOURCE, policy)
    assert result.text is None or result.text in SOURCE


@pytest.mark.parametrize("mode", ["off", "annotate", "substitute"])
def test_f02_degenerate_claims_are_rejected_in_every_mode(mode):
    policy = Policy(repair_mode=mode, repair_threshold=None if mode == "off" else 0.5)
    result = repair("...", SOURCE, policy)
    assert not result.accepted
    assert result.before.verdict == "degenerate"


def test_f02_annotation_is_retained_but_not_grounded():
    policy = Policy(repair_mode="annotate", repair_threshold=0.5)
    claim = "the operating loss was ($10.0 million) for that year"
    result = repair(claim, SOURCE, policy)
    assert result.action == "annotated"
    assert result.accepted and not result.grounded
    payload = result.as_dict()
    assert payload["accepted"] is True and payload["grounded"] is False
    assert payload["alignment"]["text"] == result.alignment.text
    summary = summarize_repairs([result], policy)
    assert summary.retained == 1 and summary.grounded == 0


# -- F03: policy identity, loading and immutability ----------------------


def _one_tier(*steps, rationale="r"):
    return Ladder((Tier("exact", steps, True, rationale),))


def test_f03_unregistered_callables_are_refused_at_construction():
    with pytest.raises(TypeError, match="not a registered transform"):
        Policy(ladder_name="custom", ladder=_one_tier(lambda prev: prev))
    rogue = Transform("tests.never_registered", 1, lambda prev: prev)
    with pytest.raises(TypeError, match="not a registered transform"):
        Policy(ladder_name="custom", ladder=_one_tier(rogue))


def _drop_digits(prev):
    from gtrex.normalize import _rebuild

    return _rebuild(
        prev, [("" if c.isdigit() else c, i, i + 1) for i, c in enumerate(prev.text)]
    )


DROP_DIGITS = Transform("tests.drop_digits", 1, _drop_digits)
register_transform("tests.drop_digits", 1, lambda: DROP_DIGITS)


def test_f03_a_registered_custom_transform_round_trips():
    policy = Policy(ladder_name="custom", ladder=_one_tier(DROP_DIGITS, casefold))
    restored = Policy.from_dict(json.loads(policy.to_json()))
    assert restored.fingerprint == policy.fingerprint
    assert verify("acme", "ACME 2023", restored).grounded


def test_f03_an_op_cannot_be_registered_twice():
    with pytest.raises(ValueError, match="already registered"):
        register_transform("casefold", 1, lambda: DROP_DIGITS)


def test_f03_unknown_or_changed_transforms_are_refused_on_load():
    document = json.loads(Policy(ladder_name="custom", ladder=_one_tier(casefold)).to_json())
    document.pop("fingerprint")
    unknown = json.loads(json.dumps(document))
    unknown["ladder"][0]["steps"][0]["op"] = "tests.nowhere"
    with pytest.raises(ValueError, match="unknown transform"):
        Policy.from_dict(unknown)
    newer = json.loads(json.dumps(document))
    newer["ladder"][0]["steps"][0]["version"] = 99
    with pytest.raises(ValueError, match="version"):
        Policy.from_dict(newer)


def test_f03_marker_pattern_is_a_step_parameter():
    policy = Policy(marker_pattern=r"\[\[M\]\]")
    steps = policy.as_dict()["ladder"][0]["steps"]
    assert steps == [{"op": "separate_markers", "version": 1, "params": {"pattern": r"\[\[M\]\]"}}]
    assert policy.fingerprint != Policy(marker_pattern=r"\[\[N\]\]").fingerprint
    with pytest.raises(ValueError, match="invalid marker pattern"):
        Policy(marker_pattern="(")


def test_f03_marker_pattern_cannot_be_silently_ignored_by_a_custom_ladder():
    with pytest.raises(ValueError, match="marker_pattern"):
        Policy(ladder_name="custom", ladder=_one_tier(casefold), marker_pattern="x")


def test_f03_the_builtin_ladder_under_its_own_name_is_the_same_policy():
    assert Policy(ladder=default_ladder()).fingerprint == Policy().fingerprint


def test_f03_a_serialized_builtin_ladder_that_differs_is_refused():
    document = Policy().as_dict()
    document["ladder"][3]["steps"] = []  # the case tier no longer folds case
    with pytest.raises(ValueError, match="differs from the built-in"):
        Policy.from_dict(document)


def test_f03_rationale_is_documentation_not_identity():
    a = Policy(ladder_name="custom", ladder=_one_tier(casefold, rationale="one"))
    b = Policy(ladder_name="custom", ladder=_one_tier(casefold, rationale="two"))
    assert a.fingerprint == b.fingerprint
    assert a.as_dict()["ladder"][0]["rationale"] == "one"


def test_f03_nested_lists_are_frozen_and_exported_detached():
    tags = ["a"]
    policy = Policy(upstream={"model": {"tags": tags}})
    before = policy.fingerprint
    tags.append("b")
    assert policy.upstream["model"]["tags"] == ("a",)
    exported = policy.as_dict()
    exported["upstream"]["model"]["tags"].append("c")
    assert policy.fingerprint == before
    assert Policy.from_dict(json.loads(policy.to_json())).fingerprint == before


@pytest.mark.parametrize(
    "upstream,error",
    [
        ({"x": {1, 2}}, TypeError),
        ({"x": float("nan")}, ValueError),
        ({1: "a"}, TypeError),
        ({"x": object()}, TypeError),
    ],
)
def test_f03_provenance_must_be_json_compatible(upstream, error):
    with pytest.raises(error):
        Policy(upstream=upstream)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"require_contiguous": "yes"},
        {"numeric_guard": 1},
        {"allow_unsound": None},
        {"min_fragment_tokens": 8.0},
        {"min_fragment_tokens": True},
        {"repair_threshold": True},
        {"repair_threshold": "0.9"},
        {"polarity_tokens": "not"},
        {"accept_through": "nowhere"},
    ],
)
def test_f03_policy_fields_are_type_checked(kwargs):
    with pytest.raises((TypeError, ValueError)):
        Policy(**kwargs)


def test_f03_equal_numbers_are_one_configuration():
    assert Policy(repair_threshold=1).fingerprint == Policy(repair_threshold=1.0).fingerprint
    assert (
        Policy(alignment=AlignmentParams(match_score=2)).fingerprint
        == Policy(alignment=AlignmentParams(match_score=2.0)).fingerprint
    )


def test_f03_a_real_0_1_0a1_policy_migrates_and_keeps_its_old_identity():
    document = json.loads((FIXTURES / "gtrex-0.1.0a1-policy.json").read_text(encoding="utf-8"))
    assert document["schema"] == "gtrex/policy/1"
    with pytest.warns(UserWarning, match="legacy"):
        policy = Policy.from_dict(document)
    assert policy.migrated_from["fingerprint"] == document["fingerprint"]
    assert policy.salvage_policy == "off"
    assert policy.repair_threshold == 0.65
    assert policy.marker_pattern == document["marker_pattern"]
    # Lineage is recorded, not digested: the migrated policy is the same
    # configuration as a fresh one.
    fresh = Policy(repair_threshold=0.65, marker_pattern=document["marker_pattern"])
    assert policy.fingerprint == fresh.fingerprint
    assert policy.as_dict()["migrated_from"]["schema"] == "gtrex/policy/1"
    # ... and it survives a round trip through the current schema.
    restored = Policy.from_dict(json.loads(policy.to_json()))
    assert restored.migrated_from == policy.migrated_from
    assert restored.fingerprint == policy.fingerprint


def test_f03_a_legacy_policy_with_a_custom_ladder_is_refused():
    document = json.loads((FIXTURES / "gtrex-0.1.0a1-policy.json").read_text(encoding="utf-8"))
    document["ladder_name"] = "custom"
    with pytest.raises(ValueError, match="cannot be migrated"):
        Policy.from_dict(document)
    document["ladder_name"] = "default"
    document["ladder"] = document["ladder"][:4]  # a different ladder under a builtin name
    with pytest.raises(ValueError, match="cannot be migrated"):
        Policy.from_dict(document)


def test_f03_policies_and_calibrations_pickle_and_deep_copy():
    import copy
    import pickle

    policy = Policy(
        ladder_name="custom",
        ladder=_one_tier(DROP_DIGITS, casefold),
        upstream={"model": {"tags": ["a"]}},
        repair_threshold=0.7,
    )
    for clone in (pickle.loads(pickle.dumps(policy)), copy.deepcopy(policy)):
        assert clone == policy and clone.fingerprint == policy.fingerprint
        with pytest.raises(TypeError):
            clone.upstream["model"]["x"] = 1
    migrated = pickle.loads(pickle.dumps(Policy(marker_pattern="M", migrated_from={"schema": "x"})))
    assert migrated.migrated_from["schema"] == "x"
    calibration = calibrate_risk(_faithful(100), policy=DEFAULT)
    assert pickle.loads(pickle.dumps(calibration)).as_dict() == calibration.as_dict()


def test_f03_the_manifest_records_the_unicode_database():
    import unicodedata

    certificate = verify("We depend", SOURCE)
    manifest = Manifest(policy=DEFAULT, profile=profile_certificates([certificate], DEFAULT))
    tool = manifest.as_dict()["tool"]
    assert tool["unicode_version"] == unicodedata.unidata_version
    assert tool["verifier_revision"] == VERIFIER_REVISION


# -- F04: acceptance aggregation and policy identity ---------------------


def test_f04_a_profile_refuses_certificates_from_two_policies():
    profile = LadderProfile(tiers=list(DEFAULT.resolved_ladder().names()))
    profile.add(verify("We depend", SOURCE, DEFAULT))
    with pytest.raises(ValueError, match="mixes policies"):
        profile.add(verify("We depend", SOURCE, LEGACY))


def test_f04_profiles_merge_only_under_one_policy():
    a = profile_certificates([verify("We depend", SOURCE)], DEFAULT)
    b = profile_certificates([verify("absent words", SOURCE)], DEFAULT)
    a.merge(b)
    assert a.total == 2 and a.accepted == 1
    other = profile_certificates([verify("We depend", SOURCE, LEGACY)], LEGACY)
    with pytest.raises(ValueError, match="mixes policies"):
        a.merge(other)


def test_f04_repair_summaries_refuse_mixed_policies():
    items = repair_all(["We depend"], SOURCE, LEGACY)
    other = repair_all(["We depend"], SOURCE, LEGACY.with_threshold(0.9))
    with pytest.raises(ValueError, match="mixes policies"):
        summarize_repairs(items + other)
    with pytest.raises(ValueError, match="mixes policies"):
        summarize_repairs(items, DEFAULT)


def test_f04_a_manifest_refuses_parts_from_another_policy():
    repaired = repair_all(["We depend"], SOURCE, LEGACY)
    profile = profile_certificates([verify("We depend", SOURCE)], DEFAULT)
    with pytest.raises(ValueError, match="one policy"):
        Manifest(policy=DEFAULT, profile=profile, repairs=summarize_repairs(repaired))
    strict_profile = LadderProfile(tiers=["exact"])
    with pytest.raises(ValueError, match="ladder"):
        Manifest(policy=DEFAULT, profile=strict_profile)


def test_f04_manifest_reports_both_rates_apart():
    policy = Policy(require_contiguous=False)
    certificate = verify(STITCHED, SOURCE, policy)
    assert certificate.grounded and certificate.verdict == "stitched"
    rates = Manifest(policy=policy, profile=profile_certificates([certificate], policy)).as_dict()[
        "rates"
    ]
    assert rates["policy_accepted_rate"] == 1.0
    assert rates["contiguous_rate_through_accept_tier"] == 0.0


def test_f04_quickstart_runs_under_one_policy():
    script = Path(__file__).resolve().parents[1] / "examples" / "quickstart.py"
    if not script.exists():
        pytest.skip("examples are not part of this distribution")
    run = subprocess.run(
        [sys.executable, "-X", "utf8", str(script)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert run.returncode == 0, run.stderr
    assert "accepted as grounded under policy {}".format(LEGACY.fingerprint) in run.stdout


# -- F05: full precision ---------------------------------------------------


def test_f05_repair_json_keeps_full_precision_scores():
    policy = Policy(repair_mode="annotate", repair_threshold=0.5)
    result = repair("the operating loss was ($10.0 million) for that year", SOURCE, policy)
    payload = json.loads(json.dumps(result.as_dict()))
    for key in ("score", "coverage", "alignment_score"):
        assert payload["alignment"][key] == getattr(result.alignment, key)


def test_f05_reports_do_not_round():
    certificates = [verify(c, SOURCE) for c in ("We depend", "absent", "absent too")]
    profile = profile_certificates(certificates, DEFAULT)
    assert profile.as_dict()["accepted_rate"] == 1 / 3
    assert profile.as_dict()["cumulative"][-1]["share"] == 1 / 3
    summary = summarize_repairs(repair_all(["We depend", "absent", "absent too"], SOURCE, LEGACY))
    assert summary.as_dict()["acceptance_rate"] == 1 / 3


# -- F06: candidates and ties ----------------------------------------------


def test_f06_an_accept_nothing_threshold_is_reported_as_such():
    examples = [LabelledRepair(0.5, False, str(i)) for i in range(100)]
    calibration = calibrate_risk(examples)
    assert calibration.threshold == 1.0
    assert calibration.empirical["acceptance_rate"] == 0.0
    assert any("accepts none" in note for note in calibration.notes)


def test_f06_the_threshold_is_an_observed_score_or_one():
    import random

    rng = random.Random(5)
    examples = [
        LabelledRepair(rng.random(), rng.random() < 0.7, str(i)) for i in range(400)
    ]
    calibration = calibrate_risk(examples, alpha=0.2, delta=0.1)
    assert calibration.threshold in {e.score for e in examples} | {1.0}


def test_f06_a_tied_score_is_decided_by_the_deployment_rule():
    examples = [LabelledRepair(0.8, True, "f{}".format(i)) for i in range(97)]
    examples += [LabelledRepair(0.8, False, "u{}".format(i)) for i in range(3)]
    calibration = calibrate_risk(examples, alpha=0.1, delta=0.1)
    assert calibration.threshold == 0.8
    assert calibration.empirical["acceptance_rate"] == 1.0
    assert calibration.empirical["violations"] == 3
    assert evaluate_threshold(examples, calibration.threshold)["acceptance_rate"] == 1.0


def test_f06_p_value_is_the_exact_binomial_tail():
    examples = [LabelledRepair(1.0, True, str(i)) for i in range(3)]
    calibration = calibrate_risk(examples, alpha=0.5, delta=0.2)
    assert calibration.threshold == 1.0
    assert calibration.empirical["p_value"] == pytest.approx(0.125, abs=1e-15)


def test_f06_grid_endpoints():
    examples = [LabelledRepair(0.0, True, str(i)) for i in range(100)]
    assert calibrate_risk(examples, grid=[1.0, 0.0]).threshold == 0.0
    assert calibrate_risk(examples, grid=[1.0]).threshold == 1.0


def test_f06_exhaustive_small_population_respects_delta():
    """Every multinomial state of 10 IID draws: P(certified risk > alpha) <= delta."""
    population = [(0.95, False, 0.1), (0.9, True, 0.5), (0.9, False, 0.1), (0.3, True, 0.3)]
    n, alpha, delta = 10, 0.3, 0.1
    breach = uncertified = mass = 0.0
    for counts in itertools.product(range(n + 1), repeat=len(population)):
        if sum(counts) != n:
            continue
        weight = math.factorial(n)
        for count, (_, _, probability) in zip(counts, population, strict=True):
            weight = weight / math.factorial(count) * probability**count
        mass += weight
        examples = [
            LabelledRepair(score, faithful, "g{}-{}".format(k, j))
            for k, (count, (score, faithful, _)) in enumerate(
                zip(counts, population, strict=True)
            )
            for j in range(count)
        ]
        try:
            threshold = calibrate_risk(examples, alpha=alpha, delta=delta).threshold
        except CalibrationError:
            uncertified += weight
            continue
        risk = sum(p for score, faithful, p in population if score >= threshold and not faithful)
        if risk > alpha + 1e-12:
            breach += weight
    assert mass == pytest.approx(1.0)
    assert breach <= delta + 1e-12
    assert uncertified < 1.0


# -- F07: validation, metadata and binding --------------------------------


@pytest.mark.parametrize("score", [True, "0.9", math.nan, math.inf, -0.1, 1.1, None])
def test_f07_labelled_repair_rejects_bad_scores(score):
    with pytest.raises((TypeError, ValueError)):
        LabelledRepair(score, True)


def test_f07_other_entry_points_validate():
    with pytest.raises(TypeError):
        LabelledRepair(0.5, True, group=7)
    with pytest.raises((TypeError, ValueError)):
        evaluate_threshold([LabelledRepair(0.5, True)], math.nan)
    with pytest.raises(ValueError):
        calibrate_risk([LabelledRepair(0.5, True)], grid=[])
    with pytest.raises(TypeError):
        calibrate_risk([(0.5, True)])
    with pytest.raises((TypeError, ValueError)):
        calibrate_risk([LabelledRepair(0.5, True)], alpha=True)


def _faithful(n, score=0.9):
    return [LabelledRepair(score, True, str(i)) for i in range(n)]


def test_f07_risk_calibration_records_target_stage_and_data():
    calibration = calibrate_risk(_faithful(100))
    payload = json.loads(json.dumps(calibration.as_dict(), allow_nan=False))
    assert payload["schema"] == "gtrex/calibration/1"
    assert payload["target"] == "joint_false_acceptance"
    assert payload["stage"] == "alignment_score_filter"
    assert payload["acceptance_rule"] == "score >= threshold"
    assert payload["method_revision"] == 2
    assert payload["guarantee_status"] == "conditional"
    assert payload["assumptions"]["group_check"] == "passed"
    assert payload["binding"] is None
    shuffled = calibrate_risk(list(reversed(_faithful(100))))
    assert shuffled.data_sha256 == calibration.data_sha256
    assert calibrate_risk(_faithful(101)).data_sha256 != calibration.data_sha256


def test_f07_group_check_statuses():
    ungrouped = [LabelledRepair(0.9, True) for _ in range(100)]
    assert calibrate_risk(ungrouped).assumptions["group_check"] == "not_possible"
    partial = [*_faithful(99), LabelledRepair(0.9, True)]
    assert calibrate_risk(partial).assumptions["examples_without_group"] == 1
    assert calibrate_risk(partial).assumptions["group_check"] == "partial"


def test_f07_coverage_calibration_records_its_assumption():
    calibration = calibrate_coverage([i / 100 for i in range(1, 100)], alpha=0.1)
    assert calibration.target == "genuine_repair_coverage"
    assert calibration.assumptions["exchangeable_faithful_scores"] == "assumed, not checked"


def test_f07_binding_follows_the_pre_threshold_identity():
    calibration = calibrate_risk(_faithful(100), policy=DEFAULT)
    assert calibration.binding["pre_threshold_fingerprint"] == DEFAULT.pre_threshold_fingerprint
    calibration.check_binding(DEFAULT)
    calibration.check_binding(DEFAULT.with_threshold(0.95))  # the threshold is not bound
    for other in (
        # The mode decides which claims reach alignment, so it is bound.
        Policy(repair_mode="annotate"),
        Policy(numeric_guard=False),
        Policy(salvage_policy="longest_grounded"),
        Policy(alignment=AlignmentParams(seed_ngram=4)),
        Policy(upstream={"model": "another"}),
    ):
        with pytest.raises(ValueError, match="pre-threshold"):
            calibration.check_binding(other)
    with pytest.raises(ValueError, match="not bound"):
        calibrate_risk(_faithful(100)).check_binding(DEFAULT)


def test_f07_calibration_round_trips():
    calibration = calibrate_risk(_faithful(100), policy=DEFAULT)
    restored = Calibration.from_dict(json.loads(json.dumps(calibration.as_dict())))
    assert restored.as_dict() == calibration.as_dict()


def test_f07_a_0_1_0a1_calibration_loads_unbound_and_uncertified():
    report = json.loads((FIXTURES / "gtrex-0.1.0a1-calibration.json").read_text(encoding="utf-8"))
    legacy = Calibration.from_dict(report["risk"])
    assert not legacy.bound
    assert legacy.guarantee_status == "uncertified"
    with pytest.raises(ValueError, match="not bound"):
        legacy.check_binding(DEFAULT)


def test_f07_manifest_accepts_only_a_matching_calibration():
    calibration = calibrate_risk(_faithful(100), policy=DEFAULT)
    policy = DEFAULT.with_threshold(calibration.threshold)
    profile = profile_certificates([verify("We depend", SOURCE, policy)], policy)
    document = Manifest(policy=policy, profile=profile, calibration=calibration).as_dict()
    assert document["calibration"]["threshold"] == policy.repair_threshold
    check_calibration(calibration, policy.with_threshold(0.95))  # more conservative
    with pytest.raises(ValueError, match="below the calibrated"):
        check_calibration(calibration, policy.with_threshold(0.5))
    with pytest.raises(ValueError, match="not bound"):
        Manifest(policy=policy, profile=profile, calibration=calibrate_risk(_faithful(100)))


# -- F08: alignment parameter validation -----------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"seed_ngram": True},
        {"max_regions": 2.0},
        {"region_pad_tokens": 1.5},
        {"coverage_weight": True},
        {"case_sensitive": "yes"},
        {"case_sensitive": 1},
        {"match_score": "2"},
        {"mismatch_score": 1.0},
        {"gap_open": 0.5},
        {"gap_extend": math.inf},
        {"mismatch_score": math.nan},
    ],
)
def test_f08_more_invalid_parameters(kwargs):
    with pytest.raises((TypeError, ValueError)):
        AlignmentParams(**kwargs)


def test_f08_zero_penalties_are_allowed():
    params = AlignmentParams(gap_open=0.0, gap_extend=0.0, mismatch_score=0.0)
    assert params.gap_open == 0.0


def test_f08_json_alignment_is_validated_on_load():
    document = Policy().as_dict()
    document["alignment"]["case_sensitive"] = "false"
    with pytest.raises(TypeError, match="case_sensitive"):
        Policy.from_dict(document)
    document = Policy().as_dict()
    document["alignment"]["seed"] = 3
    with pytest.raises(ValueError, match="unknown alignment"):
        Policy.from_dict(document)


# -- F09: numbers ------------------------------------------------------------


@pytest.mark.parametrize(
    "text,keys",
    [
        ("No.5", {"5"}),
        ("Revenue was 5.", {"5"}),
        ("rose 5.5.", {"5.5"}),
        ("$.5 million", {"0.5"}),
        ("(.25)", {"0.25"}),
        ("...5", {"5"}),
        (".0", {"0"}),
        ("0.50", {"0.5"}),
        ("1,2", {"1,2"}),
        ("12,345,678.90", {"12345678.9"}),
        ("1234,567", {"1234,567"}),
        ("1.200.000", {"1.200.000"}),
        ("Q4 FY2023", {"4", "2023"}),
        ("Dec. 31, 2023", {"31", "2023"}),
    ],
)
def test_f09_numeric_key_fixtures(text, keys):
    assert numeric_keys(text) == keys


def test_f09_tokenizer_keeps_a_leading_decimal_whole():
    assert [t.text for t in tokenize("up .5% vs 5%")] == ["up", ".5", "%", "vs", "5", "%"]
    assert [t.text for t in tokenize("No.5")] == ["No", ".", "5"]


def test_f09_equal_spellings_of_a_leading_decimal_pass_the_guard():
    result = repair("Revenue increased 0.5% over the prior year", SOURCE, LEGACY)
    assert result.accepted
    assert result.text == "Revenue increased .5% over the prior year"


# -- F10: command line errors -------------------------------------------------


def _jsonl(path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def test_f10_invalid_policy_values_are_reported(tmp_path):
    claims = _jsonl(tmp_path / "c.jsonl", [{"claim": "We depend", "source": SOURCE}])
    with pytest.raises(SystemExit, match=r"invalid policy.*accept_through"):
        main(["verify", str(claims), "--accept-through", "nowhere"])
    with pytest.raises(SystemExit, match="cannot read"):
        main(["verify", str(claims), "--policy-file", str(tmp_path / "missing.json")])
    bad = tmp_path / "bad.json"
    bad.write_text('{"numeric_guard": "yes"}', encoding="utf-8")
    with pytest.raises(SystemExit, match="numeric_guard"):
        main(["verify", str(claims), "--policy-file", str(bad)])


@pytest.mark.parametrize(
    "content,message",
    [
        (b'{"claim": "a", "source": "a"}\n\xff\xfe\n', ":2: not valid UTF-8"),
        (b'{"claim": 5, "source": "a"}\n', ":1: 'claim' must be a string"),
        (b'{"claim": "a", "source": 5}\n', ":1: 'source' must be a string"),
        (b'{"claim": "a", "source_path": "missing.txt"}\n', ":1: source_path"),
        (b'[1, 2]\n', ":1: expected a JSON object"),
    ],
)
def test_f10_bad_records_are_located(tmp_path, content, message):
    path = tmp_path / "claims.jsonl"
    path.write_bytes(content)
    with pytest.raises(SystemExit, match=message):
        main(["verify", str(path), "--root", str(tmp_path)])


def test_f10_a_missing_input_file_is_reported(tmp_path):
    with pytest.raises(SystemExit, match="cannot read"):
        main(["verify", str(tmp_path / "absent.jsonl")])


@pytest.mark.parametrize("flag,value", [("--alpha", "2"), ("--delta", "nan"), ("--compare", "x")])
def test_f10_bad_calibration_levels_are_usage_errors(tmp_path, flag, value):
    path = _jsonl(tmp_path / "l.jsonl", [{"score": 0.9, "faithful": True}])
    with pytest.raises(SystemExit) as caught:
        main(["calibrate", str(path), flag, value])
    assert caught.value.code == 2


def _labelled(path, faithful=5, unfaithful=95):
    rows = [{"score": 0.9, "faithful": True, "group": "f{}".format(i)} for i in range(faithful)]
    rows += [
        {"score": 0.2, "faithful": False, "group": "u{}".format(i)} for i in range(unfaithful)
    ]
    return _jsonl(path, rows)


def test_f10_partial_success_fails_and_records_each_status(tmp_path, capsys):
    labelled = _labelled(tmp_path / "l.jsonl")
    report_path = tmp_path / "report.json"
    assert main(["calibrate", str(labelled), "-o", str(report_path)]) == 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == {"risk": "ok", "coverage": "failed"}
    assert "coverage" in report["errors"]
    assert report["risk"]["threshold"] == 0.9
    assert "coverage calibration failed" in capsys.readouterr().err


def test_f10_stdout_stays_json_when_it_is_the_output(tmp_path, capsys):
    labelled = _labelled(tmp_path / "l.jsonl", faithful=100, unfaithful=0)
    assert main(["calibrate", str(labelled), "-o", "-"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == {"risk": "ok", "coverage": "ok"}
    assert "Risk-controlled threshold" in captured.err
    claims = _jsonl(tmp_path / "c.jsonl", [{"claim": "We depend", "source": SOURCE}])
    assert main(["verify", str(claims)]) == 0
    captured = capsys.readouterr()
    assert [json.loads(line)["gtrex"]["grounded"] for line in captured.out.splitlines()] == [True]


def _cli(*args):
    # Pin the subprocess to the package under test (source tree or installed).
    import gtrex

    package = str(Path(gtrex.__file__).resolve().parents[1])
    bootstrap = (
        "import sys,runpy; sys.path.insert(0,{!r}); "
        "runpy.run_module('gtrex.cli',run_name='__main__')".format(package)
    )
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-c", bootstrap, *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )


def test_f10_stdout_jsonl_is_utf8_whatever_the_console_encoding(tmp_path):
    """Without -X utf8, a Windows pipe would get the ANSI code page."""
    import gtrex

    claim = LEFT_QUOTE + "Company" + RIGHT_QUOTE + " owns 1" + FRACTION_SLASH + "4 of " + chr(0x4E2D)
    claims = _jsonl(tmp_path / "c.jsonl", [{"claim": claim, "source": claim}])
    package = str(Path(gtrex.__file__).resolve().parents[1])
    bootstrap = (
        "import sys,runpy; sys.path.insert(0,{!r}); "
        "runpy.run_module('gtrex.cli',run_name='__main__')".format(package)
    )
    env = {k: v for k, v in __import__("os").environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    run = subprocess.run(
        [sys.executable, "-X", "utf8=0", "-c", bootstrap, "verify", str(claims)],
        capture_output=True, env=env, timeout=60,
    )
    assert run.returncode == 0, run.stderr
    record = json.loads(run.stdout.decode("utf-8"))
    assert record["claim"] == claim and record["gtrex"]["grounded"]


def test_f10_errors_never_print_a_traceback(tmp_path):
    bad_utf8 = tmp_path / "bad.jsonl"
    bad_utf8.write_bytes(b"\xff\n")
    claims = _jsonl(tmp_path / "c.jsonl", [{"claim": "a", "source": "a"}])
    runs = [
        _cli("verify", bad_utf8),
        _cli("verify", tmp_path / "absent.jsonl"),
        _cli("verify", claims, "--accept-through", "nowhere"),
        _cli("repair", claims, "--threshold", "2"),
    ]
    for run in runs:
        assert run.returncode != 0, run.stdout
        assert "Traceback" not in run.stderr, run.stderr
        assert run.stderr.strip()


REPAIR_CLAIMS = [
    {"id": "a", "claim": "We depend on a limited number of suppliers", "source": SOURCE},
    {"id": "b", "claim": "the operating loss was ($10.0 million) for that year",
     "source": SOURCE},
]


def test_f10_repair_consumes_a_bound_calibration(tmp_path):
    labelled = _labelled(tmp_path / "l.jsonl", faithful=100, unfaithful=0)
    report_path = tmp_path / "cal.json"
    assert main(["calibrate", str(labelled), "-o", str(report_path)]) == 0
    claims = _jsonl(tmp_path / "c.jsonl", REPAIR_CLAIMS)
    manifest_path = tmp_path / "manifest.json"
    assert main(
        ["repair", str(claims), "-o", str(tmp_path / "out.jsonl"),
         "--calibration", str(report_path), "--manifest", str(manifest_path)]
    ) == 0
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert manifest["policy"]["repair_threshold"] == report["risk"]["threshold"]
    assert manifest["calibration"]["data_sha256"] == report["risk"]["data_sha256"]
    assert (
        manifest["calibration"]["binding"]["pre_threshold_fingerprint"]
        == manifest["policy_identities"]["pre_threshold_fingerprint"]
    )


def test_f10_repair_refuses_a_calibration_for_another_policy(tmp_path):
    labelled = _labelled(tmp_path / "l.jsonl", faithful=100, unfaithful=0)
    report_path = tmp_path / "cal.json"
    assert main(["calibrate", str(labelled), "-o", str(report_path), "--policy", "strict"]) == 0
    claims = _jsonl(tmp_path / "c.jsonl", REPAIR_CLAIMS)
    with pytest.raises(SystemExit, match="pre-threshold"):
        main(["repair", str(claims), "--calibration", str(report_path)])
    with pytest.raises(SystemExit, match="not both"):
        main(["repair", str(claims), "--calibration", str(report_path), "--threshold", "0.9"])


def test_f10_repair_refuses_a_0_1_0a1_calibration(tmp_path):
    claims = _jsonl(tmp_path / "c.jsonl", REPAIR_CLAIMS)
    legacy = FIXTURES / "gtrex-0.1.0a1-calibration.json"
    with pytest.raises(SystemExit, match="not bound"):
        main(["repair", str(claims), "--calibration", str(legacy)])


def test_f10_salvage_and_repair_mode_flags(tmp_path):
    claims = _jsonl(tmp_path / "c.jsonl", [{"id": "s", "claim": SPLICED, "source": SOURCE}])
    out = tmp_path / "out.jsonl"
    assert main(["repair", str(claims), "-o", str(out), "--threshold", "0.65",
                 "--salvage", "longest_grounded"]) == 0
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["gtrex"]["action"] == "salvaged"
    assert main(["repair", str(claims), "-o", str(out), "--threshold", "0.65",
                 "--repair-mode", "annotate"]) == 0
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["claim"] == SPLICED


def test_f10_explain_shows_steps_and_identities(capsys):
    assert main(["explain", "--marker-pattern", "MARK"]) == 0
    out = capsys.readouterr().out
    assert "separate_markers/v1(pattern='MARK')" in out
    assert "nfkc/v2" in out
    assert "pre-threshold identity" in out
    assert "salvage_policy" in out


# -- F11: fragment accounting -------------------------------------------------

LONG = "We depend on a limited number of suppliers for key components"
# Not adjacent to LONG in SOURCE, so no tier -- not even the skeleton -- finds
# the two joined as one contiguous run.
FAR = "Revenue increased .5% over the prior year"


@pytest.mark.parametrize(
    "claim,fragments,statuses",
    [
        (LONG + " ... ... " + FAR, 2, ["found", "found"]),
        ("... " + LONG + " ...   ... " + FAR + " ...", 2, ["found", "found"]),
        (LONG + " ... but not now ... " + FAR, 3, ["found", "too_short", "found"]),
        (LONG + " " + ELLIPSIS + " but not now", 2, ["found", "too_short"]),
        (LONG + " .. invented words that the filing never contained at all", 2,
         ["found", "not_found"]),
    ],
)
def test_f11_every_fragment_with_content_counts(claim, fragments, statuses):
    certificate = verify(claim, SOURCE, Policy(require_contiguous=False))
    assert certificate.fragments == fragments
    assert list(certificate.fragment_statuses) == statuses
    assert certificate.grounded == all(status == "found" for status in statuses)
    assert certificate.as_dict()["fragment_statuses"] == statuses


def test_f11_a_short_fragment_is_explained():
    certificate = verify(LONG + " ... but not now", SOURCE)
    assert any("shorter than min_fragment_tokens=8" in note for note in certificate.notes)


def test_f11_a_literal_ellipsis_in_the_source_still_matches_contiguously():
    source = "Revenue rose " + ELLIPSIS + " then fell sharply in the fourth quarter."
    certificate = verify("Revenue rose ... then fell sharply", source)
    assert certificate.grounded and certificate.contiguous
    assert certificate.tier == "typography"
    assert certificate.span_text == "Revenue rose " + ELLIPSIS + " then fell sharply"


def test_schema_constant():
    assert SCHEMA_VERSION == "gtrex/policy/2"


# -- follow-ups from the pre-release review ------------------------------------


def _identity_transducer(prev):
    return prev


def test_review_a_borrowed_transform_name_is_refused():
    """Reusing a registered op for other code must not borrow its fingerprint."""
    fake = Transform("casefold", 1, _identity_transducer)
    assert fake != casefold
    with pytest.raises(TypeError, match="not a registered transform"):
        Policy(ladder_name="custom", ladder=_one_tier(fake))
    import pickle

    with pytest.raises(TypeError, match="not a registered transform"):
        pickle.dumps(fake)


def test_review_equal_policies_hash_equally():
    one, other = Policy(upstream={"run": 1}), Policy(upstream={"run": 1.0})
    assert (one == other) == (hash(one) == hash(other)) == (one.fingerprint == other.fingerprint)
    assert len({Policy(), Policy(), DEFAULT}) == 1


@pytest.mark.parametrize(
    "text,keys",
    [
        ("1" + HALF + "%", {"1" + HALF}),
        ("10" + chr(0xB2), {"10", chr(0xB2)}),
        ("fiscal 2023" + chr(0xB9), {"2023", chr(0xB9)}),
        (FULLWIDTH_ONE + FULLWIDTH_TWO + ",000", {"12000"}),
        (chr(0x661) + chr(0x660) + chr(0x660), {"100"}),
        (HALF, {HALF}),
    ],
)
def test_review_numeric_keys_read_fractions_superscripts_and_other_digits(text, keys):
    assert numeric_keys(text) == keys


def test_review_a_fraction_cannot_be_repaired_into_a_whole_number():
    source = "Revenue increased 1% over the prior fiscal year, driven by pricing."
    claim = "Revenue increased 1" + HALF + "% over the prior fiscal year, driven by pricing"
    result = repair(claim, source, LEGACY)
    assert not result.accepted and result.stage == "numeric_guard"
    # A footnote marker on the span is a separate figure, not a changed year.
    footnoted = "Revenue in fiscal 2023" + chr(0xB9) + " rose on higher unit volumes."
    assert repair("revenue in fiscal 2023 rose on higher unit volume", footnoted, LEGACY).accepted


def test_review_compatibility_symbols_do_not_fuse_into_one_figure():
    square_mm, day_two = chr(0x339F), chr(0x33E1)
    projected = nfkc(_identity(square_mm + day_two)).text
    assert projected == square_mm + day_two
    assert not verify("mm22" + chr(0x65E5), square_mm + day_two).grounded


def test_review_a_legacy_calibration_can_be_saved_and_reloaded():
    report = json.loads((FIXTURES / "gtrex-0.1.0a1-calibration.json").read_text(encoding="utf-8"))
    legacy = Calibration.from_dict(report["risk"])
    again = Calibration.from_dict(json.loads(json.dumps(legacy.as_dict())))
    assert again.as_dict() == legacy.as_dict()
    assert again.guarantee_status == "uncertified" and not again.bound
    forged = dict(legacy.as_dict(), guarantee_status="conditional")
    with pytest.raises(ValueError, match="legacy"):
        Calibration.from_dict(forged)


@pytest.mark.parametrize(
    "field,value",
    [("notes", "hello"), ("alpha", "abc"), ("alpha", 2.0), ("n", -5), ("n", True),
     ("delta", math.nan), ("threshold", 10**400)],
)
def test_review_loaded_calibrations_are_type_checked(field, value):
    document = calibrate_risk(_faithful(100), policy=DEFAULT).as_dict()
    document[field] = value
    with pytest.raises((TypeError, ValueError)):
        Calibration.from_dict(document)


def test_review_polarity_tokens_must_be_a_list_when_loaded():
    document = Policy().as_dict()
    document["polarity_tokens"] = {"not": 1}
    with pytest.raises(TypeError, match="polarity_tokens"):
        Policy.from_dict(document)
    with pytest.raises(TypeError, match="polarity_tokens"):
        Policy(polarity_tokens={"not": 1})


def test_review_explain_does_not_call_an_empty_vocabulary_the_default(tmp_path, capsys):
    policy_file = tmp_path / "p.json"
    policy_file.write_text(Policy(polarity_tokens=()).to_json(), encoding="utf-8")
    assert main(["explain", "--policy-file", str(policy_file)]) == 0
    out = capsys.readouterr().out
    assert "0 watched words" in out and "English default" not in out


def test_review_surrogates_and_huge_scores_are_input_errors(tmp_path):
    claims = tmp_path / "c.jsonl"
    escape = chr(92) + "ud800"  # a JSON escape for a lone surrogate
    claims.write_text('{"claim": "a", "source": "x' + escape + '"}' + chr(10), encoding="utf-8")
    with pytest.raises(SystemExit, match=":1: contains an unpaired surrogate"):
        main(["verify", str(claims)])
    labelled = tmp_path / "l.jsonl"
    labelled.write_text('{"score": ' + "9" * 400 + ', "faithful": true}\n', encoding="utf-8")
    with pytest.raises(SystemExit, match=":1: 'score' must be a number"):
        main(["calibrate", str(labelled)])
    for run in (_cli("verify", claims), _cli("calibrate", labelled)):
        assert run.returncode == 1 and "Traceback" not in run.stderr
    with pytest.raises(ValueError):
        LabelledRepair(10**400, True)
    with pytest.raises(ValueError):
        Policy(repair_threshold=10**400)
