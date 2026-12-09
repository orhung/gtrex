"""Offset-preserving normalization ladder.

Every normalizer here is a *transducer*: it rewrites text while carrying an
index map back to the original character offsets.  That is what makes a
grounding certificate actionable.  A verifier that only reports offsets for
character-exact matches (the common case in practice) forces every downstream
consumer either to re-derive the span itself or to trust an unlocated claim.

Each tier also declares whether it is **sound**.  The flag is a recorded
assumption, not a proof: a sound tier forgives only differences that the
policy's author regards as presentation rather than content *in this domain*.
Whether that holds is a property of the domain -- case folding merges ``mW``
and ``MW`` -- which is why the flag and its rationale travel with the data.
An unsound tier collides even on ordinary text:

    "Operating loss was ($10.0 million)."  ->  operatinglosswas100million
    "Operating loss was $100 million."      ->  operatinglosswas100million

Both reduce to the same alphanumeric skeleton.  Containment under `skeleton`
is therefore a *diagnostic* -- useful for finding near-misses to review -- and
is never counted as grounding unless the caller explicitly opts in.

Every step of a tier is a registered :class:`Transform`: a named, versioned
operation with explicit parameters, so a ladder can be serialized, rebuilt and
fingerprinted by what it does rather than by what it is called.
"""

from __future__ import annotations

import html as _html
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence


@dataclass(frozen=True)
class NormalizedText:
    """Normalized text plus a map from each output char to a source offset.

    ``offsets[i]`` is the index in :attr:`original` that produced
    ``text[i]``.  It is monotonically non-decreasing.  ``ends[i]`` is the
    exclusive end of the source region that produced ``text[i]``, so a
    normalized slice ``[a, b)`` covers the original span
    ``[offsets[a], ends[b - 1])``.

    A rewrite attributes every character it emits to the whole source region
    it came from, so adjacent characters that share a region are the output
    of one rewrite (``¼`` -> one, fraction slash, four; ``ﬁ`` -> ``fi``;
    ``ß`` -> ``ss``).
    """

    text: str
    offsets: tuple[int, ...]
    ends: tuple[int, ...]
    original: str

    def __post_init__(self) -> None:
        if not (len(self.text) == len(self.offsets) == len(self.ends)):
            raise ValueError(
                "index map length {}/{} does not match text length {}".format(
                    len(self.offsets), len(self.ends), len(self.text)
                )
            )

    @classmethod
    def identity(cls, source: str) -> "NormalizedText":
        return cls(
            text=source,
            offsets=tuple(range(len(source))),
            ends=tuple(range(1, len(source) + 1)),
            original=source,
        )

    def source_span(self, start: int, end: int) -> tuple[int, int]:
        """Map a half-open normalized range onto the original string."""
        if start < 0 or end > len(self.text) or start > end:
            raise IndexError("normalized range [{}, {}) out of bounds".format(start, end))
        if start == end:
            at = self.offsets[start] if start < len(self.offsets) else len(self.original)
            return (at, at)
        return (self.offsets[start], self.ends[end - 1])

    def source_text(self, start: int, end: int) -> str:
        lo, hi = self.source_span(start, end)
        return self.original[lo:hi]

    def _same_region(self, left: int, right: int) -> bool:
        return (self.offsets[left], self.ends[left]) == (self.offsets[right], self.ends[right])

    def splits_region(self, start: int, end: int) -> bool:
        """Whether ``[start, end)`` begins or ends inside one rewrite's output.

        Such a range maps back to the whole original character while having
        matched only part of what it stands for: ``1`` taken out of ``¼``, or
        ``f`` out of ``ﬁ``.  A match with that shape is not a quotation.
        """
        if start >= end:
            return False
        if 0 < start < len(self.text) and self._same_region(start - 1, start):
            return True
        if 0 < end < len(self.text) and self._same_region(end - 1, end):
            return True
        return False


