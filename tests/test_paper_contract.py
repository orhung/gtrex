"""Ten statements the paper makes about the tool, one test each.

Each test is named after its statement and uses a few invented sentences, so
a failure says which sentence of the paper the package no longer matches.
The replay lock (``test_replay_1_1_0.py``) pins outcomes case by case; these
tests pin the rules behind them.
"""

import dataclasses
import hashlib
import json
import platform
import unicodedata
import warnings

import pytest

import gtrex
from gtrex import (
    DEFAULT,
    STRICT,
    CalibrationError,
    LabelledRepair,
    Manifest,
    Policy,
    Repairer,
    Verifier,
    audit_evidence_csv,
    calibrate_risk,
    profile_certificates,
    verify,
)
from gtrex.cli import main
from gtrex.verify import VERDICTS

LAMPS = "The Lamp was lit. the lamp was lit. the lamp was lit."
LICENCE = (
    "The parish granted a non-exclusive licence for the upper slipway in 1840 "
    "and did not renew it."
)
KILN = "The kiln deficit was (10.0 kilograms) at the spring count."


def _repair(claim, source, policy=DEFAULT):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return Repairer(source, policy).repair(claim)


def test_verify_returns_the_first_occurrence_at_the_tightest_tier():
    # The second sentence is the first character-exact occurrence; the first
    # sentence matches only after case folding, a looser tier.
    exact = verify("the lamp was lit.", LAMPS)
    assert (exact.tier, exact.start, exact.end) == ("exact", 18, 35)
    assert LAMPS[exact.start:exact.end] == exact.span_text == "the lamp was lit."
    # With no exact occurrence the tightest tier that matches decides, and
    # within that tier the first occurrence.
    wide = verify("the  lamp was lit.", LAMPS)
    assert (wide.tier, wide.start) == ("whitespace", 18)
    upper = verify("THE LAMP WAS LIT.", LAMPS)
    assert (upper.tier, upper.start, upper.end) == ("case", 0, 17)
    # An occurrence that would cut a word is not one: the search goes on to
    # the first occurrence that stands on its own.
    later = verify("net", "The nettles grew over the net shed.")
    assert (later.verdict, later.tier, later.start, later.end) == ("grounded", "exact", 26, 29)


def test_verify_at_needs_exactly_the_supplied_offsets():
    verifier = Verifier(LAMPS)
    claim = "the lamp was lit."
    for start, end in ((18, 35), (36, 53)):
        bound = verifier.verify_at(claim, start, end)
        assert bound.grounded and bound.scope == "span"
        assert (bound.start, bound.end, bound.requested_span) == (start, end, (start, end))
        assert bound.found_elsewhere is None  # reported only for `unlocated`
    # One character too wide, or shifted by one: not grounded at that span,
    # although the same words stand elsewhere in the source.
    for start, end in ((18, 36), (17, 35), (19, 36)):
        missed = verifier.verify_at(claim, start, end)
        assert missed.verdict == "unlocated" and not missed.grounded
        assert missed.found_elsewhere is True
    absent = verifier.verify_at("the lamp was dark.", 18, 35)
    assert absent.verdict == "unlocated" and absent.found_elsewhere is False
    nothing = verifier.verify_at("...", 18, 35)
    assert nothing.verdict == "degenerate" and nothing.found_elsewhere is None
    # A loose match at the span is not `unlocated` either.
    loose = verifier.verify_at("the lamp, was lit", 18, 34)
    assert (loose.verdict, loose.start, loose.end) == ("grounded_loose", 18, 34)
    assert loose.found_elsewhere is None


def test_strict_has_three_tiers_cuts_at_exact_and_does_not_repair():
    ladder = STRICT.resolved_ladder()
    assert ladder.names() == ("exact", "whitespace", "typography")
    assert ladder.names()[STRICT.acceptance_index()] == "exact"
    assert STRICT.repair_mode == "off"
    # STRICT has no case tier, so a match that needs case folding is not found.
    case_only = verify("THE LAMP WAS LIT.", LAMPS, STRICT)
    assert (case_only.verdict, case_only.tier, case_only.grounded) == ("unlocated", None, False)
    # A match below the cut is reported, and it is not grounded.
    spaced = verify("the  lamp was lit.", LAMPS, STRICT)
    assert (spaced.verdict, spaced.tier, spaced.grounded) == (
        "grounded_loose", "whitespace", False
    )
    assert _repair("THE LAMP WAS LIT.", LAMPS, STRICT).action == "rejected"


