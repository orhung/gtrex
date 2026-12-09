
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from time import sleep
from unittest.mock import patch

import pytest

from gtrex import Policy, Verifier, verify, verify_at
from gtrex.normalize import Tier
from gtrex.policy import PERMISSIVE, STRICT

SOURCE = (
    "Item 1A. Risk Factors\n\n"
    "We depend on a limited number of suppliers for key components. "
    "The loss of any of these suppliers could materially and adversely "
    "affect our results of operations.\n\n"
    "Operating loss was ($10.0 million) for the year ended December 31, 2023, "
    "compared with operating income of $4.2 million in the prior year.\n\n"
    "Our “Advanced Materials” segment — which we acquired in 2021 — "
    "generated revenue of &#36;88.5 million."
)


def test_exact_quote_is_grounded_at_the_tightest_tier():
    certificate = verify(
        "We depend on a limited number of suppliers for key components.", SOURCE
    )
    assert certificate.grounded
    assert certificate.tier == "exact"
    assert certificate.tier_sound
    assert SOURCE[certificate.start : certificate.end] == certificate.span_text


def test_verify_at_binds_repeated_quote_to_recorded_occurrence():
    source = "The covenant was breached. The covenant was breached."
    claim = "The covenant was breached."
    second = source.rindex(claim)
    certificate = verify_at(claim, source, second, second + len(claim))
    assert certificate.grounded
    assert (certificate.start, certificate.end) == (second, second + len(claim))
    assert not verify_at(claim, source, second - 1, second - 1 + len(claim)).grounded


def test_verify_at_certificate_records_requested_location_and_elsewhere_match():
    source = "debt was paid. debt was paid."
    claim = "debt was paid."
    verifier = Verifier(source)
    wrong = verifier.verify_at(claim, 1, 1 + len(claim))
    assert wrong.as_dict()["scope"] == "span"
    assert wrong.as_dict()["requested_span"] == [1, 1 + len(claim)]
    assert wrong.as_dict()["found_elsewhere"] is True
    absent = verifier.verify_at("debt was waived.", 0, len(claim))
    assert absent.as_dict()["found_elsewhere"] is False
    assert verifier.verify(claim).as_dict()["scope"] == "document"


def test_verify_at_accepts_integer_index_objects_but_not_bool():
    class Offset:
        def __init__(self, value):
            self.value = value

        def __index__(self):
            return self.value

    assert Verifier("debt").verify_at("debt", Offset(0), Offset(4)).grounded
    with pytest.raises(TypeError):
        Verifier("debt").verify_at("debt", True, 4)


def test_ambiguous_flattened_numeric_table_is_conservatively_rejected():
    source = "site 70%: Share of users who are under age 35 100%: Increase in buyers"
    assert not Verifier(source).verify("70%: Share of users who are under age 35").grounded
    assert not Verifier("sales were 35 100 dollars").verify("sales were 35").grounded
    assert not Verifier("The rate was 35 100%: threshold").verify("The rate was 35").grounded


def test_verify_at_preserves_normalization_and_boundary_policy():
    source = "Revenue of &#36;88.5 million. The  covenant applies."
    first = "Revenue of &#36;88.5 million."
    quote = verify_at("Revenue of $88.5 million.", source, 0, len(first))
    assert quote.grounded and quote.tier == "typography"
    start = source.index("The  covenant")
    normalized = verify_at("The covenant applies.", source, start, len(source))
    assert normalized.grounded and normalized.tier == "whitespace"
    clipped = verify_at("ovenant", source, start + 6, start + 13)
    assert not clipped.grounded


def test_verify_at_never_accepts_stitched_fragments_or_invalid_spans():
    import pytest

    source = "The company has debt and a covenant."
    claim = "The company ... a covenant."
    assert not Verifier(source).verify_at(claim, 0, len(source)).grounded
    verifier = Verifier(source)
    with pytest.raises(ValueError):
        verifier.verify_at("debt", 5, 5)
    with pytest.raises(TypeError):
        verifier.verify_at("debt", True, 4)