# --------------------------------------------------------------------------
# registered transforms
# --------------------------------------------------------------------------
# A transform maps each input character to zero or more output characters.
# Composing them keeps the index map anchored to the *original* string rather
# than to the previous stage, so offsets never drift.

Transducer = Callable[[NormalizedText], NormalizedText]

_PARAM_TYPES = (str, int, float, bool, type(None))


class Transform:
    """A named, versioned transducer that a policy can serialize.

    :param op: stable identifier, recorded in every serialized policy.
    :param version: bump it whenever the operation can produce different
        output for the same input and parameters.
    :param func: the transducer itself.
    :param params: the parameters ``func`` was built with (JSON scalars).

    Two transforms are equal when their op, version and parameters are, so a
    ladder's identity is what it does, not which Python object does it.  To
    be usable in a :class:`~gtrex.policy.Policy` a transform must also be
    registered with :func:`register_transform`, which is what lets
    :meth:`~gtrex.policy.Policy.from_dict` rebuild it.
    """

    __slots__ = ("_func", "_op", "_params", "_version")

    def __init__(
        self,
        op: str,
        version: int,
        func: Transducer,
        params: Mapping[str, Any] | None = None,
    ) -> None:
        if not isinstance(op, str) or not op:
            raise ValueError("transform op must be a non-empty string")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValueError("transform version must be an integer >= 1")
        if not callable(func):
            raise TypeError("transform func must be callable")
        items = dict(params or {})
        for key, value in items.items():
            if not isinstance(key, str) or not isinstance(value, _PARAM_TYPES):
                raise TypeError(
                    "transform parameters must be JSON scalars keyed by name, "
                    "not {!r}: {!r}".format(key, value)
                )
        self._op = op
        self._version = version
        self._func = func
        self._params = tuple(sorted(items.items()))

    @property
    def op(self) -> str:
        return self._op

    @property
    def version(self) -> int:
        return self._version

    @property
    def params(self) -> dict[str, Any]:
        return dict(self._params)

    def __call__(self, prev: NormalizedText) -> NormalizedText:
        return self._func(prev)

    def spec(self) -> dict[str, Any]:
        return {"op": self._op, "version": self._version, "params": dict(self._params)}

    def _key(self) -> tuple[Any, ...]:
        return (self._op, self._version, self._params)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Transform):
            return NotImplemented
        return self._key() == other._key() and _same_function(self._func, other._func)

    def __hash__(self) -> int:
        return hash(self._key())

    def __reduce__(self) -> tuple[Any, ...]:
        # Rebuilt from the registry, so a registered transform pickles and
        # deep-copies even when its function is a closure.  An unregistered
        # one is refused: rebuilding it from its name could substitute
        # another function.
        if not is_registered(self):
            raise TypeError("cannot pickle {!r}: it is not a registered transform".format(self))
        return (transform_from_spec, (self.spec(),))

    def __repr__(self) -> str:
        if self._params:
            args = ", ".join("{}={!r}".format(k, v) for k, v in self._params)
            return "Transform({}/{}: {})".format(self._op, self._version, args)
        return "Transform({}/{})".format(self._op, self._version)


def _same_function(left: Callable[..., Any], right: Callable[..., Any]) -> bool:
    """Whether two transducers are the same code with the same captured values.

    Two closures made by one factory call share a code object and differ
    only in what they captured, so they are compared by those.  Anything
    else must be the very same object.
    """
    if left is right:
        return True
    code = getattr(left, "__code__", None)
    if code is None or code is not getattr(right, "__code__", None):
        return False
    if getattr(left, "__defaults__", None) != getattr(right, "__defaults__", None):
        return False
    cells = [cell.cell_contents for cell in getattr(left, "__closure__", None) or ()]
    others = [cell.cell_contents for cell in getattr(right, "__closure__", None) or ()]
    try:
        return bool(cells == others)
    except Exception:  # pragma: no cover - exotic captured values
        return False


_REGISTRY: dict[str, tuple[int, Callable[..., Transform]]] = {}


