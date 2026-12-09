"""The repair-and-reject cascade.

Verification alone leaves a pipeline with a pile of near-misses and no policy.
Models routinely return a quotation that is *almost* the source text: a
dropped parenthetical, a normalized number, an em dash typed as a hyphen, a
sentence shortened at the front.  Discarding all of it loses real evidence;
accepting it as a quotation is how a corpus ends up full of text that no
author ever wrote.

In ``substitute`` mode the cascade takes a third route.  When a claim is a
near-miss, it does not accept the model's wording -- it **locates the source
span and substitutes the source's own characters**.  The record then quotes
the document rather than the model, and the result keeps the model's original
wording next to both certificates.  A claim that cannot be located above
threshold is rejected.

    verify -> [fragment salvage, if opted in] -> locate-and-substitute -> reject

What each mode does:

========== ======================== =========================== ==========
mode       claim already grounded   near-miss above threshold   otherwise
========== ======================== =========================== ==========
off        kept as given            rejected                    rejected
annotate   kept as given            kept as given, with the     rejected
                                    located span as evidence
substitute replaced by the source's replaced by the located     rejected
           own characters           source span
========== ======================== =========================== ==========

Verification checks the whole claim; nothing is clipped before it is
compared.  Substitution, however, may store a source span *shorter* than the
claim -- the aligned region, or a salvaged fragment -- so a substituted
record's provenance is its ``after`` certificate, and the claim as given keeps
its own ``before`` certificate.  The substitution threshold is the one number
that decides how much paraphrase is tolerated.  When the policy sets none,
a repair uses :data:`~gtrex.policy.DEFAULT_REPAIR_THRESHOLD` (0.65), warns,
and records ``threshold_source="default"`` on every result; that value was
never calibrated.  Calibrate one (see :mod:`gtrex.conformal`) or set it
explicitly where the repair rate matters.

Normalization (a grounded claim rewritten to the source's characters) skips
the threshold and the guards, so it is allowed only from a *sound* tier.  A
claim that a policy grounds only at an unsound tier -- ``skeleton``, where a
changed figure can collide with the source -- is treated as a near miss.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
import warnings
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Sequence

from .align import (
    Alignment,
    _guard_normalized,
    _guard_projection,
    _numeric_sequence,
    numeric_keys,
    polarity_sequence,
    tokenize,
)
from .normalize import NormalizedText
from .policy import DEFAULT_REPAIR_THRESHOLD, Policy
from .verify import _ELLIPSIS_RE, _HAS_CONTENT_RE, Certificate, Verifier

#: Attached to every salvage, because what was dropped is not certified.
SALVAGE_CAVEAT = (
    "Only the kept fragment is certified. The discarded fragments, and any "
    "meaning or attribute of the original claim that depended on them, are not."
)

# A contrast such as ", but" can start an independent clause on either
# side of a match.  On the right, ", and" also starts a common new clause.
# On the left, ", and" needs an explicit new subject; a bare ", and" can
# instead introduce a parenthetical ("do not, and frankly, expect").
_LEFT_CLAUSE_JOIN_RE = re.compile(
    r"\s*(?:(?:but|yet|whereas)\b|and\s+(?:i|you|he|she|it|we|they|there|"
    r"the|a|an|this|that|these|those|our|their|its|his|her)\b)",
    re.I,
)
_RIGHT_CLAUSE_JOIN_RE = re.compile(r"\s*(?:and|but|or|yet|whereas)\b", re.I)
_ASCII_NUMBER_RUN_RE = re.compile(r"\.[0-9]+(?:[.,][0-9]+)*|[0-9]+(?:[.,][0-9]+)*")
_ENTITY_END_RE = re.compile(
    r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});$"
)
_INITIALISM_END_RE = re.compile(r"(?:\b[A-Za-z]\.){2,}$")
_TITLE_END_RE = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|vs|etc)\.$", re.I)
_PREFIX_NEGATIONS = frozenset({
    "not", "no", "never", "cannot", "nor", "none", "neither", "without",
    "unable", "unlikely", "fail", "fails", "failed", "unless", "nothing",
    "absent", "lack", "lacks",
})
_DIRECTION_TOKENS = frozenset({
    "less", "more", "minimum", "maximum", "insufficient", "sufficient",
    "inability", "ability", "increase", "increased", "decrease", "decreased",
    "higher", "lower",
})
_SCALE_WORD_RE = re.compile(r"\b(?:million|billion|thousand|trillion)\b", re.I)


def _signed_decimal_sequence(text: str) -> tuple[str, ...]:
    """Track adjacent unary signs after entity, typography and digit folding.

    A hyphen in a range such as ``2023-2024`` is not read as a sign.  Signs
    separated by currency symbols or whitespace remain outside this narrow
    check; numeric_keys still handles their magnitude.
    """
    projected = _guard_projection(text)
    projected = "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char
        for char in projected
    )
    result: list[str] = []
    for match in _ASCII_NUMBER_RUN_RE.finditer(projected):
        keys = numeric_keys(match.group())
        if len(keys) != 1:
            continue
        sign = ""
        start = match.start()
        if start and projected[start - 1] in "-+":
            before = projected[start - 2] if start > 1 else ""
            if not (before and (before.isalnum() or before in "._")):
                sign = projected[start - 1]
        elif re.search(r"\(\s*$", projected[:start]):
            # Financial statements use (3.5) and $(3.5) for negative 3.5.
            if re.match(r"\s*\)", projected[match.end():]):
                sign = "-"
        result.append(sign + next(iter(keys)))
    return tuple(result)


def _is_subsequence(claim: tuple[str, ...], source: tuple[str, ...]) -> bool:
    """Whether every claimed figure occurs in the same order in the span."""
    source_iter = iter(source)
    return all(any(item == wanted for item in source_iter) for wanted in claim)


@dataclass(frozen=True)
class Salvage:
    """Evidence from an opted-in fragment salvage.

    :param kept: the fragment as the model wrote it.
    :param certificate: its verification against the source.
    :param discarded: every other fragment with content, as the model wrote
        it, including any too short to verify.
    """

    kept: str
    certificate: Certificate
    discarded: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "kept": self.kept,
            "certificate": self.certificate.as_dict(),
            "discarded": list(self.discarded),
            "caveat": SALVAGE_CAVEAT,
        }


@dataclass(frozen=True)
class Repair:
    """The outcome of running one claim through the cascade.

    :param original: the claim exactly as the model produced it.
    :param text: the record's quotation after repair; ``None`` if rejected.
    :param action: accepted | normalized | salvaged | substituted | annotated
        | rejected.
    :param stage: which stage of the cascade decided it.
    :param before: the certificate of ``original``, as given.
    :param after: the certificate of ``text`` when it differs from
        ``original``; ``None`` when the text is unchanged or rejected.
    :param alignment: the located span, with its scores and text, when the
        alignment stage ran.
    :param salvage: the kept and discarded fragments, when salvage decided.
    :param threshold: the substitution threshold in force, when repair was on.
    :param threshold_source: ``"policy"`` when the policy set the threshold
        (by hand or from a calibration), ``"default"`` when the policy set none
        and :data:`~gtrex.policy.DEFAULT_REPAIR_THRESHOLD` was used.
    """

    original: str
    text: str | None
    action: str
    stage: str
    before: Certificate
    after: Certificate | None
    alignment: Alignment | None
    salvage: Salvage | None = None
    threshold: float | None = None
    threshold_source: str | None = None

    @property
    def accepted(self) -> bool:
        """Whether the record is retained.  Not the same as grounded."""
        return self.text is not None

    @property
    def changed(self) -> bool:
        return self.text is not None and self.text != self.original

    @property
    def certificate(self) -> Certificate:
        """The certificate of what the record now carries."""
        return self.after if self.after is not None else self.before

    @property
    def grounded(self) -> bool:
        """Whether the text the record carries is itself grounded.

        An annotation is retained for review, but its text is the model's
        wording, which did not verify: it is accepted and not grounded.
        """
        return self.accepted and self.certificate.grounded

    def as_dict(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "claim_original": self.original,
            "action": self.action,
            "stage": self.stage,
            "accepted": self.accepted,
            "grounded": self.grounded,
            "changed": self.changed,
            "before": self.before.as_dict(),
            "after": self.after.as_dict() if self.after is not None else None,
        }
        if self.alignment is not None:
            document["alignment"] = self.alignment.as_dict()
        if self.salvage is not None:
            document["salvage"] = self.salvage.as_dict()
        if self.threshold is not None:
            document["threshold"] = self.threshold
            document["threshold_source"] = self.threshold_source
        return document


class DefaultThresholdWarning(UserWarning):
    """A repair ran at the uncalibrated default threshold."""


class Repairer:
    """Runs the cascade for every claim against one source document."""

    def __init__(self, source: str, policy: Policy = Policy()) -> None:
        # The policy keeps an unset threshold as None, so its fingerprint
        # still says that nobody chose one; the threshold in force and where
        # it came from are recorded on every result instead.
        self.threshold: float | None = None
        self.threshold_source: str | None = None
        if policy.repair_mode != "off":
            if policy.repair_threshold is None:
                self.threshold = DEFAULT_REPAIR_THRESHOLD
                self.threshold_source = "default"
                warnings.warn(
                    "no repair_threshold set; repairing at the default {}, which was "
                    "never calibrated. Calibrate one with `gtrex calibrate` "
                    "(gtrex.conformal.calibrate_risk) or set it explicitly.".format(
                        DEFAULT_REPAIR_THRESHOLD
                    ),
                    DefaultThresholdWarning,
                    stacklevel=2,
                )
            else:
                self.threshold = policy.repair_threshold
                self.threshold_source = "policy"
        self.source = source
        self.policy = policy
        self.verifier = Verifier(source, policy)
        self._guard_source: NormalizedText | None = None

    def _aligned_projection_text(self, alignment: Alignment) -> str:
        """The selected source span after the index's first-tier layout fold."""
        projection = self.verifier._projection(0)
        left = bisect_left(projection.offsets, alignment.start)
        right = bisect_right(projection.ends, alignment.end)
        return projection.text[left:right]

    def _numbers_agree(self, claim: str, alignment: Alignment) -> bool:
        """Every figure in the claim must also appear in the span.

        One-directional on purpose: a span that carries *more* figures than
        the claim is simply a wider quotation, which is safe.  A claim that
        carries a figure the span does not is a changed number.
        """
        if not self.policy.numeric_guard:
            return True
        # Scale words change a figure's magnitude even when the digits match.
        # A source may supply a unit omitted by a short claim, but a claimed
        # unit must be present verbatim in the selected span.
        claimed_scales = set(_SCALE_WORD_RE.findall(claim.lower()))
        source_scales = set(_SCALE_WORD_RE.findall(alignment.text.lower()))
        if not claimed_scales <= source_scales:
            return False
        if not numeric_keys(claim) <= numeric_keys(alignment.text):
            return False
        claim_figures = _numeric_sequence(claim)
        span_figures = _numeric_sequence(alignment.text)
        if not _is_subsequence(claim_figures, span_figures):
            # In a wrapped fixed-width table, a value can appear visually at
            # the row end while the parser emits it before the wrapped label.
            # Relax only the order of identical multisets within one row.
            table_row = (
                "\n" in alignment.text
                and re.search(r" {3,}\S", alignment.text) is not None
                and "\n" not in claim
            )
            if not table_row or Counter(claim_figures) != Counter(span_figures):
                return False
        # A local alignment can start immediately after a unary minus and
        # otherwise turn source "-5%" into a stored quotation saying "5%".
        candidate = alignment.text
        if self._guard_source is None:
            self._guard_source = _guard_normalized(self.source)
        projection = self._guard_source
        # Ends remain sorted through the offset-preserving transforms. This
        # finds the previous meaningful character even after an arbitrarily
        # long run of ignorable format marks or an HTML entity.
        prefix_end = bisect_right(projection.ends, alignment.start)
        prefix = projection.text[max(0, prefix_end - 2):prefix_end]
        if prefix and prefix[-1] in "-+":
            before = prefix[-2] if len(prefix) > 1 else ""
            if not (before and (before.isalnum() or before in "._")):
                candidate = prefix[-1] + candidate
        claim_signed = _signed_decimal_sequence(claim)
        span_signed = _signed_decimal_sequence(candidate)
        if _is_subsequence(claim_signed, span_signed):
            return True
        return bool(
            "\n" in alignment.text
            and re.search(r" {3,}\S", alignment.text)
            and "\n" not in claim
            and Counter(claim_signed) == Counter(span_signed)
        )

    @staticmethod
    def _clause_break(source: str, position: int, *, left_edge: bool) -> bool:
        """A conservative clause edge, except a decimal/grouping separator."""
        char = source[position]
        if char not in ".!?;:,":
            return False
        if char == ";" and _ENTITY_END_RE.search(source[max(0, position - 40):position + 1]):
            return False
        if char in ".," and position + 1 < len(source) and source[position + 1].isdecimal():
            return False
        if char == ".":
            if _INITIALISM_END_RE.search(source[max(0, position - 16):position + 1]):
                return False
            if _TITLE_END_RE.search(source[max(0, position - 12):position + 1]):
                return False
            following = position + 1
            while following < len(source) and source[following].isspace():
                following += 1
            # A period inside an abbreviation such as "e.g. under" is not a
            # sentence edge. Ambiguous lowercase continuations stay inside
            # the inspected context, causing a conservative rejection.
            if following < len(source) and source[following].islower():
                return False
        if char == ",":
            # A comma around "in fact" or another parenthetical does not
            # end the clause: "do not, in fact, expect" still carries "not".
            # A coordinator starts a new clause and keeps an unrelated later
            # "may" from deciding an earlier quotation.
            join = _LEFT_CLAUSE_JOIN_RE if left_edge else _RIGHT_CLAUSE_JOIN_RE
            return bool(join.match(source, position + 1))
        return True

    def _polarity_context(self, alignment: Alignment) -> str:
        """The source clause before and through an aligned span.

        Local alignment can begin *after* "do not" and return only "expect
        growth".  Checking just that returned span loses the negation.  Clause
        punctuation bounds the extension so an unrelated neighboring clause
        need not decide the repair.
        """
        left = alignment.start
        left_brackets = 0
        while left > 0:
            char = self.source[left - 1]
            if char in ")]":
                left_brackets += 1
            elif char in "([" and left_brackets:
                left_brackets -= 1
            elif not left_brackets and self._clause_break(
                self.source, left - 1, left_edge=True
            ):
                break
            left -= 1
        return self.source[left:alignment.end]

    def _polarity_agrees(self, claim: str, alignment: Alignment) -> bool:
        """The claim and its source clause must have the same watched words.

        Equality, not containment: the damaging edit is a *dropped* negation,
        which leaves the claim a near-perfect lexical match for a span that
        says the opposite.
        """
        if not self.policy.polarity_guard:
            return True
        watched = self.policy.watched_polarity()
        directional = watched & _DIRECTION_TOKENS
        core = watched - directional
        expected = polarity_sequence(claim, core)
        if expected != polarity_sequence(alignment.text, core):
            return False
        # Direction words in an expanded span can belong to material the
        # model omitted. Require the model's direction words in source order,
        # while allowing the source to carry additional ones.
        if not _is_subsequence(
            polarity_sequence(claim, directional),
            polarity_sequence(alignment.text, directional),
        ):
            return False
        context = self._polarity_context(alignment)
        prefix = context[: -len(alignment.text)]
        # Only nearby *negative* words before a clipped match are relevant.
        # Modals and scale words in a surrounding sentence otherwise cause
        # false blocks from unrelated context.
        words = list(re.finditer(r"[^\W\d_]+", prefix))
        nearby_prefix = prefix[words[-12].start():] if len(words) >= 12 else prefix
        nearby = nearby_prefix + alignment.text
        negative = watched & _PREFIX_NEGATIONS
        return polarity_sequence(claim, negative) == polarity_sequence(
            nearby, negative
        )

    def _longest_grounded_fragment(self, claim: str) -> Salvage | None:
        """Salvage the longest fragment that is itself a verbatim quotation.

        A model that joins two genuine clauses with an ellipsis may not have
        fabricated anything; it may have over-quoted.  But what it joined
        might also have qualified or contradicted the kept clause, which is
        why salvage is opt-in and records every fragment it discarded.
        """
        parts = [
            part.strip() for part in _ELLIPSIS_RE.split(claim) if _HAS_CONTENT_RE.search(part)
        ]
        best: tuple[int, str, Certificate] | None = None
        for index, part in enumerate(parts):
            length = len(tokenize(part))
            if length < self.policy.min_fragment_tokens:
                continue
            certificate = self.verifier.verify(part)
            if not (certificate.grounded and certificate.contiguous):
                continue
            if best is None or length > len(tokenize(best[1])):
                best = (index, part, certificate)
        if best is None:
            return None
        index, part, certificate = best
        discarded = tuple(p for i, p in enumerate(parts) if i != index)
        return Salvage(kept=part, certificate=certificate, discarded=discarded)

    def repair(self, claim: str) -> Repair:
        result = self._repair(claim)
        if self.threshold is None:
            return result
        return replace(result, threshold=self.threshold, threshold_source=self.threshold_source)

    def _repair(self, claim: str) -> Repair:
        policy = self.policy
        mode = policy.repair_mode
        before = self.verifier.verify(claim)

        if before.verdict == "degenerate":
            return Repair(claim, None, "rejected", "verify", before, None, None)

        # Stage 1 -- the claim as given is grounded under the policy.  Only
        # substitute mode rewrites it, and only to one contiguous source span:
        # a stitched claim has no single span, so in substitute mode it goes
        # on through the cascade like any other near-miss.
        if before.grounded and mode != "substitute":
            return Repair(claim, claim, "accepted", "verify", before, None, None)
        if (
            before.grounded
            and before.tier_sound
            and before.contiguous
            and before.span_text is not None
        ):
            # Store the source's own characters even on a match: at any tier
            # past `exact` the model's spelling differs from the document's,
            # and the record should carry the document's.  Only a sound tier
            # may skip the threshold and guards: an unsound one (`skeleton`)
            # collides on changed figures, so such a claim is a near miss.
            text = before.span_text
            if text == claim:
                return Repair(claim, text, "accepted", "verify", before, None, None)
            return Repair(
                claim, text, "normalized", "verify", before, self.verifier.verify(text), None
            )

        if mode == "off":
            return Repair(claim, None, "rejected", "verify", before, None, None)

        # Stage 2 -- salvage a genuine clause out of a spliced quotation, only
        # when the policy opts in.  The alignment threshold does not calibrate
        # this stage.
        if policy.salvage_policy == "longest_grounded" and before.had_ellipsis:
            salvage = self._longest_grounded_fragment(claim)
            if salvage is not None:
                if mode == "annotate":
                    return Repair(
                        claim, claim, "annotated", "fragment_salvage",
                        before, None, None, salvage,
                    )
                text = salvage.certificate.span_text or salvage.kept
                return Repair(
                    original=claim,
                    text=text,
                    action="salvaged",
                    stage="fragment_salvage",
                    before=before,
                    after=self.verifier.verify(text),
                    alignment=None,
                    salvage=salvage,
                )

        # Stage 3 -- locate the source span and substitute it.
        threshold = self.threshold
        assert threshold is not None  # set by __init__ whenever repair is on
        alignment = self.verifier.index.best_span(claim)

        # The guards are consulted only for spans the threshold would have
        # accepted. A claim already below threshold is rejected on score, and
        # reporting it as guard-blocked would credit the guards with work the
        # threshold did -- which matters, because the whole argument for
        # having them is that they catch what no threshold can.
        if alignment is not None and alignment.score >= threshold:
            # Two edits defeat similarity scoring outright, so they are checked
            # rather than thresholded. Both would produce a record that is
            # verbatim source text and still does not say what the model said
            # -- strictly worse than a rejection, because nothing downstream
            # can detect it.  The checks are partial, not a proof of
            # faithfulness.
            blocked = None
            if not self._numbers_agree(claim, alignment):
                blocked = "numeric_guard"      # a changed magnitude or adjacent sign
            elif not self._polarity_agrees(claim, alignment):
                blocked = "polarity_guard"     # a dropped or added negation
            elif (
                alignment.coverage < policy.min_repair_coverage
                or len(tokenize(self._aligned_projection_text(alignment)))
                > len(tokenize(claim)) * policy.max_source_expansion
            ):
                blocked = "span_guard"         # stitched or over-expanded span
            elif not self.verifier._span_has_lexical_boundaries(
                alignment.start, alignment.end
            ):
                blocked = "boundary_guard"    # do not retain a clipped source token
            if blocked:
                return Repair(claim, None, "rejected", blocked, before, None, alignment)
            if mode == "annotate":
                # Keep the model's wording but attach the located span, for
                # callers who must not alter the extraction record.  Its
                # retention is not a grounding verdict: `before` still says
                # the wording did not verify.
                return Repair(claim, claim, "annotated", "alignment", before, None, alignment)
            after = self.verifier.verify(alignment.text)
            if not after.grounded:
                return Repair(
                    claim, None, "rejected", "post_verify", before, after, alignment
                )
            return Repair(
                original=claim,
                text=alignment.text,
                action="substituted",
                stage="alignment",
                before=before,
                after=after,
                alignment=alignment,
            )

        # Stage 4 -- reject.  A rejected claim is not a hallucination; it is a
        # claim this policy will not vouch for.
        return Repair(claim, None, "rejected", "alignment", before, None, alignment)


