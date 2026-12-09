"""Seeded local alignment for locating a claim inside a source document.

When a quotation does not match any sound tier of the ladder, something has to
decide *which* piece of source text the model was most likely looking at.  The
obvious implementation -- cut the source into sentences, pad them into fixed
windows, and score every window with ``difflib.SequenceMatcher`` -- has three
problems that show up immediately at corpus scale:

1. **It pre-commits to boundaries.**  A window scheme with a 60-word cap and a
   stride of 10 can only ever return spans that start on a multiple of 10
   tokens.  A quotation straddling two sentences is scored against whichever
   window happens to cover most of it.
2. **It is quadratic in the wrong variable.**  Every candidate is compared
   against the claim, so cost grows with document length even though almost
   every candidate shares no content words with the claim at all.
3. **Two arbitrary parameters** (window, stride) have to be chosen, and they
   interact with the acceptance threshold in a way nobody can reason about.

This module replaces all of it with the standard seed-and-extend design: index
the source by token k-gram, find seed hits, cluster them on the alignment
diagonal, and run Smith-Waterman only inside the few regions that could
plausibly win.  Spans may begin and end at any token, no window or stride
exists, and the cost is proportional to the number of shared k-grams rather
than to the document length.
"""

from __future__ import annotations

import math
import numbers
import re
import unicodedata
from dataclasses import dataclass
from typing import Sequence

from .normalize import NormalizedText, map_typography, nfkc, unescape_entities

#: Bumped whenever tokenization or scoring can give a different score for the
#: same claim, source and :class:`AlignmentParams`.  Part of the scorer
#: identity a calibration is bound to.  Revision 3 preserves a leading
#: decimal point in the returned span and normalizes layout characters when
#: reading polarity words.
SCORER_REVISION = 4

# A leading decimal is a "." that starts a number: not after a letter, digit,
# underscore or another ".", so "No.5" and "...5" keep their plain "5".
_TOKEN_RE = re.compile(
    r"(?<![\w.])\.[0-9]+(?:[.,][0-9]+)*|[0-9]+(?:[.,][0-9]+)*|[^\W_]+|[^\s\w]"
)
# English convention: "," groups thousands in threes, "." marks the decimals.
_ENGLISH_NUMBER_RE = re.compile(r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]+))?")
#: Punctuation that must not be left dangling at the edge of a returned span.
_OPENERS = "([{"
_CLOSERS = ")]}"
_TRIM_LEADING = " \t\n\r.,;:!?" + _CLOSERS
_TRIM_TRAILING = " \t\n\r,;:" + _OPENERS


def _starts_with_decimal_point(text: str, start: int) -> bool:
    """Whether the digits at ``start`` follow a "." that begins the number."""
    if start == 0 or text[start - 1] != ".":
        return False
    if start == 1:
        return True
    before = text[start - 2]
    return not (before.isalnum() or before in "._")


def _canonical_number(raw: str, leading_point: bool) -> str:
    if leading_point:
        fraction = raw.rstrip("0")
        if raw.isdigit():
            return "0." + fraction if fraction else "0"
        return "." + raw  # not a well-formed decimal: compare it verbatim
    match = _ENGLISH_NUMBER_RE.fullmatch(raw)
    if match is None:
        return raw  # malformed grouping ("1,2", "1.200.000"): compare verbatim
    integer = match.group(1).replace(",", "")
    fraction = (match.group(2) or "").rstrip("0")
    return integer + "." + fraction if fraction else integer


_SUPER_SUB = ("<super>", "<sub>")


def _numeral_kind(char: str) -> str | None:
    """``digit``, ``marker`` (a superscript or subscript), ``form`` or None.

    A *form* is a compatibility character that stands for a figure: a
    vulgar fraction, a circled or parenthesized number, a digit with a full
    stop.  A digit in another script (fullwidth, Arabic-Indic) is a digit.
    """
    if char.isdecimal():
        return "digit"
    if not char.isnumeric():
        return None
    if unicodedata.decomposition(char).startswith(_SUPER_SUB):
        return "marker"
    if any(c.isdecimal() for c in unicodedata.normalize("NFKC", char)):
        return "form"
    return None