def register_transform(op: str, version: int, factory: Callable[..., Transform]) -> None:
    """Make ``op`` loadable from a serialized policy.

    ``factory(**params)`` must return the :class:`Transform` with that op,
    version and parameters.  An op is registered once: re-registering it with
    another version or factory is refused, because a serialized policy would
    then load as something other than what it recorded.
    """
    existing = _REGISTRY.get(op)
    if existing is not None and existing != (version, factory):
        raise ValueError("transform op {!r} is already registered".format(op))
    _REGISTRY[op] = (version, factory)


def is_registered(step: object) -> bool:
    """Whether ``step`` is exactly what :func:`transform_from_spec` rebuilds.

    The op, version and parameters must match a registration, and so must
    the function: a transform that borrows a registered name for different
    code would otherwise share that name's fingerprint.
    """
    if not isinstance(step, Transform):
        return False
    entry = _REGISTRY.get(step.op)
    if entry is None or entry[0] != step.version:
        return False
    try:
        return entry[1](**step.params) == step
    except (TypeError, ValueError):
        return False


def transform_from_spec(spec: Mapping[str, Any]) -> Transform:
    """Rebuild a registered transform from its :meth:`Transform.spec`."""
    if not isinstance(spec, Mapping) or set(spec) != {"op", "version", "params"}:
        raise ValueError(
            "a transform spec has exactly op, version and params: {!r}".format(spec)
        )
    op, version, params = spec["op"], spec["version"], spec["params"]
    entry = _REGISTRY.get(op) if isinstance(op, str) else None
    if entry is None:
        raise ValueError(
            "unknown transform {!r}; register it with gtrex.normalize.register_transform "
            "before loading a policy that uses it".format(op)
        )
    if version != entry[0]:
        raise ValueError(
            "transform {!r} is version {} here, but the policy recorded version {}; "
            "its output may differ".format(op, entry[0], version)
        )
    if not isinstance(params, Mapping):
        raise ValueError("transform params must be an object, not {!r}".format(params))
    try:
        rebuilt = entry[1](**params)
    except TypeError as error:
        raise ValueError("bad parameters for transform {!r}: {}".format(op, error)) from None
    if rebuilt.spec() != {"op": op, "version": version, "params": dict(params)}:
        raise ValueError("transform {!r} did not rebuild to its recorded spec".format(op))
    return rebuilt


def _builtin(op: str, version: int, func: Transducer) -> Transform:
    transform = Transform(op, version, func)
    register_transform(op, version, lambda: transform)
    return transform


def _rebuild(
    prev: NormalizedText, pieces: Iterable[tuple[str, int, int]]
) -> NormalizedText:
    """Assemble a NormalizedText from (output_chunk, src_start, src_end) pieces.

    Offsets are taken from ``prev``'s map, so the result stays anchored to
    ``prev.original`` however deep the composition goes.

    A piece that reproduces ``prev.text[lo:hi]`` unchanged is a pass-through,
    and each of its characters keeps its own offset.  A piece whose text
    differs is a rewrite -- an entity resolving to one character, a whitespace
    run collapsing to a space -- and every character it emits is attributed to
    the whole source region that produced it.  Conflating the two is what
    makes a normalized offset point at the start of a paragraph instead of at
    the quoted words.
    """
    out: list[str] = []
    offs: list[int] = []
    ends: list[int] = []
    for chunk, lo, hi in pieces:
        if not chunk:
            continue
        if hi > lo and chunk == prev.text[lo:hi]:
            out.append(chunk)
            offs.extend(prev.offsets[lo:hi])
            ends.extend(prev.ends[lo:hi])
            continue
        # Rewrite: attribute every emitted character to the source region.
        src_lo = prev.offsets[lo] if lo < len(prev.offsets) else len(prev.original)
        if hi > lo and hi - 1 < len(prev.ends):
            src_hi = prev.ends[hi - 1]
        else:
            src_hi = max(src_lo + 1, src_lo)
        out.append(chunk)
        offs.extend([src_lo] * len(chunk))
        ends.extend([src_hi] * len(chunk))
    return NormalizedText(
        text="".join(out),
        offsets=tuple(offs),
        ends=tuple(ends),
        original=prev.original,
    )