def repair(claim: str, source: str, policy: Policy = Policy()) -> Repair:
    """One-shot convenience wrapper."""
    return Repairer(source, policy).repair(claim)


def repair_all(
    claims: Sequence[str], source: str, policy: Policy = Policy()
) -> list[Repair]:
    """Run the cascade over many claims sharing one source document."""
    repairer = Repairer(source, policy)
    return [repairer.repair(claim) for claim in claims]


# --------------------------------------------------------------------------
# The change record: what a rewritten claim gained or lost, word by word.
# --------------------------------------------------------------------------

# What a number token of the aligner's tokenizer starts with.
_NUMBER_START_RE = re.compile(r"\.?[0-9]")
# White space next to a "." or "," that stands between two digits.
_SEPARATOR_SPACING_RE = re.compile(r"(?<=[0-9])\s*([.,])\s*(?=[0-9])")


def _change_words(projected: str) -> list[str]:
    """The words of a projected text, case-folded.

    A word is a run of letters and digits.  A combining mark belongs to the
    letter it follows: a vowel sign or a tone mark stays inside its word, and
    an accent written as a mark of its own is the letter that carries it.  An
    apostrophe between two letters or digits belongs to the word.
    """
    text = unicodedata.normalize("NFC", projected.casefold())
    size = len(text)
    words: list[str] = []
    current: list[str] = []
    for index, char in enumerate(text):
        if char.isalnum() or (current and unicodedata.category(char)[0] == "M"):
            current.append(char)
        elif char == "'" and current and index + 1 < size and text[index + 1].isalnum():
            current.append(char)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def _beside_a_figure(char: str) -> bool:
    """White space, a currency symbol or a percent sign."""
    return char.isspace() or char == "%" or unicodedata.category(char) == "Sc"