def _numeric_sequence(text: str) -> tuple[str, ...]:
    """Normalized numeric values in source order, retaining repetitions.

    Numbers are read by the English convention: ``,`` separates groups of
    three thousands and ``.`` marks the decimals.  Well-formed grouping is
    dropped and trailing decimal zeros trimmed, so ``1,200`` and ``1200``
    agree, ``88.50`` and ``88.5`` agree, ``.5`` and ``0.5`` agree, while
    ``10.0`` and ``100``, ``.5`` and ``5``, and ``.05`` and ``05`` stay
    distinct.  Anything that does not fit the convention -- ``1,2``, a
    European ``1.200,50`` -- is kept verbatim, so it only ever matches itself.

    Digits in other scripts count as digits.  A fraction or other composite
    numeric form is part of the figure it touches and makes the whole figure
    compare verbatim, so ``1½`` is neither ``1`` nor ``11/2``.  A run of
    superscripts or subscripts is a separate key (``10²`` gives ``10`` and
    ``²``), so a footnote marker is neither fused into a year nor ignored.

    Values are compared as strings, never as binary floats.  Signs and units
    are checked separately by the repair guard.
    """
    keys: list[str] = []
    index, size = 0, len(text)
    while index < size:
        kind = _numeral_kind(text[index])
        if kind is None:
            index += 1
            continue
        end = index + 1
        if kind == "marker":
            while end < size and _numeral_kind(text[end]) == "marker":
                end += 1
            keys.append(text[index:end])
            index = end
            continue
        # A figure: digits and forms, with a single "." or "," between them.
        while end < size:
            if _numeral_kind(text[end]) in ("digit", "form"):
                end += 1
            elif (
                text[end] in ".,"
                and end + 1 < size
                and _numeral_kind(text[end + 1]) in ("digit", "form")
            ):
                end += 2
            else:
                break
        run = text[index:end]
        ascii_run = "".join(
            str(unicodedata.decimal(c)) if c.isdecimal() else c for c in run
        )
        if all(c.isdecimal() or c in ".," for c in run):
            leading = _starts_with_decimal_point(text, index)
            keys.append(_canonical_number(ascii_run, leading))
        else:
            keys.append(ascii_run)
        index = end
    return tuple(keys)


def numeric_keys(text: str) -> set[str]:
    """Canonical numeric values appearing in ``text`` as a set.

    English grouped thousands, decimal spellings and digits in other scripts
    are normalized; composite numeric forms and malformed grouping stay
    distinct.  This public set view is retained for compatibility.  Repair
    also checks the ordered sequence so swapping two figures is rejected.
    """
    return set(_numeric_sequence(text))


#: Tokens that carry polarity or modality: dropping or adding one reverses or
#: hardens a statement while barely moving any lexical similarity score.
#: English defaults; replace wholesale for another language via
#: ``Policy.polarity_tokens``.
DEFAULT_POLARITY_TOKENS: frozenset[str] = frozenset(
    {
        # negation
        "not", "no", "never", "cannot", "nor", "none", "neither", "without",
        "unable", "fail", "fails", "failed", "except", "unless", "nothing",
        "cease", "ceased", "decline", "declined", "absent", "lack", "lacks",
        # modality -- hardening "may" into "will" is the same class of edit
        "may", "might", "could", "would", "should", "will", "shall", "must",
        "likely", "unlikely", "possible", "expects", "expect", "believes",
        "believe", "anticipates", "anticipate", "guarantees", "guarantee",
        # Small, symmetric set of meaning reversals and scale words.
        "less", "more", "minimum", "maximum", "insufficient", "sufficient",
        "inability", "ability", "increase", "increased", "decrease",
        "decreased", "higher", "lower",
    }
)

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_HYPHENATED_LINE_BREAK_RE = re.compile(r"(?<=[^\W\d_])-\r?\n[ \t]*(?=[^\W\d_])")


def _guard_normalized(text: str) -> NormalizedText:
    """Project guard text while retaining offsets into the original source."""
    projected = nfkc(map_typography(unescape_entities(NormalizedText.identity(text))))
    kept = tuple(
        index for index, char in enumerate(projected.text)
        if unicodedata.category(char) != "Cf" and char != "\u034f"
    )
    return NormalizedText(
        "".join(projected.text[index] for index in kept),
        tuple(projected.offsets[index] for index in kept),
        tuple(projected.ends[index] for index in kept),
        projected.original,
    )