_WS_RE = re.compile(r"\s+")
_ENTITY_RE = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")

#: Characters that differ only by typesetting convention.  Folding them
#: assumes the distinction carries no meaning in the domain: that a curled
#: apostrophe, an en dash or a minus sign says what its ASCII spelling says.
_TYPOGRAPHY_MAP = {
    # Quotation marks. Written as escapes on purpose: this table is the one
    # place where an invisible character in the source would silently change
    # what the tool considers verbatim, and editors, linters and git filters
    # all rewrite invisible characters without asking.
    "\u2018": "'",   # left single quote
    "\u2019": "'",   # right single quote / apostrophe
    "\u201a": "'",   # single low-9
    "\u201b": "'",   # single high-reversed-9
    "\u201c": '"',   # left double quote
    "\u201d": '"',   # right double quote
    "\u201e": '"',   # double low-9
    "\u201f": '"',   # double high-reversed-9
    # Dashes and minus.
    "\u2013": "-",   # en dash
    "\u2014": "-",   # em dash
    "\u2015": "-",   # horizontal bar
    "\u2212": "-",   # minus sign
    # Spaces that are not U+0020.
    "\u00a0": " ",   # no-break space
    "\u2007": " ",   # figure space
    "\u2009": " ",   # thin space
    "\u202f": " ",   # narrow no-break space
    # Zero-width and formatting characters, deleted outright.
    "\u200b": "",    # zero-width space
    "\u200c": "",    # zero-width non-joiner
    "\u200d": "",    # zero-width joiner
    "\ufeff": "",    # byte-order mark / zero-width no-break space
    "\u00ad": "",    # soft hyphen
    # The ellipsis character folds to the three-dot spelling so that the
    # ellipsis policy sees both forms identically.
    "\u2026": "...",
}


def _unescape_entities(prev: NormalizedText) -> NormalizedText:
    """Resolve HTML entities (`&amp;` -> `&`) keeping offsets on the entity."""
    pieces: list[tuple[str, int, int]] = []
    pos = 0
    for match in _ENTITY_RE.finditer(prev.text):
        if match.start() > pos:
            pieces.append((prev.text[pos : match.start()], pos, match.start()))
        decoded = _html.unescape(match.group(0))
        if decoded == match.group(0):
            pieces.append((match.group(0), match.start(), match.end()))
        else:
            pieces.append((decoded, match.start(), match.end()))
        pos = match.end()
    if pos < len(prev.text):
        pieces.append((prev.text[pos:], pos, len(prev.text)))
    return _rebuild(prev, pieces)


def _collapse_whitespace(prev: NormalizedText) -> NormalizedText:
    """Collapse whitespace runs to one space and strip the ends."""
    pieces: list[tuple[str, int, int]] = []
    pos = 0
    for match in _WS_RE.finditer(prev.text):
        if match.start() > pos:
            pieces.append((prev.text[pos : match.start()], pos, match.start()))
        leading = match.start() == 0
        trailing = match.end() == len(prev.text)
        if not (leading or trailing):
            pieces.append((" ", match.start(), match.end()))
        pos = match.end()
    if pos < len(prev.text):
        pieces.append((prev.text[pos:], pos, len(prev.text)))
    return _rebuild(prev, pieces)


def _map_typography(prev: NormalizedText) -> NormalizedText:
    """Fold typographic variants onto their ASCII spellings."""
    pieces: list[tuple[str, int, int]] = []
    for index, char in enumerate(prev.text):
        pieces.append((_TYPOGRAPHY_MAP.get(char, char), index, index + 1))
    return _rebuild(prev, pieces)