def test_source_tiers_are_lazy_but_match_eager_projection_and_certificates():
    verifier = Verifier(SOURCE)
    assert len(verifier._lazy_projections._values) == 1
    before = verifier.verify("We depend on a limited number of suppliers for key components.")
    assert before.tier == "exact"
    assert len(verifier._lazy_projections._values) == 1
    assert isinstance(verifier.projections, list)
    assert verifier.projections == verifier.ladder.project(SOURCE)
    after = verifier.verify("We depend on a limited number of suppliers for key components.")
    assert after == before


def test_later_source_tier_can_be_requested_before_intermediate_tier():
    verifier = Verifier(SOURCE, Policy(marker_pattern=r"\[\[MARK\]\]"))
    eager = verifier.ladder.project(SOURCE)
    assert verifier._projection(3) == eager[3]
    assert verifier._projection(1) == eager[1]
    assert verifier.projections == eager


def test_shared_verifier_builds_each_source_tier_once_across_threads():
    verifier = Verifier(SOURCE)
    original_apply = Tier.apply
    calls = []
    call_lock = Lock()
    start = Barrier(3)

    def slow_apply(tier, normalized):
        if tier.name == "whitespace":
            with call_lock:
                calls.append(tier.name)
            sleep(0.05)
        return original_apply(tier, normalized)

    def request_tier():
        start.wait()
        return verifier._projection(1)

    with patch.object(Tier, "apply", slow_apply):
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(request_tier)
            second = pool.submit(request_tier)
            start.wait()
            assert first.result() == second.result()
    assert calls == ["whitespace"]
    assert verifier.projections == verifier.ladder.project(SOURCE)


def test_whitespace_difference_lands_on_the_whitespace_tier():
    certificate = verify(
        "We depend on  a limited   number of suppliers for key components.", SOURCE
    )
    assert certificate.grounded
    assert certificate.tier == "whitespace"
    # The certificate still points at the real source characters.
    assert certificate.span_text.startswith("We depend on a limited")


def test_typography_difference_lands_on_the_typography_tier():
    certificate = verify('Our "Advanced Materials" segment - which we acquired in 2021 -', SOURCE)
    assert certificate.grounded
    assert certificate.tier == "typography"
    assert "“Advanced Materials”" in certificate.span_text


def test_entity_is_resolved_before_comparison():
    certificate = verify("generated revenue of $88.5 million.", SOURCE)
    assert certificate.grounded
    assert certificate.tier == "typography"
    assert "&#36;88.5 million" in certificate.span_text


def test_case_difference_lands_on_the_case_tier():
    certificate = verify("we depend on a limited number of suppliers", SOURCE)
    assert certificate.grounded
    assert certificate.tier == "case"


def test_strict_policy_refuses_what_default_accepts():
    claim = "we depend on a limited number of suppliers"
    assert verify(claim, SOURCE).grounded
    assert not verify(claim, SOURCE, STRICT).grounded


def test_unsound_tier_is_not_grounded_by_default():
    """The skeleton collision must not be reported as a quotation."""
    claim = "Operating loss was $100 million"
    certificate = verify(claim, SOURCE)
    assert certificate.tier == "skeleton"
    assert certificate.grounded is False
    assert certificate.verdict == "grounded_loose"
    assert any("unsound" in note for note in certificate.notes)


def test_permissive_policy_accepts_the_collision():
    """Demonstrates the inflation the permissive policy buys."""
    certificate = verify("Operating loss was $100 million", SOURCE, PERMISSIVE)
    assert certificate.tier == "skeleton"
    assert certificate.grounded is True  # and materially wrong: sign and scale differ


def test_fabricated_quote_is_unlocated():
    certificate = verify(
        "The Company expects to double headcount in the coming fiscal year.", SOURCE
    )
    assert certificate.verdict == "unlocated"
    assert not certificate.grounded
    assert certificate.start is None