def _guard_projection(text: str) -> str:
    """Project text through verifier folds and ignore invisible format marks."""
    return _guard_normalized(text).text


def polarity_sequence(
    text: str, watched: frozenset[str] = DEFAULT_POLARITY_TOKENS
) -> tuple[str, ...]:
    """Watched words in order after guard normalization."""
    projected = _HYPHENATED_LINE_BREAK_RE.sub("", _guard_projection(text))
    projected = re.sub(r"(?i)\b([a-z]+)n['\u2019]t\b", r"\1 not", projected)
    return tuple(word for word in _WORD_RE.findall(projected.lower()) if word in watched)


def polarity_profile(
    text: str, watched: frozenset[str] = DEFAULT_POLARITY_TOKENS
) -> dict[str, int]:
    """Count the polarity/modality tokens in ``text``.

    Unlike figures, polarity is not safe to check one-directionally.  A model
    that *drops* a "not" asserts the opposite of the source while sharing
    almost every token with it, so the comparison has to be an equality over
    the aligned region and its clause rather than a subset test.  HTML entity
    and typography layout folds match the verifier's treatment of soft
    hyphens and zero-width characters.
    """
    # The verifier ignores layout characters such as soft hyphens.  Reading
    # raw text here would split "un\u00adlikely" into "un" + "likely" and make
    # the polarity guard disagree with the verifier about the same source.
    counts: dict[str, int] = {}
    for word in polarity_sequence(text, watched):
        counts[word] = counts.get(word, 0) + 1
    return counts


def polarity_token_supported(token: str) -> bool:
    """Whether a custom watched word can be emitted by ``polarity_profile``."""
    if not isinstance(token, str) or not token:
        return False
    lowered = token.lower()
    return bool(_WORD_RE.fullmatch(lowered)) and _guard_projection(token).lower() == lowered


def trim_span(source: str, start: int, end: int, reach: int = 48) -> tuple[int, int]:
    """Tidy a span's edges without changing what it asserts.

    A local alignment ends wherever the score peaked, which is regularly in
    the middle of a parenthetical: ``($10.0 million`` is where the aligner
    stopped, and the bracket it dropped is exactly what marked the figure
    negative.  So an unbalanced bracket is **extended** to its partner when
    one is within ``reach`` characters, and only trimmed when it is not.
    Trimming first would silently turn a loss into a profit.
    """
    while start < end and source[start] in _TRIM_LEADING:
        # A leading decimal point is part of the number, not edge punctuation.
        # Use the same contextual rule as the number parser: "No.5" is not
        # the standalone decimal ".5".
        if (
            source[start] == "."
            and start + 1 < end
            and source[start + 1].isdecimal()
            and _starts_with_decimal_point(source, start + 1)
        ):
            break
        start += 1
    while end > start and source[end - 1] in _TRIM_TRAILING:
        end -= 1

    for _ in range(4):
        opens = sum(1 for c in source[start:end] if c in _OPENERS)
        closes = sum(1 for c in source[start:end] if c in _CLOSERS)
        if opens == closes:
            break
        if opens > closes:
            closer = min(
                (source.find(c, end, min(len(source), end + reach)) for c in _CLOSERS),
                key=lambda p: p if p >= 0 else 1 << 30,
            )
            if closer >= 0 and closer < 1 << 30:
                end = closer + 1
                continue
            if source[start] in _OPENERS:
                start += 1
                continue
        else:
            opener = max(
                source.rfind(c, max(0, start - reach), start) for c in _OPENERS
            )
            if opener >= 0:
                start = opener
                continue
            if source[end - 1] in _CLOSERS:
                end -= 1
                continue
        break
    return start, end


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


def tokenize(text: str) -> list[Token]:
    """Split into comparison tokens, keeping source offsets.

    Numbers keep their internal separators (``$10.0`` -> ``10.0``) so that
    scale and precision survive tokenization, and a leading decimal stays one
    token (``.5``), so it cannot align with ``5``.  Punctuation is kept as
    separate tokens so that a lost parenthesis costs alignment score rather
    than vanishing silently.
    """
    return [
        Token(match.group(0), match.start(), match.end())
        for match in _TOKEN_RE.finditer(text)
    ]