def _fold_hyphen_variants(prev: NormalizedText) -> NormalizedText:
    """Fold explicit hyphen glyph variants used in extracted legal text.

    Kept separate from ``map_typography/1`` so serialized custom ladders that
    declared that historical transform retain their original behavior.
    """
    variants = {"\u2010", "\u2011", "\u2012"}
    if not any(char in prev.text for char in variants):
        return prev
    return _rebuild(
        prev,
        (("-" if char in variants else char, index, index + 1)
         for index, char in enumerate(prev.text)),
    )


#: Compatibility forms whose NFKC folding can merge texts that say different
#: things: "2023¹" (a footnote marker) would become "20231", "10²" "102".
_UNSOUND_COMPATIBILITY = ("<super>", "<sub>")
_FRACTION_SLASH = "\u2044"


def _numeric_neighbour(char: str, facing_end: bool) -> bool:
    """Whether ``char`` presents a figure on the side facing its neighbour.

    A neighbour counts if it is numeric itself or if its own folded form
    starts (or ends) with something numeric where it touches: a square-unit
    sign ending in a digit fuses with a figure just as a digit would.
    """
    if char.isnumeric() or char == _FRACTION_SLASH:
        return True
    folded = unicodedata.normalize("NFKC", char)
    if not folded:
        return False
    edge = folded[-1] if facing_end else folded[0]
    return edge.isnumeric() or edge == _FRACTION_SLASH


def _runs_into_a_figure(char: str, folded: str, text: str, index: int) -> bool:
    """Whether folding ``char`` would fuse a composite numeric form with a figure.

    ``1½`` (one and a half) would fold per character to one, one, fraction
    slash, two: eleven halves.  ``①0`` would become ``10``.  A composite
    numeric form -- a vulgar fraction, a circled or parenthesized number, a
    digit with a full stop, a compatibility symbol containing a digit -- is
    folded only when no figure touches it.  A plain digit in another script
    (a fullwidth one, U+FF11) maps one digit to one digit and folds
    everywhere.
    """
    if char.isdecimal() or not any(c.isdecimal() for c in folded):
        return False
    before = text[index - 1] if index > 0 else ""
    after = text[index + 1] if index + 1 < len(text) else ""
    return bool(before and _numeric_neighbour(before, facing_end=True)) or bool(
        after and _numeric_neighbour(after, facing_end=False)
    )


def _nfkc(prev: NormalizedText) -> NormalizedText:
    """Unicode NFKC per character, so the index map stays exact.

    Two kinds of compatibility form are left as they are.  Superscripts and
    subscripts are never folded, because ``2023¹`` and ``20231`` are
    different texts.  Composite numeric forms are not folded next to a digit,
    because one and a half is not eleven halves (see
    :func:`_runs_into_a_figure`).
    """
    text = prev.text
    pieces: list[tuple[str, int, int]] = []
    for index, char in enumerate(text):
        if unicodedata.decomposition(char).startswith(_UNSOUND_COMPATIBILITY):
            folded = char
        else:
            folded = unicodedata.normalize("NFKC", char)
            if folded != char and _runs_into_a_figure(char, folded, text, index):
                folded = char
        pieces.append((folded, index, index + 1))
    return _rebuild(prev, pieces)


def _casefold(prev: NormalizedText) -> NormalizedText:
    """Case-insensitive folding.  Expansions (``ß`` -> ``ss``) keep one offset."""
    pieces: list[tuple[str, int, int]] = []
    for index, char in enumerate(prev.text):
        pieces.append((char.casefold(), index, index + 1))
    return _rebuild(prev, pieces)


def _alphanumeric_skeleton(prev: NormalizedText) -> NormalizedText:
    """Discard everything that is not a letter or digit.  **Unsound.**"""
    pieces: list[tuple[str, int, int]] = []
    for index, char in enumerate(prev.text):
        pieces.append((char if char.isalnum() else "", index, index + 1))
    return _rebuild(prev, pieces)