def _in_brackets(text: str, start: int, end: int) -> bool:
    """Whether the figure ``text[start:end]`` stands alone in parentheses.

    Beside the figure the brackets may hold white space, one currency symbol
    and one percent sign, each on either side of it.
    """
    size = len(text)
    left = start
    while left and _beside_a_figure(text[left - 1]):
        left -= 1
    right = end
    while right < size and _beside_a_figure(text[right]):
        right += 1
    if not (left and text[left - 1] == "(" and right < size and text[right] == ")"):
        return False
    beside = "".join((text[left:start] + text[end:right]).split())
    return beside.count("%") <= 1 and len(beside) - beside.count("%") <= 1


def _written_negative(text: str, start: int, end: int) -> bool:
    """Whether the figure ``text[start:end]`` is written as a negative amount.

    Either a minus sign stands directly before it (one currency symbol may
    stand between) and that sign does not follow a letter, a digit, ``.`` or
    ``_``, which would make it a hyphen or a range; or the figure sits in
    parentheses, where a currency symbol and a percent sign may sit too.
    """
    position = start
    if position and unicodedata.category(text[position - 1]) == "Sc":
        position -= 1
    if position and text[position - 1] == "-":
        before = text[position - 2] if position > 1 else ""
        if not (before and (before.isalnum() or before in "._")):
            return True
    return _in_brackets(text, start, end)