def _require_int(name: str, value: object, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("{} must be an integer, not {!r}".format(name, value))
    if value < minimum:
        raise ValueError("{} must be >= {}, not {}".format(name, minimum, value))


def _require_real(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise TypeError("{} must be a number, not {!r}".format(name, value))
    try:
        result = float(value)  # type: ignore[arg-type]
    except OverflowError:
        raise ValueError("{} is too large".format(name)) from None
    if not math.isfinite(result):
        raise ValueError("{} must be finite, not {!r}".format(name, value))
    return result


@dataclass(frozen=True)
class AlignmentParams:
    """Every knob the aligner has.  All of them end up in the run manifest.

    Validated on construction: ``seed_ngram`` and ``max_regions`` are integers
    >= 1, ``region_pad_tokens`` an integer >= 0, ``match_score`` a finite
    number > 0, ``mismatch_score``, ``gap_open`` and ``gap_extend`` finite
    numbers <= 0 (a positive penalty would reward mismatches and gaps),
    ``coverage_weight`` a finite number in [0, 1], and ``case_sensitive`` a
    bool.  Scores are stored as floats, so ``2`` and ``2.0`` are one
    configuration with one fingerprint.
    """

    seed_ngram: int = 3
    match_score: float = 2.0
    mismatch_score: float = -1.0
    gap_open: float = -2.0
    gap_extend: float = -0.5
    max_regions: int = 24
    region_pad_tokens: int = 12
    #: Weight on token coverage when blending into the final similarity.  The
    #: remainder is carried by the normalized alignment score.  The reference
    #: implementation this replaces used 0.65 / 0.35 over a different pair of
    #: statistics; the split is kept configurable because it trades recall of
    #: paraphrase against precision on reordered text.
    coverage_weight: float = 0.65
    case_sensitive: bool = False

    def __post_init__(self) -> None:
        _require_int("seed_ngram", self.seed_ngram, 1)
        _require_int("max_regions", self.max_regions, 1)
        _require_int("region_pad_tokens", self.region_pad_tokens, 0)
        match_score = _require_real("match_score", self.match_score)
        if match_score <= 0.0:
            raise ValueError("match_score must be > 0, not {}".format(match_score))
        penalties = {}
        for name in ("mismatch_score", "gap_open", "gap_extend"):
            penalties[name] = _require_real(name, getattr(self, name))
            if penalties[name] > 0.0:
                raise ValueError("{} must be <= 0, not {}".format(name, penalties[name]))
        coverage_weight = _require_real("coverage_weight", self.coverage_weight)
        if not 0.0 <= coverage_weight <= 1.0:
            raise ValueError(
                "coverage_weight must be in [0, 1], not {}".format(coverage_weight)
            )
        if not isinstance(self.case_sensitive, bool):
            raise TypeError(
                "case_sensitive must be a bool, not {!r}".format(self.case_sensitive)
            )
        object.__setattr__(self, "match_score", match_score)
        object.__setattr__(self, "coverage_weight", coverage_weight)
        for name, value in penalties.items():
            object.__setattr__(self, name, value)

    def as_dict(self) -> dict[str, object]:
        return {
            "seed_ngram": self.seed_ngram,
            "match_score": self.match_score,
            "mismatch_score": self.mismatch_score,
            "gap_open": self.gap_open,
            "gap_extend": self.gap_extend,
            "max_regions": self.max_regions,
            "region_pad_tokens": self.region_pad_tokens,
            "coverage_weight": self.coverage_weight,
            "case_sensitive": self.case_sensitive,
        }


@dataclass(frozen=True)
class Alignment:
    """The best source span found for a claim."""

    score: float                 # blended similarity in [0, 1]
    coverage: float              # fraction of claim tokens matched
    alignment_score: float       # normalized Smith-Waterman score in [0, 1]
    start: int                   # character offset into the source
    end: int
    text: str                    # the source span itself, verbatim

    def as_dict(self) -> dict[str, object]:
        # Full precision: a threshold calibrated on exported scores must make
        # the same decision as the raw score it is deployed against.  Round
        # only for display.
        return {
            "score": self.score,
            "coverage": self.coverage,
            "alignment_score": self.alignment_score,
            "start": self.start,
            "end": self.end,
            "text": self.text,
        }


class SourceIndex:
    """Reusable k-gram index over one source document.

    Building the index once per document and querying it per claim is what
    keeps the cost proportional to shared content rather than to corpus size;
    a document with two hundred extracted quotations is tokenized once.
    """

    def __init__(
        self,
        source: str,
        params: AlignmentParams = AlignmentParams(),
        projection: NormalizedText | None = None,
    ) -> None:
        self.source = source
        self.params = params
        self.projection = projection or NormalizedText.identity(source)
        if self.projection.original != source:
            raise ValueError("alignment projection must map to the supplied source")
        self.tokens = tokenize(self.projection.text)
        self._keys = [self._key(token.text) for token in self.tokens]
        self._index: dict[tuple[str, ...], list[int]] = {}
        k = params.seed_ngram
        for position in range(len(self._keys) - k + 1):
            gram = tuple(self._keys[position : position + k])
            self._index.setdefault(gram, []).append(position)

    def _key(self, text: str) -> str:
        # Align English decimal spellings as the numeric guard already does.
        # Only an entire numeric token qualifies: Q3 and 3 remain distinct.
        if text and (text[0].isdecimal() or text[0] == "."):
            sequence = _numeric_sequence(text)
            if len(sequence) == 1 and all(char.isdecimal() or char in ".," for char in text):
                return "\x00number:" + sequence[0]
        return text if self.params.case_sensitive else text.casefold()

    def _seed_regions(self, claim_keys: Sequence[str]) -> list[tuple[int, int]]:
        """Cluster seed hits by alignment diagonal, best-supported first."""
        k = self.params.seed_ngram
        if len(claim_keys) < k:
            # Too short to seed: fall back to single-token hits so that short
            # quotations are not silently unlocatable.
            hits: list[tuple[int, int]] = []
            wanted = set(claim_keys)
            for position, key in enumerate(self._keys):
                if key in wanted:
                    hits.append((position, 0))
        else:
            hits = []
            for offset in range(len(claim_keys) - k + 1):
                gram = tuple(claim_keys[offset : offset + k])
                for position in self._index.get(gram, ()):
                    hits.append((position, offset))
        if not hits:
            return []

        # Group by diagonal (source position - claim position). A contiguous
        # quotation, however long, sits on a single diagonal; edits scatter it
        # across neighbours, so adjacent diagonals are merged.
        diagonals: dict[int, list[tuple[int, int]]] = {}
        for position, offset in hits:
            diagonals.setdefault(position - offset, []).append((position, offset))

        ranked = sorted(diagonals.items(), key=lambda item: -len(item[1]))
        regions: list[tuple[int, int]] = []
        for _diagonal, members in ranked[: self.params.max_regions]:
            positions = [position for position, _ in members]
            pad = self.params.region_pad_tokens
            lo = max(0, min(positions) - pad)
            hi = min(len(self.tokens), max(positions) + len(claim_keys) + pad)
            regions.append((lo, hi))

        # Merge overlapping regions so the same text is not aligned twice.
        regions.sort()
        merged: list[tuple[int, int]] = []
        for lo, hi in regions:
            if merged and lo <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        return merged

    def best_span(self, claim: str) -> Alignment | None:
        """Locate the span of source that best explains ``claim``."""
        claim_tokens = tokenize(claim)
        if not claim_tokens or not self.tokens:
            return None
        claim_keys = [self._key(token.text) for token in claim_tokens]

        regions = self._seed_regions(claim_keys)
        if not regions:
            return None

        best: Alignment | None = None
        for lo, hi in regions:
            window = self._keys[lo:hi]
            result = _smith_waterman(claim_keys, window, self.params)
            if result is None:
                continue
            raw_score, window_start, window_end, matched = result
            token_lo = lo + window_start
            token_hi = lo + window_end
            if token_hi <= token_lo:
                continue
            start, end = trim_span(
                self.projection.text,
                self.tokens[token_lo].start,
                self.tokens[token_hi - 1].end,
            )
            if end <= start:
                continue
            start, end = self.projection.source_span(start, end)
            start, end = trim_span(self.source, start, end)
            if end <= start:
                continue

            coverage = matched / len(claim_keys)
            # Perfect self-alignment scores match_score per claim token; that
            # is the ceiling the raw score is measured against.
            ceiling = self.params.match_score * len(claim_keys)
            alignment_score = max(0.0, min(1.0, raw_score / ceiling)) if ceiling else 0.0
            weight = self.params.coverage_weight
            blended = weight * coverage + (1.0 - weight) * alignment_score

            if best is None or blended > best.score:
                best = Alignment(
                    score=blended,
                    coverage=coverage,
                    alignment_score=alignment_score,
                    start=start,
                    end=end,
                    text=self.source[start:end],
                )
        return best


def _smith_waterman(
    query: Sequence[str], target: Sequence[str], params: AlignmentParams
) -> tuple[float, int, int, int] | None:
    """Affine-gap local alignment over token sequences.

    Returns ``(score, target_start, target_end, matched_tokens)`` for the
    single best local alignment, or ``None`` when nothing aligns.  Only two
    rows are held at a time.  Each of the three states (match, gap in target,
    gap in query) carries its own traceback start and match count, so the
    returned region and count belong to the path that produced the score --
    including paths through extended gaps -- without storing the full matrix.
    """
    n, m = len(query), len(target)
    if n == 0 or m == 0:
        return None

    neg = float("-inf")
    # main[j] = best score of an alignment ending with query[i]~target[j]
    prev_main = [0.0] * (m + 1)
    prev_start = [0] * (m + 1)
    prev_hits = [0] * (m + 1)
    # gap in target (query token unmatched): moves down a row
    prev_gap_t = [neg] * (m + 1)
    prev_gap_t_start = [0] * (m + 1)
    prev_gap_t_hits = [0] * (m + 1)

    best_score = 0.0
    best_start = 0
    best_end = 0
    best_hits = 0

    for i in range(1, n + 1):
        main = [0.0] * (m + 1)
        start = [0] * (m + 1)
        hits = [0] * (m + 1)
        gap_t = [neg] * (m + 1)
        gap_t_start = [0] * (m + 1)
        gap_t_hits = [0] * (m + 1)
        # gap in query (target token unmatched): moves right along the row
        gap_q = [neg] * (m + 1)
        gap_q_start = [0] * (m + 1)
        gap_q_hits = [0] * (m + 1)
        q = query[i - 1]
        for j in range(1, m + 1):
            is_match = q == target[j - 1]
            sub = params.match_score if is_match else params.mismatch_score

            opened = prev_main[j] + params.gap_open
            extended = prev_gap_t[j] + params.gap_extend
            if opened >= extended:
                gap_t[j], gap_t_start[j], gap_t_hits[j] = opened, prev_start[j], prev_hits[j]
            else:
                gap_t[j] = extended
                gap_t_start[j], gap_t_hits[j] = prev_gap_t_start[j], prev_gap_t_hits[j]

            opened = main[j - 1] + params.gap_open
            extended = gap_q[j - 1] + params.gap_extend
            if opened >= extended:
                gap_q[j], gap_q_start[j], gap_q_hits[j] = opened, start[j - 1], hits[j - 1]
            else:
                gap_q[j] = extended
                gap_q_start[j], gap_q_hits[j] = gap_q_start[j - 1], gap_q_hits[j - 1]

            diagonal = prev_main[j - 1] + sub
            score = max(0.0, diagonal, gap_t[j], gap_q[j])
            main[j] = score

            if score == 0.0:
                start[j] = j
                hits[j] = 0
            elif score == diagonal:
                start[j] = prev_start[j - 1] if prev_main[j - 1] > 0 else j - 1
                hits[j] = (prev_hits[j - 1] if prev_main[j - 1] > 0 else 0) + (
                    1 if is_match else 0
                )
            elif score == gap_t[j]:
                start[j] = gap_t_start[j]
                hits[j] = gap_t_hits[j]
            else:
                start[j] = gap_q_start[j]
                hits[j] = gap_q_hits[j]

            if score > best_score:
                best_score = score
                best_start = start[j]
                best_end = j
                best_hits = hits[j]

        prev_main, prev_start, prev_hits = main, start, hits
        prev_gap_t, prev_gap_t_start, prev_gap_t_hits = gap_t, gap_t_start, gap_t_hits

    if best_score <= 0.0:
        return None
    return best_score, best_start, best_end, best_hits
