"""Verification: turn a (claim, source, policy) triple into a certificate.

A certificate answers four questions that a boolean cannot:

* **Is it grounded** under the policy in force?
* **At which tier** -- i.e. how much normalization did it take?  This is the
  number that should be reported, because "grounded" without a tier is not
  comparable across papers.
* **Where** in the source, as character offsets into the original text, at
  every tier rather than only at character-exact.
* **Why not**, when it fails: stitched with ellipses, non-contiguous, present
  only under an unsound tier, or absent altogether.

Verification always checks the whole claim.  Nothing is clipped, truncated or
otherwise shortened before comparison: a quotation whose first sixty tokens
are verbatim and whose tail is invented is not grounded.  (The repair cascade,
if the caller opts into it, may later *replace* a claim with a shorter source
span; the certificate of the claim as given is kept next to it.)

A normalized match must also correspond to whole source characters: it may
not begin or end inside the expansion of one character (``1`` out of ``¼``,
``f`` out of ``ﬁ``), and the located source span, normalized on its own, must
reproduce the normalized claim.  When the first occurrence fails either test,
the search continues to the next one.
"""

from __future__ import annotations

import hashlib
import operator
import re
import unicodedata
from bisect import bisect_left
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from threading import Lock
from typing import Any

from .align import SourceIndex, tokenize
from .normalize import Ladder, NormalizedText, unescape_entities
from .policy import Policy

#: Status of each ellipsis fragment in :attr:`Certificate.fragment_statuses`.
FRAGMENT_STATUSES = (
    "found",      # long enough to count, and located at an accepted tier
    "not_found",  # long enough to count, and not located
    "too_short",  # shorter than min_fragment_tokens: not evidence, not verified
)

_ELLIPSIS_RE = re.compile(r"\.{2,}|…")
_HAS_CONTENT_RE = re.compile(r"[^\W_]", re.UNICODE)
_LEXICAL_JOINERS = frozenset("-\u2010\u2011\u2012/_")
_UNARY_SIGNS = frozenset("+-\u2212\u2013\u2014\u2012\uff0d\ufe63")
_NUMERIC_SEPARATORS = frozenset(".,:\u066b\u066c")
_GROUP_SPACES = frozenset(" \u00a0\u202f\u2009\u2007")


def _visible_index(source: str, pos: int, step: int) -> int:
    """Skip format controls adjacent to a proposed boundary."""
    while 0 <= pos < len(source) and unicodedata.category(source[pos]) == "Cf":
        pos += step
    return pos


def _unsegmented_script(char: str) -> bool:
    code = ord(char)
    return (
        0x3040 <= code <= 0x30FF       # Japanese kana
        or 0x3400 <= code <= 0x9FFF    # CJK ideographs
        or 0xAC00 <= code <= 0xD7AF    # Korean syllables
        or 0x0E00 <= code <= 0x0E7F    # Thai
        or 0x20000 <= code <= 0x2FA1F  # CJK extensions
    )


def _grouped_space(source: str, index: int) -> bool:
    """Recognize a one-to-three digit group followed by three digits."""
    if source[index] not in _GROUP_SPACES:
        return False
    left = _visible_index(source, index - 1, -1)
    left_count = 0
    while left >= 0 and source[left].isdigit() and left_count < 4:
        left_count += 1
        left = _visible_index(source, left - 1, -1)
    right = _visible_index(source, index + 1, 1)
    right_count = 0
    while right < len(source) and source[right].isdigit() and right_count < 4:
        right_count += 1
        right = _visible_index(source, right + 1, 1)
    return 1 <= left_count <= 3 and right_count == 3


