"""Regressions found from legal-document quotation and adversarial probes."""

import json
from pathlib import Path

import pytest

from gtrex import Policy, Verifier, repair, verify


@pytest.mark.parametrize(
    "source,claim",
    [
        ("Revenue was 12.5 million.", "Revenue was 12"),
        ("The amount was 1,250 lira.", "The amount was 1"),
        ("The score was 10.5.", "5"),
        ("The result was -10.", "10"),
        ("A non-exclusive licence applies.", "exclusive licence applies"),
        ("The AI-generated image was excluded.", "AI"),
        ("Kararın gerekçesi açıktır.", "ararın gerekçesi"),
        ("Section 1\u200b2 applies.", "Section 1"),
        ("The result was +10.", "10"),
        ("The result was \u221210.", "10"),
        ("The result was \u201310.", "10"),
        ("The result was &minus;10.", "10"),
        ("Revenue was 1\u00a0250\u00a0000 TL.", "Revenue was 1"),
        ("Bedel 1\u202f250\u202f000 TL.", "250 000 TL"),
        ("Revenue was 1 250 000 TL.", "Revenue was 1"),
        ("Revenue was 1 250 000 TL.", "250 000 TL"),
        ("Duruşma saat 10:30 da.", "saat 10"),
        ("Karar&#305;n gerekçesi", "Karar"),
        ("the Company&rsquo;s rights", "the Companys rights"),
        ("The amount was &minus;10.", "minus"),
    ],
)
def test_match_may_not_start_or_end_inside_a_lexical_unit(source, claim):
    assert not verify(claim, source).grounded


def test_find_later_whole_token_occurrence_after_partial_one():
    source = "ratio 12.5; ratio 12."
    certificate = Verifier(source).verify("ratio 12")
    assert certificate.grounded
    assert certificate.span_text == "ratio 12"
    assert certificate.start == source.rfind("ratio 12")


def test_sentence_concatenation_does_not_make_a_partial_word():
    source = "The score was updated.Score and lyrics were authored by me."
    assert verify("Score and lyrics were authored by me.", source).grounded
    assert verify("for any business purpose", "in any media for any business purpose") .grounded
    assert verify("Services", "publicizing the ServicesAny service offered").grounded
    assert verify("UGC", "display such UGCStands for user generated content").grounded


def test_unsegmented_scripts_keep_exact_clause_substrings():
    source = "提供和改進服務,以及研究和開發新服務。您接受本條款。"
    assert verify("以及研究和開發新服務。", source).grounded


@pytest.mark.parametrize(
    "source,claim",
    [
        ("Türk Borçlar Kanunu'nun 27. maddesi", "Türk Borçlar Kanunu"),
        ("Yargıtay’ın kararı", "Yargıtay"),
        ("the Company&rsquo;s rights", "the Company"),
        ("the Services—including updates—are provided", "the Services"),
    ],
)
def test_possessives_and_em_dashes_can_end_an_entity_quote(source, claim):
    assert verify(claim, source).grounded


def test_substitution_cannot_store_a_span_clipped_from_a_compound():
    source = "The Licensee is granted a non-exclusive licence to use the Software worldwide."
    claim = "exclusive licence to use the Software worldwide"
    result = repair(claim, source, Policy(repair_threshold=0.65))
    assert not result.accepted
    assert result.stage == "boundary_guard"


def test_legacy_substring_behavior_is_explicit_and_fingerprinted():
    legacy = Policy(match_boundaries=False)
    assert verify("Revenue was 12", "Revenue was 12.5 million.", legacy).grounded
    assert legacy.fingerprint != Policy().fingerprint
    restored = Policy.from_dict(json.loads(legacy.to_json()))
    assert restored == legacy
    changed = json.loads(legacy.to_json())
    changed["match_boundaries"] = True
    with pytest.raises(ValueError, match="stored fingerprint"):
        Policy.from_dict(changed)


def test_nonbreaking_hyphen_is_a_declared_typography_difference():
    source = "The licence is worldwide and royalty-free."
    certificate = verify("worldwide and royalty\u2011free", source)
    assert certificate.grounded
    assert certificate.tier == "typography"
    assert certificate.span_text == "worldwide and royalty-free"


def test_separate_short_figures_are_not_grouped_numbers():
    assert verify("Section 1", "Section 1 2 applies").grounded


def test_casefold_expansion_does_not_override_whole_word_boundary():
    assert not verify("sse", "Straße").grounded
    assert verify("sse", "ße").grounded


def test_a5_policy_migrates_only_after_checking_its_original_fingerprint():
    fixture = Path(__file__).parent / "fixtures" / "gtrex-0.1.0a5-policy.json"
    document = json.loads(fixture.read_text(encoding="utf-8"))
    with pytest.warns(UserWarning, match="re-fingerprinted"):
        migrated = Policy.from_dict(document)
    assert migrated.match_boundaries is True
    assert migrated.migrated_from["fingerprint"] == document["fingerprint"]
    assert {"higher", "lower"} <= migrated.watched_polarity()
    edited = dict(document, repair_threshold=0.64)
    with pytest.raises(ValueError, match="stored fingerprint"):
        Policy.from_dict(edited)
