import json

import pytest

from gtrex import (
    DEFAULT_REPAIR_THRESHOLD,
    LEGACY_REPAIR_THRESHOLD,
    DefaultThresholdWarning,
    Policy,
    Repairer,
    repair,
    repair_all,
)

SOURCE = (
    "We depend on a limited number of suppliers for key components, and the "
    "loss of any of these suppliers could materially and adversely affect our "
    "results of operations. Our “Advanced Materials” segment generated "
    "revenue of $88.5 million in fiscal 2023, an increase of 12% over the "
    "prior year. Operating loss was ($10.0 million) for the year."
)


def legacy(**overrides) -> Policy:
    """A policy at the 0.65 threshold the guards were designed against.

    It is set explicitly, so these tests pin behaviour at 0.65 whatever the default.
    """
    return Policy(repair_threshold=LEGACY_REPAIR_THRESHOLD, **overrides)


LEGACY = legacy()


def test_repair_without_a_threshold_uses_the_default_and_says_so():
    claim = "loss of these suppliers could materially affect our results"
    with pytest.warns(DefaultThresholdWarning, match="never calibrated"):
        repairer = Repairer(SOURCE)
    result, explicit = repairer.repair(claim), Repairer(SOURCE, LEGACY).repair(claim)
    assert (result.action, result.text) == (explicit.action, explicit.text)
    assert result.threshold == explicit.threshold == DEFAULT_REPAIR_THRESHOLD == 0.65
    assert result.threshold_source == "default" and explicit.threshold_source == "policy"
    assert result.as_dict()["threshold_source"] == "default"
    # Verification-only repair uses no threshold and records none.
    off = Repairer(SOURCE, Policy(repair_mode="off")).repair("invented text here")
    assert not off.accepted
    assert off.threshold is None and "threshold" not in off.as_dict()


def test_exact_quote_is_accepted_unchanged():
    result = repair("We depend on a limited number of suppliers", SOURCE, LEGACY)
    assert result.accepted
    assert result.action == "accepted"
    assert result.text == "We depend on a limited number of suppliers"
    assert result.stage == "verify"


def test_near_miss_is_rewritten_to_the_source_characters():
    """The cascade's defining behaviour: quote the document, not the model."""
    claim = 'Our "Advanced Materials" segment generated revenue of $88.5 million'
    result = repair(claim, SOURCE, LEGACY)
    assert result.accepted
    assert result.text is not None
    # The model typed straight quotes; the record must carry the curly ones.
    assert "“Advanced Materials”" in result.text
    assert result.text in SOURCE


def test_paraphrase_is_substituted_not_accepted_verbatim():
    claim = "loss of these suppliers could materially affect our results of operations"
    result = repair(claim, SOURCE, LEGACY)
    assert result.accepted
    assert result.action == "substituted"
    assert result.stage == "alignment"
    assert result.text in SOURCE
    assert result.text != claim
    assert result.certificate.grounded  # the substituted text verifies


def test_result_keeps_the_original_and_both_certificates():
    claim = "loss of these suppliers could materially affect our results of operations"
    result = repair(claim, SOURCE, LEGACY)
    document = result.as_dict()
    assert document["claim_original"] == claim
    assert document["before"]["grounded"] is False  # the claim as given
    assert document["after"]["grounded"] is True    # the text now carried
    assert json.dumps(document)


def test_a_fabricated_tail_is_not_accepted_by_cutting_it_off():
    """A verbatim prefix plus an invented continuation is not a quotation.

    The cascade has no clipping stage: the claim as given fails verification,
    and it is either rejected or, above threshold, replaced by the document's
    own text with the original kept -- never accepted as grounded.
    """
    source = " ".join("w{}".format(i) for i in range(90)) + "."
    claim = " ".join(["w{}".format(i) for i in range(64)] + ["invented", "tail", "words"])
    for threshold in (LEGACY_REPAIR_THRESHOLD, 0.99):
        result = repair(claim, source, Policy(repair_threshold=threshold))
        assert result.action != "accepted"
        assert result.before.grounded is False
        if result.accepted:
            assert result.action == "substituted"
            assert "invented" not in result.text
    assert not repair(claim, source, Policy(repair_threshold=0.99)).accepted