def _inside_lexical_unit(source: str, pos: int) -> bool:
    """Whether an edge at ``pos`` splits a word, compound or written figure.

    This inspects an entity-decoded, offset-mapped view of the original
    source, so a diagnostic skeleton tier cannot create fake adjacency by
    dropping punctuation. Format controls cannot conceal adjacency.
    """
    left_i = _visible_index(source, pos - 1, -1)
    right_i = _visible_index(source, pos, 1)
    if left_i < 0 or right_i >= len(source):
        return False
    left, right = source[left_i], source[right_i]
    if left.isalnum() and right.isalnum():
        if not (left.isdigit() or right.isdigit()):
            # No whitespace-based word boundary exists in these scripts.
            # A separate tokenizer would be needed to reject clipped words.
            if _unsegmented_script(left) or _unsegmented_script(right):
                return False
            # Extractors sometimes join a heading/definition to the next
            # sentence without a separator: "ServicesAny", "UGCStands".
            if left.islower() and right.isupper():
                return False
            next_i = _visible_index(source, right_i + 1, 1)
            if (left.isupper() and right.isupper()
                    and next_i < len(source) and source[next_i].islower()):
                return False
        return True
    if left.isalnum() and unicodedata.category(right).startswith("M"):
        return True
    if right.isalnum() and unicodedata.category(left).startswith("M"):
        return True
    if left.isalnum() and right in _LEXICAL_JOINERS:
        next_i = _visible_index(source, right_i + 1, 1)
        if next_i < len(source) and source[next_i].isalnum():
            return True
    if right.isalnum() and left in _LEXICAL_JOINERS:
        prev_i = _visible_index(source, left_i - 1, -1)
        if prev_i >= 0 and source[prev_i].isalnum():
            return True
    if right.isdigit() and left in _UNARY_SIGNS:
        prev_i = _visible_index(source, left_i - 1, -1)
        if prev_i < 0 or not (source[prev_i].isalnum() or source[prev_i] in "._"):
            return True
    if left.isdigit() and right in _NUMERIC_SEPARATORS:
        next_i = _visible_index(source, right_i + 1, 1)
        if next_i < len(source) and source[next_i].isdigit():
            return True
    if right.isdigit() and left in _NUMERIC_SEPARATORS:
        prev_i = _visible_index(source, left_i - 1, -1)
        if prev_i >= 0 and source[prev_i].isdigit():
            return True
    if left.isdigit() and right in _GROUP_SPACES and _grouped_space(source, right_i):
        return True
    if right.isdigit() and left in _GROUP_SPACES and _grouped_space(source, left_i):
        return True
    return False

#: Verdicts, ordered from strongest to weakest.
VERDICTS = (
    "grounded",        # contiguous containment at an accepted, sound tier
    "grounded_loose",  # containment only at a tier past accept_through
    "stitched",        # every fragment found, but not as one contiguous span
    "unlocated",       # no tier contains it; alignment may still locate a span
    "degenerate",      # no letter or digit at all: nothing to verify
)


class _LazyProjections(Sequence[NormalizedText]):
    """Build cumulative source tiers only when a claim needs them.

    Large corpora often have many exact quotations.  Building the full ladder
    for each document before checking the exact tier spends most of the work on
    tiers those documents never use.  Keeping one cumulative cursor preserves
    the same offset maps as :meth:`Ladder.project` when later tiers are needed.
    """

    def __init__(self, source: str, ladder: Ladder) -> None:
        self._ladder = ladder
        self._current = NormalizedText.identity(source)
        self._values: list[NormalizedText] = []
        self._lock = Lock()

    def __len__(self) -> int:
        return len(self._ladder.tiers)

    def __getitem__(self, index: int | slice) -> NormalizedText | list[NormalizedText]:
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        if index >= len(self._values):
            with self._lock:
                while len(self._values) <= index:
                    tier = self._ladder.tiers[len(self._values)]
                    self._current = tier.apply(self._current)
                    self._values.append(self._current)
        return self._values[index]

    def __iter__(self) -> Iterator[NormalizedText]:
        for index in range(len(self)):
            yield self[index]


