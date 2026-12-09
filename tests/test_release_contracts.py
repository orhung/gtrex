"""Release contracts: cases for defects found in review of the early releases.

Fxx identifiers number those defects. Parameterized cases are not
independent defects.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import gtrex
from gtrex import (
    AlignmentParams, CalibrationError, LabelledRepair, Ladder, Manifest,
    Policy, SourceIndex, Tier, calibrate_coverage, calibrate_risk,
    numeric_keys, profile_certificates, repair, sensitivity, verify,
)
from gtrex.normalize import casefold


def test_f01_partial_fraction_expansion_is_not_grounded():
    assert not verify("Ownership: 1", "Ownership: \u00bc").grounded


def test_f01_whole_fraction_equivalence_remains_supported():
    c = verify("Ownership: 1\u20444", "Ownership: \u00bc")
    assert c.grounded
    assert c.span_text == "Ownership: \u00bc"


def test_f01_complete_ligature_equivalence_remains_supported():
    assert verify("Profit: fine", "Profit: \ufb01ne").grounded


@pytest.mark.parametrize("claim,source", [
    ("Profit: f", "Profit: \ufb01ne"),
    ("ine", "\ufb01ne"),
    ("Value: s", "Value: \u00df"),
])
def test_f01_other_partial_expansions_are_not_grounded(claim, source):
    assert not verify(claim, source).grounded


def test_f01_skip_invalid_first_occurrence_and_find_later_valid_one():
    source = "\u201cOwnership\u201d: \u00bc; \u201cOwnership\u201d: 1."
    c = verify('"Ownership": 1', source)
    assert c.grounded
    assert c.span_text == "\u201cOwnership\u201d: 1"
    assert c.start == source.index("\u201cOwnership\u201d", 1)
    assert source[c.start:c.end] == c.span_text


def test_f01_mixed_fraction_collision_is_not_grounded():
    assert not verify("The ratio was 11\u20442.", "The ratio was 1\u00bd.").grounded


@pytest.mark.parametrize("claim,source", [
    ("A B", "A\r\n B"),
    ('The "Company"', "The \u201cCompany\u201d"),
    ("Smith & Co", "Smith &amp; Co"),
    ("source words", "These are source words."),
])
def test_f01_existing_safe_matches_and_offsets_survive(claim, source):
    c = verify(claim, source)
    assert c.grounded
    assert source[c.start:c.end] == c.span_text


@pytest.mark.parametrize("mode", ["off", "annotate"])
@pytest.mark.parametrize("claim,source", [
    ("we depend on suppliers", "We depend on suppliers"),
    ("We  depend on suppliers", "We depend on suppliers"),
    ('The "Company" depends on suppliers', "The \u201cCompany\u201d depends on suppliers"),
])
def test_f02_nonmutating_modes_preserve_grounded_input(mode, claim, source):
    p = Policy(repair_mode=mode, repair_threshold=None if mode == "off" else 0.8)
    r = repair(claim, source, p)
    assert r.accepted
    assert r.text == claim
    assert r.as_dict()["changed"] is False
    assert r.before.claim == claim


def test_f02_annotate_does_not_replace_fragment_salvage():
    source = "We depend on a limited number of suppliers for key components."
    claim = source + " ... we never earned $999 billion."
    r = repair(claim, source, Policy(repair_mode="annotate", repair_threshold=1.0))
    # It may reject or return an annotation, but must never rewrite the input.
    assert r.text is None or r.text == claim


def test_f02_default_policy_does_not_salvage_a_fragment():
    source = "We depend on a limited number of suppliers for key components."
    claim = source + " ... we never earned $999 billion."
    r = repair(claim, source, Policy(repair_threshold=1.0))
    assert not r.accepted
    assert r.text is None


def test_f02_substitute_still_stores_source_characters():
    r = repair("we depend on suppliers", "We depend on suppliers", Policy(repair_threshold=0.8))
    assert r.text == "We depend on suppliers"
    assert r.before.claim == "we depend on suppliers"
    assert r.after.grounded


def test_f02_off_still_rejects_unlocated_claim():
    r = repair("Completely invented quotation", "We depend on suppliers", Policy(repair_mode="off"))
    assert not r.accepted
    assert r.text is None


def test_f02_annotation_exports_located_source_text():
    source = "The loss of any of these suppliers could materially and adversely affect our results."
    claim = "loss of these suppliers could materially affect our results"
    r = repair(claim, source, Policy(repair_mode="annotate", repair_threshold=0.6))
    assert r.action == "annotated"
    assert r.text == claim
    assert not r.before.grounded
    assert r.after is None or not r.after.grounded
    payload = json.loads(json.dumps(r.as_dict()))
    assert payload["alignment"]["text"] == source[r.alignment.start:r.alignment.end]


def custom_policy(fold=False, name="custom"):
    steps = (casefold,) if fold else ()
    return Policy(ladder_name=name, ladder=Ladder((Tier("exact", steps, True, "same rationale"),)))


def test_f03_fingerprint_identifies_registered_builtin_transforms():
    a, b = custom_policy(), custom_policy(True)
    assert not verify("acme", "ACME", a).grounded
    assert verify("acme", "ACME", b).grounded
    assert a.fingerprint != b.fingerprint


def test_f03_registered_custom_policy_json_roundtrip():
    original = custom_policy(True)
    restored = Policy.from_dict(json.loads(original.to_json()))
    assert restored.fingerprint == original.fingerprint
    assert restored.resolved_ladder().names() == original.resolved_ladder().names()
    assert verify("acme", "ACME", restored).grounded


def test_f03_custom_ladder_must_not_silently_become_default():
    # A deliberate rejection of a contradictory name/description is also safe.
    try:
        original = custom_policy(True, name="default")
        restored = Policy.from_dict(original.as_dict())
    except ValueError:
        return
    assert restored.fingerprint == original.fingerprint
    assert restored.resolved_ladder().names() == original.resolved_ladder().names()


def test_f03_external_nested_provenance_mutation_does_not_change_policy():
    provenance = {"model": {"id": "first", "tags": ["a"]}}
    p = Policy(upstream=provenance)
    fingerprint, hashed = p.fingerprint, hash(p)
    provenance["model"]["id"] = "second"
    provenance["model"]["tags"].append("b")
    assert p.fingerprint == fingerprint
    assert hash(p) == hashed


def test_f03_policy_nested_provenance_is_read_only():
    p = Policy(upstream={"model": {"id": "first"}})
    with pytest.raises(TypeError):
        p.upstream["model"]["id"] = "second"


def test_f03_exported_provenance_is_detached_from_policy():
    p = Policy(upstream={"model": {"id": "first"}})
    before = p.fingerprint
    exported = p.as_dict()
    exported["upstream"]["model"]["id"] = "second"
    assert p.fingerprint == before


def test_f03_builtin_policy_still_roundtrips():
    p = Policy(marker_pattern=r"\[\[M\]\]", repair_threshold=0.82)
    assert Policy.from_dict(json.loads(p.to_json())).fingerprint == p.fingerprint


STITCH_SOURCE = (
    "We depend on a limited number of suppliers for key components. "
    "The loss of these suppliers could materially harm our results of operations."
)
STITCH_CLAIM = (
    "We depend on a limited number of suppliers ... "
    "could materially harm our results of operations."
)


@pytest.mark.parametrize("contiguous", [False, True])
def test_f04_sensitivity_equals_certificate_acceptance(contiguous):
    p = Policy(require_contiguous=contiguous)
    claims = [STITCH_CLAIM, "We depend on a limited number of suppliers", "absent quotation"]
    expected = sum(verify(c, STITCH_SOURCE, p).grounded for c in claims) / len(claims)
    result = sensitivity([(STITCH_SOURCE, claims)], {"p": p})["p"]
    assert result["grounded_rate"] == pytest.approx(expected)


def test_f04_manifest_headline_counts_accepted_stitched_claim():
    p = Policy(require_contiguous=False)
    c = verify(STITCH_CLAIM, STITCH_SOURCE, p)
    assert c.grounded
    profile = profile_certificates([c], p)
    match = re.search(r"(\d+(?:\.\d+)?)%", Manifest(policy=p, profile=profile).headline())
    assert match is not None and float(match.group(1)) == 100.0
    assert profile.counts["stitched"] == 1


def test_f04_profiles_refuse_certificates_from_another_policy():
    p = Policy()
    c = verify("source", "source", Policy(accept_through="exact"))
    with pytest.raises(ValueError):
        profile_certificates([c], p)


def direction_alignment():
    source = "Revenue increased steadily throughout the current fiscal year."
    claim = "Revenue decreased steadily throughout the current fiscal year."
    return source, claim, SourceIndex(source).best_span(claim)


@pytest.mark.parametrize("field", ["score", "coverage", "alignment_score"])
def test_f05_alignment_json_preserves_float_precision(field):
    _, _, alignment = direction_alignment()
    payload = json.loads(json.dumps(alignment.as_dict()))
    assert payload[field] == getattr(alignment, field)


def test_f05_export_reload_and_raw_score_accept_identically_at_boundary():
    _, _, alignment = direction_alignment()
    raw, exported = alignment.score, alignment.as_dict()["score"]
    thresholds = [raw, math.nextafter(raw, -math.inf), math.nextafter(raw, math.inf)]
    assert [raw >= t for t in thresholds] == [exported >= t for t in thresholds]


def test_f05_serialized_calibration_does_not_exclude_what_raw_deployment_accepts():
    _, _, alignment = direction_alignment()
    examples = [LabelledRepair(alignment.as_dict()["score"], False, str(i)) for i in range(100)]
    try:
        cal = calibrate_risk(examples)
    except CalibrationError:
        return  # Refusing to certify this all-unfaithful population is safe.
    assert bool(cal.empirical["acceptance_rate"]) == (alignment.score >= cal.threshold)


@pytest.mark.parametrize("score", [0.0, 0.9, 1.0])
def test_f06_default_calibration_can_accept_certifiable_faithful_ties(score):
    examples = [LabelledRepair(score, True, str(i)) for i in range(100)]
    cal = calibrate_risk(examples)
    assert cal.threshold <= score
    assert cal.empirical["acceptance_rate"] == 1.0


def test_f06_explicit_grid_does_not_certify_all_bad_tie():
    examples = [LabelledRepair(0.9, False, str(i)) for i in range(100)]
    with pytest.raises(CalibrationError):
        calibrate_risk(examples, grid=[0.9])


@pytest.mark.parametrize("score", [math.nan, math.inf, -math.inf, -0.1, 1.1, True, "0.9"])
def test_f07_coverage_rejects_invalid_scores(score):
    with pytest.raises((TypeError, ValueError)):
        calibrate_coverage([score] * 20)


@pytest.mark.parametrize("candidate", [math.nan, math.inf, -0.1, 1.1, True])
def test_f07_risk_rejects_invalid_grid_values(candidate):
    examples = [LabelledRepair(0.9, True, str(i)) for i in range(100)]
    with pytest.raises((TypeError, ValueError)):
        calibrate_risk(examples, grid=[candidate])


def test_f07_repeated_group_override_survives_serialization():
    examples = [LabelledRepair(0.9, True, "same-doc") for _ in range(100)]
    cal = calibrate_risk(examples, allow_repeated_groups=True)
    payload = json.loads(json.dumps(cal.as_dict()))
    # Proposed output-schema fields: see F07 before adapting their names.
    assert payload["assumptions"]["repeated_groups_present"] is True
    assert payload["assumptions"]["allow_repeated_groups"] is True
    assert payload["guarantee_status"] == "uncertified"


def test_f07_repeated_groups_still_rejected_by_default():
    examples = [LabelledRepair(0.9, True, "same-doc") for _ in range(100)]
    with pytest.raises(CalibrationError):
        calibrate_risk(examples)


def test_f07_valid_coverage_quantile_still_works():
    c = calibrate_coverage([i / 100 for i in range(1, 100)], alpha=0.1)
    assert c.threshold == pytest.approx(0.10)


@pytest.mark.parametrize("kwargs", [
    {"seed_ngram": 0}, {"seed_ngram": -1}, {"seed_ngram": 1.5},
    {"max_regions": 0}, {"region_pad_tokens": -1},
    {"coverage_weight": -0.1}, {"coverage_weight": 1.1}, {"coverage_weight": math.nan},
    {"match_score": 0}, {"match_score": math.inf}, {"gap_open": math.nan},
])
def test_f08_alignment_parameters_reject_invalid_values(kwargs):
    with pytest.raises((TypeError, ValueError)):
        AlignmentParams(**kwargs)


@pytest.mark.parametrize("weight", [0.0, 0.65, 1.0])
def test_f08_valid_alignment_weights_survive(weight):
    p = AlignmentParams(coverage_weight=weight)
    a = SourceIndex("The company makes high quality components.", p).best_span("company makes high quality")
    assert a is not None
    assert 0.0 <= a.score <= 1.0


@pytest.mark.parametrize("left,right", [(".5", "0.5"), (".05", "0.05"), ("1,200", "1200"), ("88.50", "88.5")])
def test_f09_equal_numeric_values_have_equal_keys(left, right):
    assert numeric_keys(left) == numeric_keys(right)


@pytest.mark.parametrize("left,right", [(".5", "5"), (".05", "05"), ("10.0", "100")])
def test_f09_different_numeric_values_have_different_keys(left, right):
    assert numeric_keys(left) != numeric_keys(right)


def test_f09_numeric_guard_rejects_tenfold_leading_decimal_change():
    r = repair("Revenue increased .5% over the prior year", "Revenue increased 5% over the prior year.", Policy(repair_threshold=0.65))
    assert not r.accepted
    assert r.stage == "numeric_guard"


def cli(*args):
    env = dict(os.environ)
    package_parent = str(Path(gtrex.__file__).resolve().parents[1])
    env["PYTHONPATH"] = package_parent
    bootstrap = "import sys,runpy; sys.path.insert(0," + repr(package_parent) + "); runpy.run_module('gtrex.cli',run_name='__main__')"
    return subprocess.run([sys.executable, "-X", "utf8", "-c", bootstrap, *map(str, args)],
                          env=env, capture_output=True, text=True, encoding="utf-8", timeout=30)


def test_f10_cli_failed_calibration_returns_failure(tmp_path):
    path = tmp_path / "one.jsonl"
    path.write_text(json.dumps({"score": 0.9, "faithful": False}) + "\n", encoding="utf-8")
    run = cli("calibrate", path)
    assert run.returncode != 0
    assert "calibrat" in run.stderr.lower()
    assert "Traceback" not in run.stderr


def test_f10_cli_valid_calibration_returns_success(tmp_path):
    path = tmp_path / "many.jsonl"
    path.write_text("\n".join(json.dumps({"score": 0.9, "faithful": True, "group": str(i)}) for i in range(100)), encoding="utf-8")
    run = cli("calibrate", path)
    assert run.returncode == 0, run.stderr


def test_f10_cli_missing_claim_has_located_error_without_traceback(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"source":"hello","claim":"hello"}\n{"source":"hello"}\n', encoding="utf-8")
    run = cli("verify", path)
    assert run.returncode != 0
    assert "claim" in run.stderr.lower()
    assert "Traceback" not in run.stderr
    assert re.search(r"(?:line|record)\s*[#: ]?\s*2\b|:2(?::|\s)", run.stderr, re.I)


def test_f11_short_ellipsis_fragment_cannot_disappear_into_grounded_verdict():
    source = "We depend on a limited number of suppliers for key components."
    claim = source + " ... but not anymore"
    c = verify(claim, source, Policy(require_contiguous=False))
    assert not c.grounded
    assert c.fragments == 2
    assert c.fragments_found == 1


def test_f11_literal_ellipsis_still_matches_contiguously():
    c = verify("a b ... c", "a b ... c", Policy(ellipsis_policy="reject"))
    assert c.grounded
    assert c.contiguous