def test_fabrication_is_rejected():
    claim = "The Company expects to double its headcount during the next fiscal year."
    result = repair(claim, SOURCE, LEGACY)
    assert not result.accepted
    assert result.action == "rejected"
    assert result.text is None
    assert result.after is None


def test_spliced_quote_is_salvaged_to_its_longest_genuine_clause():
    """Salvage is opt-in since 0.1.0a2; opted in, it behaves as before."""
    claim = (
        "We depend on a limited number of suppliers for key components ... "
        "an increase of 12% over the prior year."
    )
    result = repair(claim, SOURCE, legacy(salvage_policy="longest_grounded"))
    assert result.accepted
    assert result.action == "salvaged"
    assert result.stage == "fragment_salvage"
    assert result.text in SOURCE
    assert "..." not in result.text
    # The longer of the two genuine clauses is kept.
    assert result.text.startswith("We depend on a limited number")
    # The original, and what was dropped, stay on the record.
    assert result.before.claim == claim
    assert result.salvage is not None
    assert result.salvage.discarded == ("an increase of 12% over the prior year.",)
    assert result.after is not None and result.after.grounded


def test_threshold_controls_how_much_paraphrase_survives():
    claim = "loss of these suppliers could materially affect our results"
    lenient = repair(claim, SOURCE, Policy(repair_threshold=0.4))
    strict = repair(claim, SOURCE, Policy(repair_threshold=0.99))
    assert lenient.accepted
    assert not strict.accepted
    assert strict.alignment is not None  # the span was found, just not trusted


def test_repair_mode_off_verifies_only():
    claim = "loss of these suppliers could materially affect our results"
    result = repair(claim, SOURCE, Policy(repair_mode="off"))
    assert not result.accepted
    assert result.stage == "verify"


def test_repair_mode_annotate_keeps_the_model_text():
    claim = "loss of these suppliers could materially affect our results"
    result = repair(claim, SOURCE, legacy(repair_mode="annotate"))
    assert result.accepted
    assert result.action == "annotated"
    assert result.text == claim  # unchanged
    assert result.alignment is not None
    assert SOURCE[result.alignment.start : result.alignment.end] == result.alignment.text


def test_repair_never_invents_text_outside_the_source():
    claims = [
        "We depend on a limited number of suppliers",
        'Our "Advanced Materials" segment generated revenue of $88.5 million',
        "loss of these suppliers could materially affect our results",
        "Operating loss was $10.0 million for the year",
    ]
    for result in repair_all(claims, SOURCE, LEGACY):
        if result.accepted and result.action != "annotated":
            assert result.text in SOURCE, result.text


def test_repairer_reports_the_deciding_stage():
    repairer = Repairer(SOURCE, LEGACY)
    stages = {
        repairer.repair("We depend on a limited number of suppliers").stage,
        repairer.repair("loss of these suppliers could materially affect").stage,
    }
    assert stages == {"verify", "alignment"}


def test_as_dict_is_serializable():
    result = repair("loss of these suppliers could materially affect our results", SOURCE, LEGACY)
    payload = json.dumps(result.as_dict())
    assert "claim_original" in payload and "before" in payload and "alignment" in payload


# -- numeric guard --------------------------------------------------------


def test_changed_figure_is_refused_not_rewritten():
    """The defect this guard exists for.

    'Operating loss was $100 million' aligns to '($10.0 million)' at ~0.75,
    comfortably above a 0.65 threshold. Substituting would hand downstream a
    record that is verbatim source text and still contradicts the model --
    wrong by an order of magnitude and wrong in sign.
    """
    result = repair("Operating loss was $100 million", SOURCE, LEGACY)
    assert not result.accepted
    assert result.action == "rejected"
    assert result.stage == "numeric_guard"
    assert result.alignment is not None
    assert result.alignment.score > 0.65  # it would have passed on score alone


def test_numeric_guard_can_be_disabled_explicitly():
    policy = legacy(numeric_guard=False)
    result = repair("Operating loss was $100 million", SOURCE, policy)
    assert result.accepted  # the caller asked for this, and the policy records it
    assert policy.fingerprint != LEGACY.fingerprint


def test_guard_allows_a_span_that_carries_extra_figures():
    """A wider quotation is safe; only a *missing* figure is disqualifying."""
    result = repair("Operating loss was for the year ended December", SOURCE, LEGACY)
    assert result.accepted
    assert "10.0" in result.text