@dataclass(frozen=True)
class Certificate:
    """The verification record for one claim."""

    claim: str
    verdict: str
    tier: str | None
    tier_sound: bool
    grounded: bool
    start: int | None
    end: int | None
    span_text: str | None
    contiguous: bool
    had_ellipsis: bool
    fragments: int
    fragments_found: int
    policy_fingerprint: str
    source_sha256: str
    notes: tuple[str, ...] = ()
    #: One entry per ellipsis fragment with content, in claim order: see
    #: :data:`FRAGMENT_STATUSES`.  Empty unless fragments were checked.
    fragment_statuses: tuple[str, ...] = ()
    #: ``span`` certificates bind the claim to requested original-source offsets.
    scope: str = "document"
    requested_span: tuple[int, int] | None = None
    #: On a failed span check, whether a contiguous match was found elsewhere.
    found_elsewhere: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "tier": self.tier,
            "tier_sound": self.tier_sound,
            "grounded": self.grounded,
            "start": self.start,
            "end": self.end,
            "span_text": self.span_text,
            "contiguous": self.contiguous,
            "had_ellipsis": self.had_ellipsis,
            "fragments": self.fragments,
            "fragments_found": self.fragments_found,
            "fragment_statuses": list(self.fragment_statuses),
            "scope": self.scope,
            "requested_span": (
                list(self.requested_span) if self.requested_span is not None else None
            ),
            "found_elsewhere": self.found_elsewhere,
            "policy_fingerprint": self.policy_fingerprint,
            "source_sha256": self.source_sha256,
            "notes": list(self.notes),
        }