def test_stitched_quote_is_reported_as_stitched_not_grounded():
    claim = (
        "We depend on a limited number of suppliers ... "
        "could materially and adversely affect our results of operations."
    )
    certificate = verify(claim, SOURCE)
    assert certificate.verdict == "stitched"
    assert certificate.contiguous is False
    assert certificate.grounded is False
    assert certificate.fragments == certificate.fragments_found == 2
    assert any("not contiguous" in note for note in certificate.notes)


def test_ellipsis_policy_reject_short_circuits():
    policy = Policy(ellipsis_policy="reject")
    claim = "We depend on a limited number of suppliers ... results of operations."
    certificate = verify(claim, SOURCE, policy)
    assert certificate.verdict == "unlocated"
    assert certificate.fragments == 0


def test_require_contiguous_false_accepts_stitched():
    policy = Policy(require_contiguous=False)
    claim = (
        "We depend on a limited number of suppliers ... "
        "could materially and adversely affect our results of operations."
    )
    certificate = verify(claim, SOURCE, policy)
    assert certificate.verdict == "stitched"
    assert certificate.grounded is True


LONG_SOURCE = " ".join("w{}".format(i) for i in range(90)) + "."


def test_whole_claim_is_verified_so_a_fabricated_tail_is_not_grounded():
    """A verbatim prefix does not ground an invented continuation."""
    claim = " ".join(["w{}".format(i) for i in range(64)] + ["invented", "tail", "words"])
    for policy in (STRICT, Policy(), PERMISSIVE):
        certificate = verify(claim, LONG_SOURCE, policy)
        assert not certificate.grounded
        assert certificate.verdict == "unlocated"
    # The verbatim part alone is grounded, however long it is.
    prefix = " ".join("w{}".format(i) for i in range(80))
    assert verify(prefix, LONG_SOURCE, STRICT).grounded


def test_verbatim_ellipsis_is_grounded_even_under_strict():
    """An ellipsis the source itself contains is text, not a splice."""
    source = "Revenue rose.. then fell sharply in the fourth quarter."
    certificate = verify("Revenue rose.. then fell sharply", source, STRICT)
    assert certificate.grounded
    assert certificate.tier == "exact"


def test_introduced_ellipsis_is_rejected_under_strict():
    claim = "We depend on a limited number of suppliers ... results of operations."
    certificate = verify(claim, SOURCE, STRICT)
    assert not certificate.grounded
    assert any("ellipsis_policy='reject'" in note for note in certificate.notes)


def test_claims_without_letters_or_digits_are_degenerate():
    for claim in ("", "   ", ".", "--"):
        certificate = verify(claim, SOURCE)
        assert certificate.verdict == "degenerate"
        assert not certificate.grounded


def test_a_bare_figure_is_still_verified():
    assert verify("88.5", SOURCE).grounded


def test_superscripts_are_not_folded_into_digits():
    """'2023¹' (a footnote marker) and '20231' are different texts."""
    source = "Revenue in fiscal 2023¹ rose sharply."
    assert verify("fiscal 2023¹ rose", source).tier == "exact"
    certificate = verify("fiscal 20231 rose", source)
    assert not certificate.grounded
    assert certificate.tier != "typography"


def test_marker_pattern_rescues_a_parser_artifact():
    marked = "[[HEADING]]Risk Factors[[/HEADING]] We face intense competition."
    claim = "Risk Factors We face intense competition."
    assert not verify(claim, marked).grounded
    policy = Policy(marker_pattern=r"\[\[/?HEADING\]\]")
    assert verify(claim, marked, policy).grounded


def test_verifier_reuses_projections_across_claims():
    verifier = Verifier(SOURCE)
    first = verifier.verify("We depend on a limited number of suppliers")
    second = verifier.verify("Operating loss was ($10.0 million)")
    assert first.grounded and second.grounded
    assert first.source_sha256 == second.source_sha256


def test_certificate_carries_the_policy_fingerprint():
    policy = Policy()
    certificate = verify("We depend on a limited number of suppliers", SOURCE, policy)
    assert certificate.policy_fingerprint == policy.fingerprint
    assert len(certificate.policy_fingerprint) == 16