#: Resolve HTML entities (``&amp;`` -> ``&``), keeping offsets on the entity.
unescape_entities = _builtin("unescape_entities", 1, _unescape_entities)
#: Collapse whitespace runs to one space and strip the ends.
collapse_whitespace = _builtin("collapse_whitespace", 1, _collapse_whitespace)
#: Fold curly quotes, dashes, odd spaces and the ellipsis character to ASCII.
map_typography = _builtin("map_typography", 1, _map_typography)
# U+2011 nonbreaking hyphens are common in legal text. This step is
# a new, declared operation rather than a silent change to map_typography/1.
fold_hyphen_variants = _builtin("fold_hyphen_variants", 1, _fold_hyphen_variants)
#: Per-character NFKC, except superscripts, subscripts and composite numeric
#: forms touching a digit.  Version 2: 0.1.0a1 folded composite numeric forms
#: everywhere, so ``1½`` matched eleven halves spelled with a fraction slash.
nfkc = _builtin("nfkc", 2, _nfkc)
#: Case-insensitive folding.
casefold = _builtin("casefold", 1, _casefold)
#: Delete everything but letters and digits.  **Unsound.**
alphanumeric_skeleton = _builtin("alphanumeric_skeleton", 1, _alphanumeric_skeleton)


def _marker_transform(pattern: str, op: str, separator: str) -> Transform:
    """Build a marker transform while keeping each operation reproducible.

    Pipelines that inject layout markers into the parsed text (heading
    sentinels, page breaks, table cell delimiters) must declare them here, or
    the marker text leaks into the comparison and depresses the measured
    grounding rate for reasons that have nothing to do with the model.  The
    pattern is a parameter of the transform, so it is part of the policy's
    fingerprint.
    """
    if not isinstance(pattern, str):
        raise TypeError("marker pattern must be a string, not {!r}".format(pattern))
    try:
        compiled = re.compile(pattern)
    except (re.error, OverflowError) as error:
        # The compiler reports a repetition count it cannot hold as an
        # OverflowError.  It is a pattern that does not compile.
        raise ValueError("invalid marker pattern {!r}: {}".format(pattern, error)) from None
    except RecursionError:
        # Groups nested deeper than the compiler can follow.  The text of
        # this error depends on where the interpreter ran out of stack, so
        # the message has its own words.
        raise ValueError(
            "invalid marker pattern {!r}: the groups are nested too deeply to "
            "compile".format(pattern)
        ) from None

    def _strip(prev: NormalizedText) -> NormalizedText:
        pieces: list[tuple[str, int, int]] = []
        pos = 0
        for match in compiled.finditer(prev.text):
            if match.start() > pos:
                pieces.append((prev.text[pos : match.start()], pos, match.start()))
            if separator:
                pieces.append((separator, match.start(), match.end()))
            pos = match.end()
        if pos < len(prev.text):
            pieces.append((prev.text[pos:], pos, len(prev.text)))
        return _rebuild(prev, pieces)

    return Transform(op, 1, _strip, {"pattern": pattern})


def strip_markers(pattern: str) -> Transform:
    """Delete declared markers (legacy operation for old custom policies)."""
    return _marker_transform(pattern, "strip_markers", "")


def separate_markers(pattern: str) -> Transform:
    """Replace each declared layout marker with a separating space.

    A deleted table delimiter can fuse neighbouring cells into a fabricated
    word or number. The single space preserves their boundary while mapping
    every emitted character back to the original marker region.
    """
    return _marker_transform(pattern, "separate_markers", " ")


register_transform("strip_markers", 1, strip_markers)
register_transform("separate_markers", 1, separate_markers)