def test_there_are_five_verdicts():
    assert VERDICTS == ("grounded", "grounded_loose", "stitched", "unlocated", "degenerate")
    source = (
        "The lens is turned by a brass clockwork that is wound each evening. "
        "Spare wicks are stored in the dry cupboard under the stairs."
    )
    claims = {
        "grounded": "The lens is turned by a brass clockwork",
        "grounded_loose": "The lens is turned, by a brass clockwork",
        "stitched": (
            "The lens is turned by a brass clockwork ... Spare wicks are stored in "
            "the dry cupboard"
        ),
        "unlocated": "Seven swans crossed the frozen lake at dawn.",
        "degenerate": "?!",
    }
    assert set(claims) == set(VERDICTS)
    for verdict, claim in claims.items():
        certificate = verify(claim, source)
        assert certificate.verdict == verdict
        assert certificate.grounded == (verdict == "grounded")


def test_the_four_guards_run_in_the_order_numeric_polarity_span_boundary():
    # One claim that every guard objects to: a changed year, a dropped "not",
    # too little of the claim aligned, and a span that starts inside
    # "non-exclusive".  Each refusal names the first guard that objects, so
    # switching the guards off one by one walks through the order.
    claim = (
        "exclusive licence for the upper slipway in 1850 and did renew it "
        "after the great autumn flood"
    )
    policy = dataclasses.replace(DEFAULT, repair_threshold=0.3)
    steps = (
        ("numeric_guard", {"numeric_guard": False}),
        ("polarity_guard", {"polarity_guard": False}),
        ("span_guard", {"min_repair_coverage": 0.0, "max_source_expansion": 1e9}),
        ("boundary_guard", {"match_boundaries": False}),
    )
    for expected_stage, switch_off in steps:
        refused = _repair(claim, LICENCE, policy)
        assert (refused.action, refused.stage) == ("rejected", expected_stage)
        assert refused.text is None and refused.alignment is not None
        policy = dataclasses.replace(policy, **switch_off)
    assert _repair(claim, LICENCE, policy).action == "substituted"


def test_a_repair_keeps_both_wordings_with_a_certificate_for_each():
    claim = "The parish granted a non-exclusive licence for the slipway in 1840."
    repaired = _repair(claim, LICENCE)
    assert (repaired.action, repaired.stage) == ("substituted", "alignment")
    # The model's wording and its certificate ...
    assert repaired.original == claim
    assert repaired.before.claim == claim and not repaired.before.grounded
    # ... beside the source's characters and theirs.
    assert repaired.text == repaired.alignment.text
    assert repaired.text == LICENCE[repaired.alignment.start:repaired.alignment.end]
    assert repaired.after.claim == repaired.text
    assert (repaired.after.verdict, repaired.after.tier) == ("grounded", "exact")
    assert repaired.after.span_text == repaired.text
    record = repaired.as_dict()
    assert record["claim_original"] == claim
    assert record["before"]["verdict"] == "unlocated"
    assert record["after"]["verdict"] == "grounded"
    assert record["threshold"] == 0.65 and record["threshold_source"] == "default"
    json.dumps(record)


def test_certificate_and_manifest_record_what_the_paper_lists():
    accent = unicodedata.lookup("LATIN SMALL LETTER E WITH ACUTE")
    source = "At the caf" + accent + ": plum jam | 14 jars | shelf B"
    policy = dataclasses.replace(DEFAULT, marker_pattern=r"\|")
    certificate = verify("plum jam 14 jars", source, policy)
    record = certificate.as_dict()
    # Verdict, tier, declared soundness, certified span, source and policy.
    assert (record["verdict"], record["tier"], record["tier_sound"]) == (
        "grounded", "whitespace", True
    )
    # Offsets are zero-based code points, half-open; the accent counts once.
    assert (record["start"], record["end"]) == (13, 31)
    # span_text keeps the source's characters, the removed marker included.
    assert record["span_text"] == source[13:31] == "plum jam | 14 jars"
    assert record["source_sha256"] == hashlib.sha256(source.encode("utf-8")).hexdigest()
    assert record["policy_fingerprint"] == policy.fingerprint
    assert set(record) == {
        "verdict", "tier", "tier_sound", "grounded", "start", "end", "span_text",
        "contiguous", "had_ellipsis", "fragments", "fragments_found",
        "fragment_statuses", "scope", "requested_span", "found_elsewhere",
        "policy_fingerprint", "source_sha256", "notes",
    }
    json.dumps(record)
    # A character outside the Basic Multilingual Plane counts once as well:
    # code points, not UTF-16 code units.
    astral = unicodedata.lookup("FISHING POLE AND FISH") + " red lamp"
    for located in (verify("red lamp", astral), gtrex.verify_at("red lamp", astral, 2, 10)):
        assert (located.verdict, located.start, located.end) == ("grounded", 2, 10)
        assert astral[located.start:located.end] == located.span_text == "red lamp"

    manifest = Manifest(
        policy=policy, profile=profile_certificates([certificate], policy)
    ).as_dict()
    assert manifest["schema"] == "gtrex/manifest/1"
    # The tool, Python and Unicode versions, ...
    assert manifest["tool"]["name"] == "gtrex"
    assert manifest["tool"]["version"] == gtrex.__version__
    assert manifest["tool"]["verifier_revision"] == gtrex.VERIFIER_REVISION
    assert manifest["tool"]["python"] == platform.python_version()
    assert manifest["tool"]["unicode_version"] == unicodedata.unidata_version
    # ... the full policy, ...
    assert manifest["policy"] == policy.as_dict()
    assert manifest["policy_fingerprint"] == policy.fingerprint
    # ... and the ladder profile: counts by tightest tier.
    assert manifest["profile"]["by_tier"] == {"whitespace": 1}
    assert manifest["profile"]["total"] == 1


