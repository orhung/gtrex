import random
import time

import pytest

from gtrex.align import AlignmentParams, SourceIndex, numeric_keys, tokenize, trim_span

SOURCE = (
    "We depend on a limited number of suppliers for key components, and the "
    "loss of any of these suppliers could materially and adversely affect our "
    "results of operations. In addition, our suppliers are concentrated in a "
    "small number of geographic regions, which exposes us to regional "
    "disruption. Operating loss was ($10.0 million) for the year ended "
    "December 31, 2023."
)


def test_tokenizer_keeps_numbers_intact():
    texts = [token.text for token in tokenize("Operating loss was ($10.0 million).")]
    assert "10.0" in texts
    assert "(" in texts and ")" in texts  # punctuation is not silently dropped


def test_tokenizer_offsets_are_exact():
    text = "Revenue grew 12% in 2023."
    for token in tokenize(text):
        assert text[token.start : token.end] == token.text


def test_exact_span_is_found_with_score_one():
    index = SourceIndex(SOURCE)
    claim = "the loss of any of these suppliers could materially and adversely affect"
    result = index.best_span(claim)
    assert result is not None
    assert result.score == pytest.approx(1.0)
    assert result.text == claim


def test_paraphrase_locates_the_right_span():
    index = SourceIndex(SOURCE)
    claim = "loss of these suppliers could materially affect our results"
    result = index.best_span(claim)
    assert result is not None
    assert "suppliers could materially and adversely affect our results" in result.text
    assert 0.5 < result.score < 1.0


def test_unrelated_text_scores_low():
    index = SourceIndex(SOURCE)
    result = index.best_span("The board approved a quarterly dividend of twelve cents.")
    assert result is None or result.score < 0.5


def test_span_may_straddle_a_sentence_boundary():
    """The window-and-stride scheme this replaces could not return such a span."""
    index = SourceIndex(SOURCE)
    claim = "results of operations. In addition, our suppliers are concentrated"
    result = index.best_span(claim)
    assert result is not None
    assert result.text == claim
    assert result.score == pytest.approx(1.0)


def test_span_may_begin_at_any_token():
    """No stride: a match starting mid-sentence is returned at its own offsets.

    Edges are tidied (see :func:`trim_span`), so a slice that happens to end
    on a comma comes back without it.
    """
    index = SourceIndex(SOURCE)
    for offset in range(0, 12):
        claim = " ".join(SOURCE.split()[offset : offset + 9])
        result = index.best_span(claim)
        assert result is not None, claim
        assert result.text == claim.rstrip(",;:. "), (offset, result.text)
        assert SOURCE[result.start : result.end] == result.text


# -- span hygiene ---------------------------------------------------------


def test_trim_span_drops_a_dangling_comma():
    text = "revenue grew, and costs fell"
    start, end = trim_span(text, 0, len("revenue grew,"))
    assert text[start:end] == "revenue grew"


def test_trim_span_extends_to_close_a_parenthetical():
    """Trimming the opener instead would turn a loss into a profit."""
    text = "Operating loss was ($10.0 million) for the year."
    opener = text.index("(")
    start, end = trim_span(text, opener, text.index("million") + len("million"))
    assert text[start:end] == "($10.0 million)"


def test_trim_span_drops_an_unmatched_bracket_beyond_reach():
    text = "(" + "filler " * 40 + "quoted words here"
    start, end = trim_span(text, 0, len(text))
    assert not text[start:end].startswith("(")


def test_trim_span_never_inverts_a_span():
    for text in ("", "...", "((( ", " , ; : "):
        start, end = trim_span(text, 0, len(text))
        assert start <= end


def test_aligned_span_does_not_split_a_parenthetical():
    index = SourceIndex(SOURCE)
    result = index.best_span("Operating loss was ($10.0 million) for the year ended")
    assert result is not None
    assert result.text.count("(") == result.text.count(")")


def test_offsets_index_the_original_source():
    index = SourceIndex(SOURCE)
    result = index.best_span("suppliers are concentrated in a small number")
    assert result is not None
    assert SOURCE[result.start : result.end] == result.text


def test_case_sensitivity_is_configurable():
    claim = "WE DEPEND ON A LIMITED NUMBER OF SUPPLIERS"
    insensitive = SourceIndex(SOURCE, AlignmentParams()).best_span(claim)
    sensitive = SourceIndex(SOURCE, AlignmentParams(case_sensitive=True)).best_span(claim)
    assert insensitive is not None and insensitive.score == pytest.approx(1.0)
    assert sensitive is None or sensitive.score < insensitive.score