# --------------------------------------------------------------------------
# tiers and ladders
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Tier:
    """One rung of the ladder.

    :param name: stable identifier recorded in certificates.
    :param steps: transforms applied in order, on top of the previous tier.
        Any callable works for ad-hoc use; a policy accepts only registered
        :class:`Transform` steps, because it must be able to serialize them.
    :param sound: whether containment under this tier is accepted as evidence
        of quotation -- a declared assumption about the domain, not a proof.
        Unsound tiers are diagnostics; they are known to collide.
    :param rationale: why this tier is or is not sound -- printed by
        ``gtrex explain`` and reproduced in the run manifest, so the
        assumption travels with the data.  Documentation only: it is not part
        of the policy fingerprint.
    """

    name: str
    steps: tuple[Transducer, ...]
    sound: bool
    rationale: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("tier name must be a non-empty string")
        if not isinstance(self.sound, bool):
            raise TypeError("tier 'sound' must be a bool, not {!r}".format(self.sound))
        if not isinstance(self.rationale, str):
            raise TypeError("tier rationale must be a string")
        steps = tuple(self.steps)
        for step in steps:
            if not callable(step):
                raise TypeError("tier step {!r} is not callable".format(step))
        object.__setattr__(self, "steps", steps)

    def apply(self, prev: NormalizedText) -> NormalizedText:
        current = prev
        for step in self.steps:
            current = step(current)
        return current

    def spec(self) -> dict[str, Any]:
        """Serializable description, including every step's specification.

        :raises TypeError: if a step is not a registered :class:`Transform`,
            since such a tier cannot be rebuilt from its description.
        """
        steps: list[dict[str, Any]] = []
        for step in self.steps:
            if not is_registered(step):
                raise TypeError(
                    "tier {!r} has step {!r}, which is not a registered transform; "
                    "wrap it in gtrex.normalize.Transform and register it with "
                    "register_transform so the policy can be serialized and "
                    "fingerprinted".format(self.name, step)
                )
            steps.append(step.spec())  # type: ignore[union-attr]
        return {
            "name": self.name,
            "sound": self.sound,
            "rationale": self.rationale,
            "steps": steps,
        }

    @classmethod
    def from_spec(cls, spec: Mapping[str, Any]) -> "Tier":
        if not isinstance(spec, Mapping):
            raise ValueError("a tier spec must be an object, not {!r}".format(spec))
        unknown = set(spec) - {"name", "sound", "rationale", "steps"}
        if unknown or "steps" not in spec or "name" not in spec or "sound" not in spec:
            raise ValueError(
                "a tier spec has name, sound, rationale and steps; got {}".format(sorted(spec))
            )
        steps = spec["steps"]
        if not isinstance(steps, (list, tuple)):
            raise ValueError("tier steps must be a list")
        return cls(
            name=spec["name"],
            steps=tuple(transform_from_spec(step) for step in steps),
            sound=spec["sound"],
            rationale=spec.get("rationale", ""),
        )


@dataclass(frozen=True)
class Ladder:
    """An ordered, cumulative sequence of tiers.

    Tier *i* is applied on top of tier *i-1*, so the ladder is monotone: if a
    claim is contained at tier *i* it is contained at every later tier.  That
    is what makes "the tightest tier that contains this claim" a well-defined
    summary of a quotation's fidelity.
    """

    tiers: tuple[Tier, ...]

    def __post_init__(self) -> None:
        tiers = tuple(self.tiers)
        object.__setattr__(self, "tiers", tiers)
        seen: set[str] = set()
        for tier in tiers:
            if not isinstance(tier, Tier):
                raise TypeError("ladder tiers must be Tier objects, not {!r}".format(tier))
            if tier.name in seen:
                raise ValueError("duplicate tier name: {}".format(tier.name))
            seen.add(tier.name)
        # Soundness must be a prefix property, otherwise "accept through tier
        # X" cannot be read as "accept only sound tiers".
        sound_flags = [tier.sound for tier in tiers]
        if sorted(sound_flags, reverse=True) != sound_flags:
            raise ValueError("unsound tiers must come after every sound tier")

    def names(self) -> tuple[str, ...]:
        return tuple(tier.name for tier in self.tiers)

    def index_of(self, name: str) -> int:
        for index, tier in enumerate(self.tiers):
            if tier.name == name:
                return index
        raise KeyError("no such tier: {}".format(name))

    def sound_names(self) -> tuple[str, ...]:
        return tuple(tier.name for tier in self.tiers if tier.sound)

    def project(self, source: str) -> list[NormalizedText]:
        """Normalize ``source`` once per tier, cumulatively."""
        projections: list[NormalizedText] = []
        current = NormalizedText.identity(source)
        for tier in self.tiers:
            current = tier.apply(current)
            projections.append(current)
        return projections

    def describe(self) -> list[dict[str, object]]:
        return [
            {"name": tier.name, "sound": tier.sound, "rationale": tier.rationale}
            for tier in self.tiers
        ]

    def spec(self) -> list[dict[str, Any]]:
        """Every tier's :meth:`Tier.spec`; raises for unregistered steps."""
        return [tier.spec() for tier in self.tiers]

    def identity(self) -> list[dict[str, Any]]:
        """The part of :meth:`spec` that can change a verdict (no rationale)."""
        return [
            {key: value for key, value in tier.items() if key != "rationale"}
            for tier in self.spec()
        ]

    @classmethod
    def from_spec(cls, spec: Sequence[Mapping[str, Any]]) -> "Ladder":
        if not isinstance(spec, (list, tuple)):
            raise ValueError("a ladder spec must be a list of tiers")
        return cls(tiers=tuple(Tier.from_spec(tier) for tier in spec))


