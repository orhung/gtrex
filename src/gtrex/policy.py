"""The verification policy: every assumption, named and fingerprinted.

The finding that motivates this package is that a measured grounding rate is
not a property of a model's output alone.  For fixed extractions it depends on
the verification policy: which normalizations the verifier applied, how it
treated ellipses and contiguity, and which tier it counted as grounded.  The
published number usually does not say which.

The response is not to pick the one true policy -- there isn't one, because
whether casing or punctuation carries meaning is a property of the domain.
The response is to make the policy a first-class, serializable,
content-addressed object that travels with the data.  A grounding rate
reported without its :attr:`Policy.fingerprint` is not a reproducible claim.

The fingerprint is a digest of this *configuration* -- including the
specification of every normalization step, with its parameters -- plus
:data:`VERIFIER_REVISION`, which is bumped whenever the code changes a verdict
or a repair decision for an unchanged configuration.  It is not a hash of the
implementation: report it together with the package version and the Unicode
database version, which the run manifest records.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
import numbers
import warnings
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Literal, Mapping

from .align import (
    DEFAULT_POLARITY_TOKENS,
    SCORER_REVISION,
    AlignmentParams,
    polarity_token_supported,
)
from .normalize import LADDERS, Ladder

EllipsisPolicy = Literal["reject", "fragments", "ignore"]
RepairMode = Literal["off", "substitute", "annotate"]
SalvagePolicy = Literal["off", "longest_grounded"]

SCHEMA_VERSION = "gtrex/policy/2"
#: Schemas that load through :meth:`Policy.from_dict` with a migration.
LEGACY_SCHEMAS = frozenset({"groundcheck/policy/1", "gtrex/policy/1"})
#: Bumped whenever the code changes a verdict or a repair decision for an
#: unchanged configuration.  Part of the fingerprint.  Revision 2 (gtrex
#: 0.1.0a2): normalized matches may not split one character's expansion,
#: fractions no longer fuse with adjacent digits, short ellipsis fragments
#: count, and leading decimals are read as numbers.  Revision 3 checks
#: polarity in the enclosing source clause, reads layout-folded words and
#: preserves decimal points at alignment boundaries.  Revision 4 checks
#: compatibility-folded polarity words, entity-safe clause context, signed
#: Unicode decimal figures and figure order; CLI source and calibration
#: validation also become stricter. Revision 5 separates declared markers,
#: aligns canonical numeric spellings, and narrows/extends repair guards.
#: Revision 6 requires lexical boundaries on accepted spans by default and
#: adds a declared fold for Unicode hyphen variants in built-in ladders.
#: Revision 7 (gtrex 1.1.0): in ``substitute`` mode, only a claim grounded at
#: a sound tier is normalized to the source's characters without the
#: threshold and guards; a claim grounded only at an unsound tier goes through
#: the alignment stage like any other near miss.
VERIFIER_REVISION = 7
#: The substitution threshold a repair uses when the policy sets none and no
#: calibration is supplied.  It is the hand-picked value of an earlier
#: pipeline and was never calibrated: on another corpus it bounds nothing.
#: Calibrate one with ``gtrex calibrate`` where the repair rate matters.
DEFAULT_REPAIR_THRESHOLD = 0.65
#: The name this value had before 1.1.0, when repairing without a threshold
#: was an error.  Kept as an alias.
LEGACY_REPAIR_THRESHOLD = DEFAULT_REPAIR_THRESHOLD

_ELLIPSIS_POLICIES = ("reject", "fragments", "ignore")
_REPAIR_MODES = ("off", "substitute", "annotate")
_SALVAGE_POLICIES = ("off", "longest_grounded")
_SWITCHES = (
    "allow_unsound", "require_contiguous", "numeric_guard", "polarity_guard",
    "match_boundaries",
)
_SCORER_ID = "gtrex.align.seeded_smith_waterman"
#: The default vocabulary of verifier revisions 2 to 4 (0.1.0a2 to 0.1.0a4).
#: 0.1.0a5 added the direction and scale words; 1.0.0 adds "higher" and
#: "lower".  A policy file from 0.1.0b1 to 0.1.0b4 stores its vocabulary in
#: full, so it loads unchanged, with its own fingerprint.
_PREVIOUS_DEFAULT_POLARITY_TOKENS = DEFAULT_POLARITY_TOKENS - frozenset({
    "less", "more", "minimum", "maximum", "insufficient", "sufficient",
    "inability", "ability", "increase", "increased", "decrease", "decreased",
    "higher", "lower",
})
_A5_DEFAULT_POLARITY_TOKENS = DEFAULT_POLARITY_TOKENS - frozenset({"higher", "lower"})


def _freeze_json(value: Any, path: str) -> Any:
    """Deep-copy ``value`` into read-only, JSON-compatible form."""
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("{} keys must be strings, not {!r}".format(path, key))
            frozen[key] = _freeze_json(item, "{}.{}".format(path, key))
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(
            _freeze_json(item, "{}[{}]".format(path, index)) for index, item in enumerate(value)
        )
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(
                "{} must be finite; JSON has no NaN or Infinity, not {!r}".format(path, value)
            )
        return value
    raise TypeError(
        "{} must be JSON-compatible (object, array, string, number, bool or null), "
        "not {}".format(path, type(value).__name__)
    )


def _thaw_json(value: Any) -> Any:
    """A detached, mutable copy of a value frozen by :func:`_freeze_json`."""
    if isinstance(value, Mapping):
        return {key: _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value


def _digest(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _check_choice(name: str, value: object, choices: tuple[str, ...]) -> None:
    if value not in choices:
        raise ValueError("{} must be one of {}, not {!r}".format(name, choices, value))


@dataclass(frozen=True, eq=False)
class Policy:
    """A complete, reproducible description of what "grounded" means here.

    :param ladder_name: which built-in ladder to use (``default`` or
        ``strict``), or any other name for a custom :attr:`ladder`.  A custom
        ladder may not borrow a built-in name.
    :param marker_pattern: regex for layout markers the upstream parser
        injected into the text (heading sentinels, cell delimiters).  These are
        replaced by spaces before comparison.  Leaving this unset when the parser does
        inject markers is the single most common cause of an artificially low
        grounding rate.  Applies to the built-in ladders; a custom ladder
        declares its own marker transform step.
    :param accept_through: the loosest tier whose containment still counts as
        grounded.  Defaults to the last sound tier of the ladder.  Setting it
        to an unsound tier requires :attr:`allow_unsound`.
    :param allow_unsound: opt in to counting unsound tiers as grounded.  Off by
        default, because the tiers that collide are exactly the ones that make
        a corpus look best.
    :param ellipsis_policy: how *verification* treats a claim containing
        ``...`` that is not found verbatim (an ellipsis the source itself
        contains is just text).  ``reject`` treats it as non-verbatim outright;
        ``fragments`` checks each fragment separately and records how many were
        found, without calling the stitched whole contiguous; ``ignore`` treats
        the ellipsis as ordinary characters.  It governs the verdict, not the
        repair cascade, which may still substitute a located span.
    :param min_fragment_tokens: fragments shorter than this are too generic to
        count as evidence ("the Company", "we believe").  They are still
        counted, as fragments that could not be verified.
    :param repair_mode: ``off`` verifies only; ``substitute`` replaces a
        near-miss claim with the source span itself; ``annotate`` keeps the
        model's text and attaches the located span.  Both repairing modes use
        a substitution threshold.
    :param repair_threshold: minimum blended similarity for a repair, compared
        as ``score >= threshold``.  ``None`` (the default) means the repair
        uses :data:`DEFAULT_REPAIR_THRESHOLD` (0.65), an uncalibrated value,
        and records that it did.  The field stays ``None`` so that the
        fingerprint distinguishes an unset threshold from a chosen or
        calibrated one: calibrate with :func:`gtrex.conformal.calibrate_risk`
        (``gtrex calibrate``) or set it explicitly.
    :param require_contiguous: whether an accepted span must be one contiguous
        run of source text.  Turning this off admits stitched evidence.
    :param match_boundaries: require a located quote to start and end at lexical
        boundaries.  This prevents a digit prefix from certifying a different
        number and a partial word from certifying a different term.  Disable
        explicitly to reproduce historical substring behavior.
    :param numeric_guard: refuse to substitute when the claim contains a
        number that the located span does not.  Similarity is a poor proxy for
        meaning around figures: "Operating loss was $100 million" scores 0.75
        against "Operating loss was ($10.0 million)" because five of six
        tokens agree.  On by default.  It is a partial check, not a proof of
        faithfulness: it checks common scale words and figure order, but does
        not parse physical units or all financial sign conventions.
    :param polarity_guard: refuse to substitute when the claim and the located
        span disagree about negation or modality.  A dropped "not" reverses a
        statement while leaving lexical similarity almost untouched.  Unlike
        the numeric guard this is an *equality* test.  Also a partial check:
        it does not resolve every moved negation or syntactic scope.
    :param polarity_tokens: the watched vocabulary, or ``None`` for the English
        default.  Replace it wholesale for another language, using single
        words the guard's tokenizer can recognize.  The resolved vocabulary
        is part of the fingerprint.
    :param min_repair_coverage: minimum fraction of claim tokens matched by
        alignment before substitution, independent of the blended score.
    :param max_source_expansion: maximum source-span tokens divided by claim
        tokens.  Prevents filling an elided quote with omitted source text.
    :param alignment: every parameter of the aligner that scores repairs.
    :param ladder: a custom ladder built from registered transforms.
    :param upstream: provenance the caller wants sealed into the fingerprint
        -- prompt hash, schema hash, model identity, parser version.  Two runs
        that differ in any of these are not poolable, and the fingerprint says
        so.  Deep-copied and stored read-only; values must be JSON-compatible.
    :param salvage_policy: ``off`` (default) never rescues a fragment of a
        spliced quotation; ``longest_grounded`` keeps the longest fragment that
        verifies on its own, recording what it discarded.  Salvage is not
        calibrated by the repair threshold.
    :param migrated_from: set by :meth:`from_dict` when a legacy policy is
        migrated: the schema and fingerprint it was written with.  Recorded in
        the serialized policy, but not part of the fingerprint.
    """

    ladder_name: str = "default"
    marker_pattern: str | None = None
    accept_through: str | None = None
    allow_unsound: bool = False
    ellipsis_policy: EllipsisPolicy = "fragments"
    min_fragment_tokens: int = 8
    repair_mode: RepairMode = "substitute"
    repair_threshold: float | None = None
    require_contiguous: bool = True
    match_boundaries: bool = True
    numeric_guard: bool = True
    polarity_guard: bool = True
    min_repair_coverage: float = 0.7
    max_source_expansion: float = 1.5
    polarity_tokens: tuple[str, ...] | None = None
    alignment: AlignmentParams = field(default_factory=AlignmentParams)
    ladder: Ladder | None = None
    upstream: Mapping[str, Any] = field(default_factory=dict)
    salvage_policy: SalvagePolicy = "off"
    migrated_from: Mapping[str, Any] | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.ladder_name, str) or not self.ladder_name:
            raise ValueError("ladder_name must be a non-empty string")
        for name in ("marker_pattern", "accept_through"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise TypeError("{} must be a string or None, not {!r}".format(name, value))
        for name in _SWITCHES:
            value = getattr(self, name)
            if not isinstance(value, bool):
                raise TypeError("{} must be a bool, not {!r}".format(name, value))
        _check_choice("ellipsis_policy", self.ellipsis_policy, _ELLIPSIS_POLICIES)
        _check_choice("repair_mode", self.repair_mode, _REPAIR_MODES)
        _check_choice("salvage_policy", self.salvage_policy, _SALVAGE_POLICIES)
        if isinstance(self.min_fragment_tokens, bool) or not isinstance(
            self.min_fragment_tokens, int
        ):
            raise TypeError("min_fragment_tokens must be an integer")
        if self.min_fragment_tokens < 1:
            raise ValueError("min_fragment_tokens must be >= 1")
        if self.repair_threshold is not None:
            if isinstance(self.repair_threshold, bool) or not isinstance(
                self.repair_threshold, numbers.Real
            ):
                raise TypeError("repair_threshold must be a number in [0, 1] or None")
            try:
                threshold = float(self.repair_threshold)
            except OverflowError:
                raise ValueError("repair_threshold must be in [0, 1] or None") from None
            if not (math.isfinite(threshold) and 0.0 <= threshold <= 1.0):
                raise ValueError("repair_threshold must be in [0, 1] or None")
            object.__setattr__(self, "repair_threshold", threshold)
        for name, lower, upper in (
            ("min_repair_coverage", 0.0, 1.0),
            ("max_source_expansion", 1.0, float("inf")),
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, numbers.Real):
                raise TypeError("{} must be a finite number".format(name))
            value = float(value)
            if not math.isfinite(value) or not lower <= value <= upper:
                raise ValueError("{} must be in [{}, {}]".format(name, lower, upper))
            object.__setattr__(self, name, value)
        if self.polarity_tokens is not None:
            if isinstance(self.polarity_tokens, (str, Mapping)):
                raise TypeError("polarity_tokens must be a sequence of words")
            tokens = tuple(self.polarity_tokens)
            if not all(isinstance(token, str) and token for token in tokens):
                raise TypeError("polarity_tokens must be non-empty strings")
            unusable = [token for token in tokens if not polarity_token_supported(token)]
            if unusable:
                raise ValueError(
                    "polarity_tokens entries must be single words the guard can match; "
                    "unsupported: {!r}".format(unusable)
                )
            object.__setattr__(self, "polarity_tokens", tokens)
        if not isinstance(self.alignment, AlignmentParams):
            raise TypeError("alignment must be an AlignmentParams")
        if self.ladder is not None and not isinstance(self.ladder, Ladder):
            raise TypeError("ladder must be a Ladder or None")
        # Freeze the provenance deeply: a policy whose fingerprint could be
        # changed by mutating a nested value after the fact is not a record of
        # anything.
        if not isinstance(self.upstream, Mapping):
            raise TypeError("upstream must be a mapping")
        object.__setattr__(self, "upstream", _freeze_json(self.upstream, "upstream"))
        if self.migrated_from is not None:
            if not isinstance(self.migrated_from, Mapping):
                raise TypeError("migrated_from must be a mapping or None")
            object.__setattr__(
                self, "migrated_from", _freeze_json(self.migrated_from, "migrated_from")
            )

        ladder = self._build_ladder()
        spec = ladder.spec()  # raises for unregistered transforms
        if self.accept_through is not None:
            if self.accept_through not in ladder.names():
                raise ValueError(
                    "accept_through={!r} is not a tier of this ladder {}".format(
                        self.accept_through, list(ladder.names())
                    )
                )
            index = ladder.index_of(self.accept_through)
            if not ladder.tiers[index].sound and not self.allow_unsound:
                raise ValueError(
                    "accept_through={!r} is an unsound tier; pass "
                    "allow_unsound=True to count it as grounded. Reason: {}".format(
                        self.accept_through, ladder.tiers[index].rationale
                    )
                )
        elif not ladder.sound_names():
            raise ValueError("ladder has no sound tiers and accept_through is unset")
        object.__setattr__(self, "_ladder", ladder)
        object.__setattr__(self, "_ladder_spec", spec)
        object.__setattr__(self, "_fingerprint", _digest(self._identity()))
        if (
            self.allow_unsound
            and self.repair_mode == "substitute"
            and not (self.numeric_guard and self.polarity_guard)
        ):
            warnings.warn(
                "this policy accepts an unsound tier, substitutes, and has the numeric "
                "or polarity guard off: a repair can store source text whose figures "
                "or negation differ from the claim. Use repair_mode='off' or "
                "'annotate', or keep both guards on.",
                UserWarning,
                stacklevel=3,
            )

    def _build_ladder(self) -> Ladder:
        if self.ladder is None:
            factory = LADDERS.get(self.ladder_name)
            if factory is None:
                raise ValueError(
                    "unknown ladder {!r}; choose from {}, or pass a custom ladder=".format(
                        self.ladder_name, sorted(LADDERS)
                    )
                )
            return factory(self.marker_pattern)
        if self.ladder_name in LADDERS:
            builtin = LADDERS[self.ladder_name](self.marker_pattern)
            if self.ladder.identity() != builtin.identity():
                raise ValueError(
                    "ladder_name={!r} names a built-in ladder, but the ladder supplied "
                    "is a different one; give a custom ladder its own name (for "
                    "example 'custom') so it is never mistaken for the built-in "
                    "one".format(self.ladder_name)
                )
        elif self.marker_pattern is not None:
            raise ValueError(
                "marker_pattern applies to the built-in ladders; a custom ladder "
                "declares its own marker transform in its first tier"
            )
        return self.ladder

    def __eq__(self, other: object) -> bool:
        # Two policies are equal when they are the same configuration, which
        # is what the fingerprint digests; equality and hashing then agree
        # (upstream values 1 and 1.0 are different JSON, so different
        # policies).
        if not isinstance(other, Policy):
            return NotImplemented
        return self._fingerprint == other._fingerprint  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash(self._fingerprint)  # type: ignore[attr-defined]

    def __reduce__(self) -> tuple[Any, ...]:
        # Pickle and deep-copy through the constructor, so the copy is
        # validated and frozen like the original (a read-only mapping cannot
        # be pickled as it stands).
        values = {f.name: getattr(self, f.name) for f in dataclasses.fields(self)}
        values["upstream"] = _thaw_json(self.upstream)
        if self.migrated_from is not None:
            values["migrated_from"] = _thaw_json(self.migrated_from)
        return (_restore_policy, (values,))

    def watched_polarity(self) -> frozenset[str]:
        """The polarity vocabulary in force for this policy."""
        if self.polarity_tokens is None:
            return DEFAULT_POLARITY_TOKENS
        return frozenset(token.lower() for token in self.polarity_tokens)

    # -- ladder ----------------------------------------------------------
    def resolved_ladder(self) -> Ladder:
        return self._ladder  # type: ignore[attr-defined]

    def acceptance_index(self) -> int:
        """Index of the loosest tier that still counts as grounded."""
        ladder = self.resolved_ladder()
        if self.accept_through is not None:
            return ladder.index_of(self.accept_through)
        return ladder.index_of(ladder.sound_names()[-1])

    # -- serialization ---------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        """A detached, JSON-compatible description of the whole policy."""
        ladder = self.resolved_ladder()
        document: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "verifier_revision": VERIFIER_REVISION,
            "ladder_name": self.ladder_name,
            "ladder": copy.deepcopy(self._ladder_spec),  # type: ignore[attr-defined]
            "marker_pattern": self.marker_pattern,
            "accept_through": ladder.tiers[self.acceptance_index()].name,
            "allow_unsound": self.allow_unsound,
            "ellipsis_policy": self.ellipsis_policy,
            "min_fragment_tokens": self.min_fragment_tokens,
            "repair_mode": self.repair_mode,
            "repair_threshold": self.repair_threshold,
            "salvage_policy": self.salvage_policy,
            "require_contiguous": self.require_contiguous,
            "match_boundaries": self.match_boundaries,
            "numeric_guard": self.numeric_guard,
            "polarity_guard": self.polarity_guard,
            "min_repair_coverage": self.min_repair_coverage,
            "max_source_expansion": self.max_source_expansion,
            "polarity_tokens": sorted(self.watched_polarity()),
            "alignment": self.alignment.as_dict(),
            "upstream": _thaw_json(self.upstream),
        }
        if self.migrated_from is not None:
            document["migrated_from"] = _thaw_json(self.migrated_from)
        return document

    def _identity(self) -> dict[str, Any]:
        """What the fingerprint digests: everything but documentation and lineage."""
        document = self.as_dict()
        document.pop("migrated_from", None)
        document["ladder"] = [
            {key: value for key, value in tier.items() if key != "rationale"}
            for tier in document["ladder"]
        ]
        return document

    @property
    def fingerprint(self) -> str:
        """Content address of this configuration.

        Short enough to print in a table, long enough that two policies with
        the same fingerprint are the same configuration under the same
        verifier revision.  It digests every field, including each
        normalization step's registered id, version and parameters; tier
        rationales and :attr:`migrated_from` are recorded but not digested.
        Report it next to every grounding rate, together with the package
        version and the Unicode database version.
        """
        return self._fingerprint  # type: ignore[attr-defined]

    @property
    def scorer_fingerprint(self) -> str:
        """Identity of the similarity score, including its index projection."""
        return _digest(
            {
                "scorer": _SCORER_ID,
                "scorer_revision": SCORER_REVISION,
                "alignment": self.alignment.as_dict(),
                "index_projection": self._ladder_spec[0]["steps"],
            }
        )

    @property
    def pre_threshold_fingerprint(self) -> str:
        """Identity of everything a calibrated threshold depends on, except itself.

        The configuration without ``repair_threshold``: which claims reach
        the alignment stage (the ladder, the ellipsis, salvage and repair
        modes -- a stitched claim the policy accepts stops at verification
        except in ``substitute`` mode -- and the
        salvage settings), how they are scored, which guards apply, and the
        upstream provenance of the claims.  A calibration is bound to this,
        so it cannot be bound circularly to the threshold it produced.
        """
        document = self._identity()
        del document["repair_threshold"]
        document["scorer_revision"] = SCORER_REVISION
        return _digest({"pre_threshold": document})

    def identities(self) -> dict[str, Any]:
        """Every identity a manifest or calibration refers to."""
        return {
            "fingerprint": self.fingerprint,
            "pre_threshold_fingerprint": self.pre_threshold_fingerprint,
            "scorer_fingerprint": self.scorer_fingerprint,
            "verifier_revision": VERIFIER_REVISION,
            "scorer_revision": SCORER_REVISION,
        }

    def with_threshold(self, threshold: float) -> "Policy":
        """Return a copy carrying a calibrated acceptance threshold."""
        return replace(self, repair_threshold=threshold)

    def to_json(self, indent: int = 2) -> str:
        document = self.as_dict()
        document["fingerprint"] = self.fingerprint
        return json.dumps(document, indent=indent, sort_keys=True)

    # -- loading ---------------------------------------------------------
    @staticmethod
    def _kwargs(document: Mapping[str, Any], keys: set[str]) -> dict[str, Any]:
        kwargs: dict[str, Any] = {key: document[key] for key in keys if key in document}
        if "alignment" in kwargs:
            alignment = kwargs["alignment"]
            if not isinstance(alignment, Mapping):
                raise ValueError("alignment must be an object, not {!r}".format(alignment))
            allowed = {f.name for f in dataclasses.fields(AlignmentParams)}
            unknown = set(alignment) - allowed
            if unknown:
                raise ValueError("unknown alignment parameters: {}".format(sorted(unknown)))
            kwargs["alignment"] = AlignmentParams(**alignment)
        tokens = kwargs.get("polarity_tokens")
        if tokens == "<default>":
            kwargs["polarity_tokens"] = None
        elif tokens is not None and not isinstance(tokens, list):
            raise TypeError("polarity_tokens must be a list of words, not {!r}".format(tokens))
        elif isinstance(tokens, list):
            if not all(isinstance(token, str) for token in tokens):
                raise TypeError("polarity_tokens must be strings")
            resolved = frozenset(token.lower() for token in tokens)
            kwargs["polarity_tokens"] = (
                None if resolved == DEFAULT_POLARITY_TOKENS else tuple(tokens)
            )
        return kwargs

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "Policy":
        """Rebuild a policy from its serialized form.

        Unknown keys and unknown schemas are rejected rather than ignored:
        silently dropping a field that used to change a verdict is how a policy
        stops meaning what its fingerprint says it means.  A stored fingerprint
        must match the rebuilt policy.  A serialized ladder is rebuilt from its
        transform specifications; a built-in ladder name whose serialized
        ladder differs from the built-in one is refused, never replaced.
        Policies written by gtrex 0.1.0a1 (``gtrex/policy/1``) or by
        ``groundcheck`` load through an explicit migration with a warning,
        because their fingerprint cannot be reproduced.
        Policies from gtrex 0.1.0a2 through 0.1.0a5 (schema 2, verifier
        revisions 2 through 5) migrate only after checking their stored
        fingerprint, and receive a new one.
        """
        if not isinstance(document, Mapping):
            raise TypeError("a policy document must be a JSON object")
        schema = document.get("schema", SCHEMA_VERSION)
        if schema in LEGACY_SCHEMAS:
            return cls._from_legacy(document, schema)
        if schema != SCHEMA_VERSION:
            raise ValueError(
                "unsupported policy schema {!r}; this version reads {!r}".format(
                    schema, sorted({SCHEMA_VERSION, *LEGACY_SCHEMAS})
                )
            )
        fields = {f.name for f in dataclasses.fields(cls)} - {"ladder", "migrated_from"}
        structural = {"schema", "fingerprint", "verifier_revision", "ladder", "migrated_from"}
        allowed = fields | structural
        unknown = set(document) - allowed
        if unknown:
            raise ValueError("unknown policy fields: {}".format(sorted(unknown)))
        revision = document.get("verifier_revision", VERIFIER_REVISION)
        if revision in (2, 3, 4, 5, 6):
            return cls._from_previous_revision(document, revision)
        if revision != VERIFIER_REVISION:
            raise ValueError(
                "policy was written for verifier revision {}, this version is "
                "revision {}; its verdicts and fingerprint are not reproducible "
                "here".format(revision, VERIFIER_REVISION)
            )
        kwargs = cls._kwargs(document, fields)
        name = kwargs.get("ladder_name", "default")
        if document.get("ladder") is not None:
            rebuilt = Ladder.from_spec(document["ladder"])
            if name in LADDERS:
                builtin = LADDERS[name](kwargs.get("marker_pattern"))
                if rebuilt.identity() != builtin.identity():
                    raise ValueError(
                        "the serialized ladder differs from the built-in ladder {!r}; "
                        "refusing to substitute the built-in one for it".format(name)
                    )
            else:
                kwargs["ladder"] = rebuilt
        elif name not in LADDERS:
            raise ValueError(
                "ladder_name {!r} is not built in, and the document has no serialized "
                "'ladder' to rebuild it from".format(name)
            )
        if document.get("migrated_from") is not None:
            kwargs["migrated_from"] = document["migrated_from"]
        policy = cls(**kwargs)
        stored = document.get("fingerprint")
        if stored is not None and stored != policy.fingerprint:
            raise ValueError(
                "stored fingerprint {} does not match this policy ({}); the file "
                "was edited or written by a different version".format(
                    stored, policy.fingerprint
                )
            )
        return policy

    @classmethod
    def _from_previous_revision(
        cls, document: Mapping[str, Any], revision: int
    ) -> "Policy":
        """Migrate a complete revision 2-6 policy after its old digest checks.

        Revisions 2-5 (0.1.0a2-a5) also take the later defaults those versions
        lacked.  Revision 6 (0.1.0b1-1.0.0) already has every current field, so
        its fields are kept exactly as written and only the revision changes.
        """
        if document.get("schema") != SCHEMA_VERSION:
            raise ValueError(
                "verifier revision {} requires schema {!r}".format(revision, SCHEMA_VERSION)
            )
        described = document.get("ladder")
        if described is None:
            raise ValueError(
                "revision {} policy is missing its serialized ladder".format(revision)
            )
        # The old digest covered all fields except lineage and tier rationales.
        old_identity = {
            key: copy.deepcopy(value)
            for key, value in document.items()
            if key not in {"fingerprint", "migrated_from"}
        }
        try:
            old_identity["ladder"] = [
                {key: value for key, value in tier.items() if key != "rationale"}
                for tier in described
            ]
        except (AttributeError, TypeError):
            raise ValueError(
                "revision {} policy has a malformed ladder".format(revision)
            ) from None
        recorded = document.get("fingerprint")
        if not isinstance(recorded, str) or not recorded:
            raise ValueError(
                "revision {} policy is missing its stored fingerprint".format(revision)
            )
        if recorded != _digest(old_identity):
            raise ValueError(
                "revision {} policy's stored fingerprint does not match its fields".format(
                    revision
                )
            )
        updated = dict(document)
        updated["verifier_revision"] = VERIFIER_REVISION
        if revision < 6:
            updated["match_boundaries"] = True
            historical_tokens = frozenset(updated.get("polarity_tokens") or ())
            if historical_tokens in {
                _PREVIOUS_DEFAULT_POLARITY_TOKENS,
                _A5_DEFAULT_POLARITY_TOKENS,
            }:
                updated["polarity_tokens"] = sorted(DEFAULT_POLARITY_TOKENS)
        name = updated.get("ladder_name", "default")
        if name in LADDERS and revision < 6:
            # Authenticate the historical built-in ladder, then use its new
            # hyphen-folding step and (for pre-a5 files) marker separators.
            current = LADDERS[name](updated.get("marker_pattern")).spec()
            historical = copy.deepcopy(current)
            for tier in historical:
                tier["steps"] = [
                    step for step in tier["steps"]
                    if step["op"] != "fold_hyphen_variants"
                ]
            if revision < 5 and updated.get("marker_pattern"):
                historical[0]["steps"][0]["op"] = "strip_markers"
            old_steps = [
                {key: value for key, value in tier.items() if key != "rationale"}
                for tier in described
            ]
            expected_steps = [
                {key: value for key, value in tier.items() if key != "rationale"}
                for tier in historical
            ]
            if old_steps != expected_steps:
                raise ValueError(
                    "revision {} policy's ladder differs from the historical built-in {!r}"
                    .format(revision, name)
                )
            updated["ladder"] = current
        updated.pop("fingerprint", None)
        lineage: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "verifier_revision": revision,
            "fingerprint": recorded,
        }
        if document.get("migrated_from") is not None:
            lineage["previous_migration"] = document["migrated_from"]
        updated["migrated_from"] = lineage
        policy = cls.from_dict(updated)
        written_by = "0.1.0a{}".format(revision) if revision < 6 else "0.1.0b1-1.0.0"
        warnings.warn(
            "loaded a gtrex {} policy (verifier revision {}) and re-fingerprinted it "
            "under verifier revision {} ({} -> {}); grounding and repair decisions can "
            "differ. Recalibrate thresholds under the new policy before deployment.".format(
                written_by, revision, VERIFIER_REVISION, recorded, policy.fingerprint
            ),
            UserWarning,
            stacklevel=2,
        )
        return policy

    @classmethod
    def _from_legacy(cls, document: Mapping[str, Any], schema: str) -> "Policy":
        known = {
            "ladder_name", "marker_pattern", "accept_through", "allow_unsound",
            "ellipsis_policy", "min_fragment_tokens", "repair_mode",
            "repair_threshold", "require_contiguous", "numeric_guard",
            "polarity_guard", "polarity_tokens", "alignment", "upstream",
        }
        ignorable = {"schema", "ladder", "fingerprint", "verifier_revision"}
        removed = {"max_claim_tokens"} if schema == "groundcheck/policy/1" else set()
        unknown = set(document) - known - ignorable - removed
        if unknown:
            raise ValueError("unknown policy fields: {}".format(sorted(unknown)))
        name = document.get("ladder_name", "default")
        if name not in LADDERS:
            raise ValueError(
                "a legacy {!r} policy with ladder {!r} cannot be migrated: the "
                "transforms of a custom ladder were never recorded".format(schema, name)
            )
        described = document.get("ladder")
        if described is not None:
            builtin = LADDERS[name](document.get("marker_pattern"))
            try:
                recorded = [(tier["name"], tier["sound"]) for tier in described]
            except (TypeError, KeyError):
                raise ValueError(
                    "the legacy policy's ladder description is malformed"
                ) from None
            if recorded != [(tier.name, tier.sound) for tier in builtin.tiers]:
                raise ValueError(
                    "the legacy {!r} policy records a ladder that is not the built-in "
                    "{!r} ladder, and a custom ladder's transforms were never "
                    "recorded; it cannot be migrated".format(schema, name)
                )
        kwargs = cls._kwargs(document, known)
        if (
            frozenset(document.get("polarity_tokens") or ())
            == _PREVIOUS_DEFAULT_POLARITY_TOKENS
        ):
            kwargs["polarity_tokens"] = None
        kwargs["migrated_from"] = {
            "schema": schema,
            "fingerprint": document.get("fingerprint"),
            "verifier_revision": document.get("verifier_revision"),
        }
        policy = cls(**kwargs)
        clipped = (
            "claims are no longer clipped before verification; "
            if schema == "groundcheck/policy/1"
            else ""
        )
        warnings.warn(
            "loaded a legacy {!r} policy; it is re-fingerprinted under {!r} (fingerprint "
            "{} -> {}). Verdicts can differ from the version that wrote it: {}fragment "
            "salvage is now opt-in (salvage_policy='longest_grounded' restores it); and "
            "normalization boundaries, fraction folding, short ellipsis fragments and "
            "leading decimals are handled differently. The original identity is kept in "
            "migrated_from.".format(
                schema, SCHEMA_VERSION, document.get("fingerprint"), policy.fingerprint, clipped
            ),
            stacklevel=2,
        )
        return policy


def _restore_policy(values: dict[str, Any]) -> Policy:
    return Policy(**values)


#: A policy that counts only character-identical quotation.  Use it to report
#: the floor alongside whatever the working policy is; the gap between the two
#: is exactly the amount of the grounding rate that rests on normalization.
STRICT = Policy(
    ladder_name="strict",
    accept_through="exact",
    ellipsis_policy="reject",
    repair_mode="off",
)

#: The default verification policy.  It sets no substitution threshold, so a
#: repair under it uses :data:`DEFAULT_REPAIR_THRESHOLD` unless a calibration
#: or an explicit threshold is supplied.
DEFAULT = Policy()

#: The permissive configuration that published audits have reported as a
#: grounding rate.  Provided so the inflation can be measured, not endorsed.
#: It only verifies: its unsound tier and disabled guards would let a repair
#: store source text whose figures or negation differ from the claim.
PERMISSIVE = Policy(
    accept_through="skeleton",
    allow_unsound=True,
    ellipsis_policy="ignore",
    require_contiguous=False,
    numeric_guard=False,
    polarity_guard=False,
    repair_mode="off",
)