def test_audit_export_counts_placeholders_as_missing_evidence(tmp_path, capsys):
    export = tmp_path / "answers.csv"
    export.write_bytes(
        b"id,Q1_value,Q1_value_evidence\n"
        b"r1,nine,The ledger lists nine moorings\n"
        b"r2,two,N/A\n"
        b"r3,four,[]\n"
        b"r4,,\n"
    )
    report = audit_evidence_csv(export)
    # Every populated answer is checked; `N/A` and `[]` are not evidence.
    assert report["populated_answer_cells"] == 3
    assert report["answer_cells_with_evidence"] == 1
    assert report["answer_cells_missing_evidence"] == 2
    assert report["complete"] is False
    assert main(["audit-export", str(export)]) == 1
    assert json.loads(capsys.readouterr().out)["answer_cells_missing_evidence"] == 2


def test_calibrate_refuses_examples_that_share_a_group_by_default(tmp_path, capsys):
    rows = [
        {"score": 0.70 + 0.004 * index, "faithful": True, "group": "doc-{}".format(index // 2)}
        for index in range(60)
    ]
    examples = [LabelledRepair(**row) for row in rows]
    with pytest.raises(CalibrationError, match="more than one example"):
        calibrate_risk(examples, policy=DEFAULT)
    # Asked to go on, it does, and records that the result is not certified.
    allowed = calibrate_risk(examples, policy=DEFAULT, allow_repeated_groups=True)
    assert allowed.guarantee_status == "uncertified"
    # One example per group is certified.
    alone = [LabelledRepair(row["score"], True, "doc-{}".format(i)) for i, row in enumerate(rows)]
    assert calibrate_risk(alone, policy=DEFAULT).guarantee_status == "conditional"

    labelled = tmp_path / "labelled.jsonl"
    labelled.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert main(["calibrate", str(labelled), "--method", "risk"]) == 1
    assert "more than one example" in capsys.readouterr().err


def test_a_skeleton_only_claim_is_never_normalized_without_the_guards():
    # "(10.0 kilograms)" and "100 kilograms" share one alphanumeric skeleton.
    collision = "The kiln deficit was 100 kilograms at the spring count."
    harmless = "The kiln deficit was (10.0 kilograms), at the spring count"
    accepting = Policy(accept_through="skeleton", allow_unsound=True)
    for policy in (DEFAULT, accepting):
        for claim in (collision, harmless):
            before = verify(claim, KILN, policy)
            assert (before.tier, before.tier_sound) == ("skeleton", False)
            assert before.grounded == (policy is accepting)
        # A match at the unsound tier is a near miss: it goes through the
        # threshold and the guards, and the numeric guard refuses the collision.
        refused = _repair(collision, KILN, policy)
        assert (refused.action, refused.stage, refused.text) == (
            "rejected", "numeric_guard", None
        )
        passed = _repair(harmless, KILN, policy)
        assert (passed.action, passed.stage) == ("substituted", "alignment")
        assert passed.alignment is not None and passed.alignment.score >= 0.65
    # At a sound tier the source's characters are stored without the guards.
    sound = _repair("the kiln deficit was (10.0 KILOGRAMS)", KILN)
    assert (sound.action, sound.stage, sound.alignment) == ("normalized", "verify", None)