def _sign_window(text: str, start: int, end: int) -> str:
    """What the sign of the figure ``text[start:end]`` is read from, without spaces.

    The minus signs, brackets, currency symbols and percent signs around the
    figure, and what the first of them follows: a letter or digit, a ``.``, a
    ``_`` or none of these, which decides whether a minus sign is a hyphen.
    Two writings of a figure with the same window differ in spacing alone.
    """
    size = len(text)
    left = start
    while left and (text[left - 1] in "-(" or _beside_a_figure(text[left - 1])):
        left -= 1
    right = end
    while right < size and (text[right] == ")" or _beside_a_figure(text[right])):
        right += 1
    before = text[left - 1] if left else ""
    if before.isalnum():
        before = "a"
    elif before not in "._":
        before = ""
    return "{}{}0{}".format(
        before, "".join(text[left:start].split()), "".join(text[end:right].split())
    )


def _number_tokens(projected: str) -> list[tuple[str, bool, str]]:
    """The aligner's number tokens: the figure, whether it is written negative,
    and its sign window."""
    return [
        (
            token.text,
            _written_negative(projected, token.start, token.end),
            _sign_window(projected, token.start, token.end),
        )
        for token in tokenize(projected)
        if _NUMBER_START_RE.match(token.text)
    ]


def _numeric_punctuation_changed(claim: str, stored: str, same_words: bool) -> bool:
    """Whether a figure both projected texts share has another sign or separator.

    Spacing alone never counts.  Two texts that differ only in white space do
    not set the flag; a space next to a separator between two digits
    (``15, 240``) or next to a sign (``- 6``, ``-$ 8``) does not either.
    """
    if "".join(claim.split()) == "".join(stored.split()):
        return False
    left, right = _number_tokens(claim), _number_tokens(stored)
    if [token[0] for token in left] != [token[0] for token in right]:
        # A space next to a "." or "," between two digits makes two figures of
        # one for the tokenizer.  With those spaces closed up, the texts may
        # hold the same figures after all, and the signs are then read there.
        closed_left, closed_right = (
            _number_tokens(_SEPARATOR_SPACING_RE.sub(r"\1", text)) for text in (claim, stored)
        )
        if [token[0] for token in closed_left] == [token[0] for token in closed_right]:
            left, right = closed_left, closed_right
        elif same_words:
            # The same words, another separator: "1,234" against "1.234".
            return True
    left_figures = [token[0] for token in left]
    right_figures = [token[0] for token in right]
    if left_figures == right_figures:
        # Nothing to align: the figures are compared one by one.
        shared = list(zip(left, right, strict=True))
    else:
        matcher = difflib.SequenceMatcher(None, left_figures, right_figures, autojunk=False)
        shared = [
            (left[i1 + step], right[j1 + step])
            for tag, i1, i2, j1, _ in matcher.get_opcodes()
            if tag == "equal"
            for step in range(i2 - i1)
        ]
    # The same figure, another sign: "(1,234)" against "1,234".  When the sign
    # window is the same, the two differ in spacing alone.
    return any(
        one[1] != other[1] and one[2] != other[2] for one, other in shared
    )