def _tier(name: str, steps: Sequence[Transducer], sound: bool, rationale: str) -> Tier:
    return Tier(name=name, steps=tuple(steps), sound=sound, rationale=rationale)


def default_ladder(marker_pattern: str | None = None) -> Ladder:
    """The ladder behind the built-in DEFAULT and PERMISSIVE policies.

    ``exact`` -> ``whitespace`` -> ``typography`` -> ``case`` -> ``skeleton``.
    Only the first four are declared sound; ``skeleton`` is kept because it is
    the cheapest way to surface near-misses for review, and because published
    audits have reported it as though it were a grounding rate.
    """
    first: list[Transducer] = []
    if marker_pattern:
        first.append(separate_markers(marker_pattern))
    return Ladder(
        tiers=(
            _tier(
                "exact",
                first,
                True,
                "Character identity after separating declared layout markers. "
                "The only tier that needs no argument.",
            ),
            _tier(
                "whitespace",
                [collapse_whitespace],
                True,
                "Whitespace runs collapse to one space. Assumes line breaks and "
                "indentation are layout, not content, as in text parsed out of "
                "HTML.",
            ),
            _tier(
                "typography",
                [unescape_entities, map_typography, fold_hyphen_variants, nfkc,
                 collapse_whitespace],
                True,
                "Entities resolved; curly quotes, dashes, minus signs and "
                "non-breaking spaces folded to ASCII; soft hyphens dropped; "
                "Unicode compatibility forms folded, except superscripts, "
                "subscripts, and composite numeric forms such as fractions "
                "touching a digit. Assumes these differences are presentation; "
                "a domain that distinguishes a dash from a minus sign should "
                "not accept this tier.",
            ),
            _tier(
                "case",
                [casefold],
                True,
                "Case-insensitive. Assumes letter case carries no meaning, which "
                "fails for units (mW and MW), tickers and defined terms; use "
                "the strict ladder where it does.",
            ),
            _tier(
                "skeleton",
                [alphanumeric_skeleton],
                False,
                "UNSOUND. Deleting punctuation makes '($10.0 million)' and "
                "'$100 million' identical, so sign, scale and parenthetical "
                "negation all collapse. Diagnostic only.",
            ),
        )
    )


def strict_ladder(marker_pattern: str | None = None) -> Ladder:
    """Declared-sound tiers only, and case-sensitive.

    The right default when casing is load-bearing, or when a downstream
    consumer will quote the span back to a human as the author's own words.
    """
    full = default_ladder(marker_pattern)
    return Ladder(tiers=tuple(t for t in full.tiers if t.sound and t.name != "case"))


LADDERS: dict[str, Callable[[str | None], Ladder]] = {
    "default": default_ladder,
    "strict": strict_ladder,
}