def test_guard_allows_equivalent_numeric_spellings():
    result = repair("revenue of $88.50 million in fiscal 2023", SOURCE, LEGACY)
    assert result.accepted
    assert "88.5" in result.text


def test_substituted_span_has_balanced_brackets():
    result = repair("Operating loss was ($10.0 million for the year", SOURCE, LEGACY)
    if result.accepted:
        assert result.text.count("(") == result.text.count(")")


# -- polarity guard -------------------------------------------------------

POLAR_SOURCE = (
    "We believe that we will not be able to compete effectively against larger "
    "competitors, and we may be required to reduce prices. Our results could "
    "be materially and adversely affected if we cannot retain key personnel. "
    "We have no history of profitability."
)


def test_dropped_negation_is_refused():
    """A dropped 'not' reverses the statement and barely moves the score."""
    claim = "We believe that we will be able to compete effectively against larger"
    result = repair(claim, POLAR_SOURCE, LEGACY)
    assert not result.accepted
    assert result.stage == "polarity_guard"
    # No threshold could have caught this.
    assert result.alignment is not None and result.alignment.score > 0.9


def test_dropped_cannot_is_refused():
    claim = "Our results could be materially and adversely affected if we retain key personnel"
    result = repair(claim, POLAR_SOURCE, LEGACY)
    assert not result.accepted
    assert result.stage == "polarity_guard"


def test_hardened_hedge_is_refused():
    claim = "Our results will be materially and adversely affected if we cannot retain key personnel"
    result = repair(claim, POLAR_SOURCE, LEGACY)
    assert not result.accepted
    assert result.stage == "polarity_guard"


def test_added_negation_is_refused():
    """The guard is symmetric: inserting a negation is as bad as dropping one."""
    claim = "We have no no history of profitability"
    result = repair(claim, POLAR_SOURCE, LEGACY)
    assert not result.accepted


def test_truncation_still_passes_the_polarity_guard():
    """Truncating a quotation must not trip an equality test."""
    claim = "We believe that we  will not be able to compete"
    result = repair(claim, POLAR_SOURCE, LEGACY)
    assert result.accepted
    assert "will not be able to compete" in result.text


def test_polarity_guard_can_be_disabled():
    policy = legacy(polarity_guard=False)
    claim = "We believe that we will be able to compete effectively against larger"
    assert repair(claim, POLAR_SOURCE, policy).accepted
    assert policy.fingerprint != LEGACY.fingerprint


def test_polarity_vocabulary_is_configurable():
    """A caller can narrow the watched set; the fingerprint records it."""
    narrow = legacy(polarity_tokens=("not", "never"))
    assert narrow.watched_polarity() == {"not", "never"}
    assert narrow.fingerprint != LEGACY.fingerprint
    # 'may' is no longer watched, so a hardened hedge now gets through.
    claim = "we will be required to reduce prices"
    assert repair(claim, POLAR_SOURCE, narrow).accepted
    assert not repair(claim, POLAR_SOURCE, LEGACY).accepted


def test_guards_are_reported_by_stage():
    numeric = repair("Operating loss was $100 million", SOURCE, LEGACY)
    polar = repair(
        "We believe that we will be able to compete effectively against larger",
        POLAR_SOURCE,
        LEGACY,
    )
    assert numeric.stage == "numeric_guard"
    assert polar.stage == "polarity_guard"


def test_guards_are_credited_only_for_spans_the_threshold_would_accept():
    """Attribution honesty: a claim already below threshold is rejected on score.

    Crediting the guards with rejections the threshold would have made anyway
    would inflate exactly the number used to argue the guards are necessary.
    """
    claim = "Operating loss was $100 million"
    # At a threshold above the span's score, the threshold decides.
    strict = repair(claim, SOURCE, Policy(repair_threshold=0.99))
    assert not strict.accepted
    assert strict.stage == "alignment"
    assert strict.alignment is not None and strict.alignment.score < 0.99

    # At a threshold the span clears, the guard is what stops it.
    lenient = repair(claim, SOURCE, Policy(repair_threshold=0.5))
    assert not lenient.accepted
    assert lenient.stage == "numeric_guard"