def word_changes(claim: str, stored: str) -> dict[str, Any]:
    """What a repair changed, word by word, for ordering a review.

    Compares ``claim``, the quotation as the model gave it, with ``stored``,
    the text a repair put in its place (``Repair.original`` and
    ``Repair.text``).  Both go through the projection the repair guards read
    (entities decoded, typography and compatibility forms folded, format
    characters dropped) and are case-folded, so a curled apostrophe, a
    capital or a line break in place of a space is not a change.  A word is a
    run of letters and digits, with an apostrophe allowed inside it; a
    combining mark belongs to the letter it follows.

    The record has six keys, in this order:

    ``class``
        ``same_tokens`` when both texts have the same words in the same
        order; ``adds_only`` when the stored text only gained words;
        ``drops_only`` when it only lost words; ``mixed`` otherwise (a word
        replaced, words gained and lost, or words in another order).
    ``added``
        The words the stored text gained, in order.
    ``dropped``
        The words the stored text lost, in order.
    ``replaced``
        Pairs of a run of claim words and the stored run in its place.
    ``interior_fill``
        Whether words were gained *between* two runs the texts share, such
        as a qualifier inside a sentence or a figure in the middle of a table
        row.  Words gained only at the start or the end do not count.
    ``numeric_punctuation_changed``
        Whether a figure both texts share is written with another sign or
        separator: ``(1,234)`` against ``1,234``, ``-5%`` against ``5%``,
        ``1,234`` against ``1.234``.  Spacing alone does not count, next to a
        sign or a separator either.  Separators are compared only when the
        two word lists are equal, and signs only for a figure both texts
        write the same way.

    The classes follow this word rule, not the paper's grouping of
    substitutions by letters and digits with spacing removed: a restored
    grouping comma, a joined or split word or an added apostrophe is a
    replaced word, so the class is ``mixed``.  When a word recurs, the
    alignment can report a word gained and a word lost where one insertion
    would do.

    The record says which rewritten claims to read first.  It certifies
    nothing and takes no part in a repair decision: call it on a finished
    :class:`Repair`.  ``same_tokens`` does not mean the stored text is
    faithful, and ``interior_fill`` does not mean it is not.
    """
    claim_text, stored_text = _guard_projection(claim), _guard_projection(stored)
    left, right = _change_words(claim_text), _change_words(stored_text)
    opcodes: list[tuple[str, int, int, int, int]]
    if left == right:
        # Nothing to align.  The comparison below takes time that grows with
        # the square of how often a word recurs, and the same words in the
        # same order is the most common record.
        opcodes = []
    else:
        # autojunk would treat a word that recurs in a long quotation as noise
        # and report runs that are not the shortest description of the change.
        opcodes = difflib.SequenceMatcher(None, left, right, autojunk=False).get_opcodes()

    added: list[str] = []
    dropped: list[str] = []
    replaced: list[list[list[str]]] = []
    interior_fill = False
    for position, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag == "insert":
            added.extend(right[j1:j2])
            if (
                0 < position < len(opcodes) - 1
                and opcodes[position - 1][0] == "equal"
                and opcodes[position + 1][0] == "equal"
            ):
                interior_fill = True
        elif tag == "delete":
            dropped.extend(left[i1:i2])
        elif tag == "replace":
            replaced.append([left[i1:i2], right[j1:j2]])

    tags = {opcode[0] for opcode in opcodes} - {"equal"}
    if left == right:
        kind = "same_tokens"
    elif tags == {"insert"}:
        kind = "adds_only"
    elif tags == {"delete"}:
        kind = "drops_only"
    else:
        kind = "mixed"
    return {
        "class": kind,
        "added": added,
        "dropped": dropped,
        "replaced": replaced,
        "interior_fill": interior_fill,
        "numeric_punctuation_changed": _numeric_punctuation_changed(
            claim_text, stored_text, left == right
        ),
    }