class Verifier:
    """Verifies many claims against one source document.

    Source tiers are normalized on demand, then reused for later claims. The
    alignment index is also built lazily. Reuse one verifier per document.
    """

    def __init__(self, source: str, policy: Policy = Policy()) -> None:
        self.source = source
        self.policy = policy
        self.ladder: Ladder = policy.resolved_ladder()
        self._lazy_projections = _LazyProjections(source, self.ladder)
        self._materialized_projections: list[NormalizedText] | None = None
        self._materialize_lock = Lock()
        # Decode entity spellings solely for boundary checks. Keep source
        # offsets and original punctuation, including apostrophes, em dashes
        # and nonbreaking spaces; the accepted typography tier folds some of
        # those distinctions away.
        self._boundary_view = (
            unescape_entities(self._projection(0))
            if policy.match_boundaries else self._projection(0)
        )
        self.source_sha256 = hashlib.sha256(source.encode("utf-8")).hexdigest()
        self.fingerprint = policy.fingerprint
        self._accept_index = policy.acceptance_index()
        self._index: SourceIndex | None = None

    @property
    def index(self) -> SourceIndex:
        """Lazily built alignment index -- only pay for it if a claim misses."""
        if self._index is None:
            self._index = SourceIndex(
                self.source, self.policy.alignment, self._projection(0)
            )
        return self._index

    @property
    def projections(self) -> list[NormalizedText]:
        """Materialize the historical list interface when explicitly accessed."""
        if self._materialized_projections is None:
            with self._materialize_lock:
                if self._materialized_projections is None:
                    self._materialized_projections = list(self._lazy_projections)
        return self._materialized_projections

    def _projection(self, index: int) -> NormalizedText:
        if self._materialized_projections is not None:
            return self._materialized_projections[index]
        return self._lazy_projections[index]

    # -- helpers ---------------------------------------------------------
    def _project(self, text: str, tier_index: int) -> str:
        current = NormalizedText.identity(text)
        for tier in self.ladder.tiers[: tier_index + 1]:
            current = tier.apply(current)
        return current.text

    def _span_has_lexical_boundaries(self, start: int, stop: int) -> bool:
        if not self.policy.match_boundaries:
            return True
        view = self._boundary_view
        left_edge = bisect_left(view.offsets, start)
        right_edge = bisect_left(view.offsets, stop)
        # An exact match can otherwise quote the spelling *inside* an HTML
        # entity, e.g. "minus" from "&minus;". A decoded character owns its
        # entire source spelling, so an edge inside that region is invalid.
        if left_edge and view.ends[left_edge - 1] > start:
            return False
        if right_edge and view.ends[right_edge - 1] > stop:
            return False
        return (
            not _inside_lexical_unit(view.text, left_edge)
            and not _inside_lexical_unit(view.text, right_edge)
        )

    def _locate(
        self, claim: str, tier_index: int, required_span: tuple[int, int] | None = None
    ) -> tuple[int, int] | None:
        """Find ``claim`` in the source at ``tier_index``; map back to source.

        Returns the first occurrence that covers whole source characters and
        whose source span normalizes back to the claim, or ``None``.
        """
        needle = self._project(claim, tier_index)
        if not needle:
            return None
        haystack = self._projection(tier_index)
        if required_span is None:
            position = haystack.text.find(needle)
        else:
            # Search at the supplied original offset. A match elsewhere in
            # the document must never validate a row's claimed provenance.
            position = bisect_left(haystack.offsets, required_span[0])
            if not haystack.text.startswith(needle, position):
                return None
        while position >= 0:
            end = position + len(needle)
            if not haystack.splits_region(position, end):
                start, stop = haystack.source_span(position, end)
                if (
                    self._span_has_lexical_boundaries(start, stop)
                    and (required_span is None or (start, stop) == required_span)
                    and self._project(self.source[start:stop], tier_index) == needle
                ):
                    return (start, stop)
            if required_span is not None:
                return None
            position = haystack.text.find(needle, position + 1)
        return None

    def _fragments(self, claim: str) -> list[str]:
        """Every ellipsis fragment that has content, however short."""
        return [
            part.strip()
            for part in _ELLIPSIS_RE.split(claim)
            if _HAS_CONTENT_RE.search(part)
        ]

    # -- main entry point -------------------------------------------------
    def verify(self, claim: str) -> Certificate:
        """Verify a quotation anywhere in this source document."""
        return self._verify(claim)

    def verify_at(self, claim: str, start: int, end: int) -> Certificate:
        """Verify a quotation at exactly the supplied half-open source span.

        This validates stored provenance, including repeated quotations. The
        offsets refer to the original source passed to :class:`Verifier`.
        Ellipsis fragments cannot satisfy a fixed contiguous source span.
        """
        if isinstance(start, bool) or isinstance(end, bool):
            raise TypeError("start and end must be integer character offsets")
        try:
            start, end = operator.index(start), operator.index(end)
        except TypeError:
            raise TypeError("start and end must be integer character offsets") from None
        if not 0 <= start < end <= len(self.source):
            raise ValueError("source span must satisfy 0 <= start < end <= len(source)")
        certificate = self._verify(claim, (start, end))
        elsewhere = None
        if certificate.verdict == "unlocated":
            document_match = self.verify(claim)
            elsewhere = (
                document_match.verdict in ("grounded", "grounded_loose")
                and (document_match.start, document_match.end) != (start, end)
            )
        return replace(
            certificate, scope="span", requested_span=(start, end), found_elsewhere=elsewhere
        )

    def _verify(
        self, claim: str, required_span: tuple[int, int] | None = None
    ) -> Certificate:
        policy = self.policy
        notes: list[str] = []
        had_ellipsis = bool(_ELLIPSIS_RE.search(claim))

        if not _HAS_CONTENT_RE.search(claim):
            notes.append("claim contains no letter or digit; nothing to verify")
            return self._fail(claim, "degenerate", had_ellipsis, 0, 0, tuple(notes))

        # Tightest tier that contains the whole claim as one contiguous run.
        # This comes first even for a claim with an ellipsis: when the source
        # itself contains the "..", the claim is a verbatim quotation.
        for tier_index, tier in enumerate(self.ladder.tiers):
            span = self._locate(claim, tier_index, required_span)
            if span is None:
                continue
            accepted = tier_index <= self._accept_index
            if accepted and not tier.sound and not policy.allow_unsound:
                accepted = False
            start, end = span
            if not accepted:
                notes.append(
                    "found only at tier '{}' which is past accept_through='{}'".format(
                        tier.name, self.ladder.tiers[self._accept_index].name
                    )
                )
                if not tier.sound:
                    notes.append("tier '{}' is unsound: {}".format(tier.name, tier.rationale))
            return Certificate(
                claim=claim,
                verdict="grounded" if accepted else "grounded_loose",
                tier=tier.name,
                tier_sound=tier.sound,
                grounded=accepted,
                start=start,
                end=end,
                span_text=self.source[start:end],
                contiguous=True,
                had_ellipsis=had_ellipsis,
                fragments=0,
                fragments_found=0,
                policy_fingerprint=self.fingerprint,
                source_sha256=self.source_sha256,
                notes=tuple(notes),
            )

        if required_span is not None:
            notes.append("quotation not grounded at the supplied source span")
            return self._fail(claim, "unlocated", had_ellipsis, 0, 0, tuple(notes))

        if had_ellipsis and policy.ellipsis_policy == "reject":
            notes.append(
                "not contained at any tier; contains an ellipsis and "
                "ellipsis_policy='reject'"
            )
            return self._fail(claim, "unlocated", had_ellipsis, 0, 0, tuple(notes))

        # Not contiguous anywhere.  If it was stitched with ellipses, say so
        # precisely: report how many fragments are individually present
        # without pretending the whole is a quotation.  Every fragment with
        # content counts in the denominator, including one too short to be
        # evidence: dropping it would let "... but not anymore" vanish from a
        # claim that says the opposite of its first half.
        fragments: list[str] = []
        statuses: list[str] = []
        if had_ellipsis and policy.ellipsis_policy == "fragments":
            fragments = self._fragments(claim)
            for fragment in fragments:
                if len(tokenize(fragment)) < policy.min_fragment_tokens:
                    statuses.append("too_short")
                elif any(
                    self._locate(fragment, tier_index) is not None
                    for tier_index in range(self._accept_index + 1)
                ):
                    statuses.append("found")
                else:
                    statuses.append("not_found")
            fragments_found = statuses.count("found")
            if fragments and fragments_found == len(fragments):
                notes.append(
                    "all {} fragments found individually, but the quotation is "
                    "not contiguous; fragment presence does not establish order, "
                    "proximity, or preserved qualifications".format(len(fragments))
                )
                grounded = not policy.require_contiguous
                return Certificate(
                    claim=claim,
                    verdict="stitched",
                    tier=None,
                    tier_sound=False,
                    grounded=grounded,
                    start=None,
                    end=None,
                    span_text=None,
                    contiguous=False,
                    had_ellipsis=True,
                    fragments=len(fragments),
                    fragments_found=fragments_found,
                    policy_fingerprint=self.fingerprint,
                    source_sha256=self.source_sha256,
                    notes=tuple(notes),
                    fragment_statuses=tuple(statuses),
                )
            notes.append(
                "{} of {} fragments found".format(fragments_found, len(fragments))
            )
            short = statuses.count("too_short")
            if short:
                notes.append(
                    "{} fragment{} shorter than min_fragment_tokens={} cannot count "
                    "as evidence and {} not verified".format(
                        short,
                        "" if short == 1 else "s",
                        policy.min_fragment_tokens,
                        "was" if short == 1 else "were",
                    )
                )

        return self._fail(
            claim,
            "unlocated",
            had_ellipsis,
            len(fragments),
            statuses.count("found"),
            tuple(notes),
            tuple(statuses),
        )

    def _fail(
        self,
        claim: str,
        verdict: str,
        had_ellipsis: bool,
        fragments: int,
        fragments_found: int,
        notes: tuple[str, ...],
        fragment_statuses: tuple[str, ...] = (),
    ) -> Certificate:
        return Certificate(
            claim=claim,
            verdict=verdict,
            tier=None,
            tier_sound=False,
            grounded=False,
            start=None,
            end=None,
            span_text=None,
            contiguous=False,
            had_ellipsis=had_ellipsis,
            fragments=fragments,
            fragments_found=fragments_found,
            policy_fingerprint=self.fingerprint,
            source_sha256=self.source_sha256,
            notes=notes,
            fragment_statuses=fragment_statuses,
        )


def verify(claim: str, source: str, policy: Policy = Policy()) -> Certificate:
    """One-shot convenience wrapper.  Build a :class:`Verifier` for batches."""
    return Verifier(source, policy).verify(claim)


def verify_at(
    claim: str, source: str, start: int, end: int, policy: Policy = Policy()
) -> Certificate:
    """One-shot offset-bound quotation check; reuse :class:`Verifier` for batches."""
    return Verifier(source, policy).verify_at(claim, start, end)


def ladder_profile(
    claims: Sequence[str], source: str, policy: Policy = Policy()
) -> dict[str, int]:
    """Count claims by tightest matching tier.

    This is the table that should accompany any reported grounding rate: it
    shows how much of the rate each normalization step is responsible for,
    instead of collapsing the whole ladder into one number.
    """
    verifier = Verifier(source, policy)
    counts: dict[str, int] = {name: 0 for name in verifier.ladder.names()}
    counts["stitched"] = 0
    counts["unlocated"] = 0
    counts["degenerate"] = 0
    for claim in claims:
        certificate = verifier.verify(claim)
        key = certificate.tier if certificate.tier else certificate.verdict
        counts[key] = counts.get(key, 0) + 1
    return counts
