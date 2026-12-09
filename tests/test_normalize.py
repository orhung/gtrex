
import pytest

from gtrex.normalize import (
    Ladder,
    NormalizedText,
    alphanumeric_skeleton,
    casefold,
    collapse_whitespace,
    default_ladder,
    map_typography,
    strict_ladder,
    strip_markers,
    unescape_entities,
)


def _check_map(result: NormalizedText) -> None:
    """Offsets must be in range, monotone, and consistent with the original."""
    assert len(result.offsets) == len(result.text) == len(result.ends)
    for index in range(len(result.text)):
        assert 0 <= result.offsets[index] <= len(result.original)
        assert result.offsets[index] < result.ends[index] <= len(result.original)
    assert list(result.offsets) == sorted(result.offsets)


def test_identity_round_trips():
    source = "The Company reported $1.2 million."
    result = NormalizedText.identity(source)
    _check_map(result)
    assert result.source_text(4, 11) == "Company"


def test_collapse_whitespace_keeps_offsets():
    source = "The   Company\n\n reported\tlosses."
    result = collapse_whitespace(NormalizedText.identity(source))
    _check_map(result)
    assert result.text == "The Company reported losses."
    # The normalized span for "Company" must land on the original "Company".
    start = result.text.index("Company")
    assert result.source_text(start, start + len("Company")) == "Company"


def test_collapse_whitespace_strips_ends():
    result = collapse_whitespace(NormalizedText.identity("  padded  "))
    assert result.text == "padded"
    _check_map(result)


def test_entities_resolve_and_map_back():
    source = "Smith &amp; Co. reported &#36;5 million."
    result = unescape_entities(NormalizedText.identity(source))
    _check_map(result)
    assert result.text == "Smith & Co. reported $5 million."
    amp = result.text.index("&")
    # One output char maps back to the full five-char entity.
    assert result.source_text(amp, amp + 1) == "&amp;"


def test_typography_folds_variants():
    source = "“Growth” — the Company’s view"
    result = map_typography(NormalizedText.identity(source))
    _check_map(result)
    assert result.text == "\"Growth\" - the Company's view"


def test_soft_hyphen_disappears_without_breaking_map():
    source = "re\u00adported"
    result = map_typography(NormalizedText.identity(source))
    _check_map(result)
    assert result.text == "reported"


def test_casefold_expansion_keeps_one_offset():
    result = casefold(NormalizedText.identity("STRASSE groß"))
    _check_map(result)
    assert result.text == "strasse gross"


def test_strip_markers_removes_parser_artifacts():
    stripper = strip_markers(r"\[\[/?HEADING\]\]")
    source = "[[HEADING]]Risk Factors[[/HEADING]] We face competition."
    result = stripper(NormalizedText.identity(source))
    _check_map(result)
    assert result.text == "Risk Factors We face competition."


def test_composition_stays_anchored_to_original():
    source = "The  “Company” &amp;  its\n subsidiaries"
    current = NormalizedText.identity(source)
    for step in (unescape_entities, map_typography, collapse_whitespace, casefold):
        current = step(current)
        _check_map(current)
        assert current.original == source
    assert current.text == 'the "company" & its subsidiaries'
    start = current.text.index("company")
    assert current.source_text(start, start + 7) == "Company"


def test_skeleton_is_unsound_and_says_so():
    ladder = default_ladder()
    skeleton = ladder.tiers[-1]
    assert skeleton.name == "skeleton"
    assert skeleton.sound is False
    assert "UNSOUND" in skeleton.rationale


def test_skeleton_collision_is_real():
    """The collision that motivates marking the tier unsound."""
    a = alphanumeric_skeleton(
        casefold(NormalizedText.identity("Operating loss was ($10.0 million)."))
    )
    b = alphanumeric_skeleton(
        casefold(NormalizedText.identity("Operating loss was $100 million."))
    )
    assert a.text == b.text  # sign, scale and parenthetical negation all erased


def test_ladder_is_monotone():
    """A claim contained at tier i is contained at every later tier.

    Monotonicity only holds when the claim is projected through the same
    tiers as the source; comparing a raw claim against a normalized source is
    the mistake this property is meant to rule out.
    """
    source = "The  Company’s revenue grew 12%."
    ladder = default_ladder()
    projections = ladder.project(source)
    claim = "Company's revenue grew 12%"

    seen = False
    for index, projection in enumerate(projections):
        current = NormalizedText.identity(claim)
        for tier in ladder.tiers[: index + 1]:
            current = tier.apply(current)
        contained = current.text in projection.text
        if seen:
            assert contained, "containment must not disappear further up the ladder"
        seen = seen or contained
    assert seen, "the claim should match by the typography tier at the latest"


def test_tier_offsets_point_at_the_quoted_words():
    """Regression: a collapsed whitespace run must not drag offsets to the left."""
    source = "Item 1A.  Risk    Factors.\n\nWe depend on a single supplier."
    ladder = default_ladder()
    projection = ladder.project(source)[1]  # whitespace tier
    needle = "We depend on a single supplier."
    start = projection.text.index(needle)
    assert projection.source_text(start, start + len(needle)) == needle


def test_ladder_rejects_unsound_before_sound():
    from gtrex.normalize import Tier

    with pytest.raises(ValueError, match="unsound tiers must come after"):
        Ladder(
            tiers=(
                Tier("loose", (), False, "unsound"),
                Tier("tight", (), True, "sound"),
            )
        )


def test_ladder_rejects_duplicate_names():
    from gtrex.normalize import Tier

    with pytest.raises(ValueError, match="duplicate tier name"):
        Ladder(tiers=(Tier("a", (), True, ""), Tier("a", (), True, "")))


def test_strict_ladder_has_no_unsound_tiers():
    ladder = strict_ladder()
    assert all(tier.sound for tier in ladder.tiers)
    assert "skeleton" not in ladder.names()
    assert "case" not in ladder.names()