def test_coverage_weight_changes_the_blend():
    claim = "loss of these suppliers could materially affect our results"
    low = SourceIndex(SOURCE, AlignmentParams(coverage_weight=0.0)).best_span(claim)
    high = SourceIndex(SOURCE, AlignmentParams(coverage_weight=1.0)).best_span(claim)
    assert low is not None and high is not None
    assert low.score != high.score
    # Both components are reported separately so the blend is auditable.
    assert 0.0 <= low.alignment_score <= 1.0
    assert 0.0 <= high.coverage <= 1.0


def test_short_claim_below_ngram_size_still_locates():
    index = SourceIndex(SOURCE, AlignmentParams(seed_ngram=5))
    result = index.best_span("regional disruption")
    assert result is not None
    assert "regional" in result.text


def test_empty_inputs_do_not_raise():
    assert SourceIndex("").best_span("anything") is None
    assert SourceIndex(SOURCE).best_span("") is None


def test_index_is_reused_across_many_claims():
    """Cost should scale with claims, not with re-tokenizing the document."""
    long_source = SOURCE * 200
    index = SourceIndex(long_source)
    claims = ["suppliers are concentrated in a small number of geographic regions"] * 50
    started = time.perf_counter()
    results = [index.best_span(claim) for claim in claims]
    elapsed = time.perf_counter() - started
    assert all(result is not None for result in results)
    # Generous bound: this is a smoke test against accidental quadratic blowup,
    # not a benchmark.
    assert elapsed < 20.0


# -- numeric keys ---------------------------------------------------------


def test_numeric_keys_normalize_separators_and_trailing_zeros():
    assert numeric_keys("revenue of 1,200 units") == {"1200"}
    assert numeric_keys("10.0 million") == {"10"}
    assert numeric_keys("$100 million") == {"100"}


def test_numeric_keys_keep_distinct_magnitudes_apart():
    """The collision the guard exists to stop."""
    assert numeric_keys("Operating loss was $100 million") != numeric_keys(
        "Operating loss was ($10.0 million)"
    )


def test_numeric_keys_on_text_without_numbers():
    assert numeric_keys("no figures here") == set()


# -- polarity profile -----------------------------------------------------


def test_polarity_profile_counts_watched_tokens():
    from gtrex.align import polarity_profile

    assert polarity_profile("We will not be able to compete") == {"will": 1, "not": 1}
    assert polarity_profile("revenue grew") == {}


def test_polarity_profile_is_case_insensitive_and_counts_repeats():
    from gtrex.align import polarity_profile

    assert polarity_profile("NOT and not") == {"not": 2}


def test_polarity_profile_accepts_a_custom_vocabulary():
    from gtrex.align import polarity_profile

    assert polarity_profile("we may not compete", frozenset({"not"})) == {"not": 1}


def test_polarity_profile_ignores_substrings():
    from gtrex.align import polarity_profile

    # "cannot" is watched; "notable" and "nothing" must not match "not".
    profile = polarity_profile("a notable result")
    assert "not" not in profile


# -- span bookkeeping through extended gaps -------------------------------


def _gotoh_best_score(query, target, params):
    """Independent full-matrix affine-gap local alignment score."""
    n, m = len(query), len(target)
    neg = float("-inf")
    main = [[0.0] * (m + 1) for _ in range(n + 1)]
    gap_q = [[neg] * (m + 1) for _ in range(n + 1)]
    gap_t = [[neg] * (m + 1) for _ in range(n + 1)]
    best = 0.0
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            gap_q[i][j] = max(main[i][j - 1] + params.gap_open, gap_q[i][j - 1] + params.gap_extend)
            gap_t[i][j] = max(main[i - 1][j] + params.gap_open, gap_t[i - 1][j] + params.gap_extend)
            sub = params.match_score if query[i - 1] == target[j - 1] else params.mismatch_score
            main[i][j] = max(0.0, main[i - 1][j - 1] + sub, gap_q[i][j], gap_t[i][j])
            best = max(best, main[i][j])
    return best


def test_returned_region_reproduces_the_reported_score():
    """The span and match count belong to the path that produced the score.

    Before the fix, paths through an extended gap reported the start and
    count of a neighbouring cell, so the returned region could not reproduce
    the score (107 of 3,000 random cases).
    """
    from gtrex.align import _smith_waterman

    params = AlignmentParams()
    rng = random.Random(11)
    for _ in range(600):
        alphabet = "abcdef"[: rng.randint(2, 6)]
        query = [rng.choice(alphabet) for _ in range(rng.randint(1, 20))]
        target = [rng.choice(alphabet) for _ in range(rng.randint(1, 30))]
        result = _smith_waterman(query, target, params)
        best = _gotoh_best_score(query, target, params)
        if result is None:
            assert best == 0.0
            continue
        score, start, end, hits = result
        assert abs(score - best) < 1e-9
        assert abs(_gotoh_best_score(query, target[start:end], params) - score) < 1e-9
        assert 0 <= hits <= min(len(query), end - start)
