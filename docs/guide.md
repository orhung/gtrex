# gtrex guide

Start at [groundedextraction.com](https://groundedextraction.com): it explains gtrex step by step
and has a live checker. The [README](../README.md) shows what gtrex does in one
example. This guide
covers the rest: the policies and their tiers, location checks, repair, the
command line, calibration, the agent skill, and what gtrex does not check.

This is release 1.4.9. See Upgrading below for policy and version details.

<p align="center">
  <img alt="Three quotations are checked against one source. The first is grounded at tier case. The second has a changed number and the third lacks the word not: both are unlocated, and repair is refused at numeric_guard and polarity_guard." src="https://github.com/orhung/gtrex/raw/main/docs/assets/demo.svg" width="100%">
</p>

## What "grounded" means here

A. Orhun Gun and Pierre Jinghong Liang distinguish five levels of grounding
in the accompanying [paper](https://arxiv.org/abs/2612.09958). Three of them can be checked
deterministically with gTrex. The other two need a reader or a model.
The table shows which checks it performs.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://github.com/orhung/gtrex/raw/main/docs/assets/levels-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://github.com/orhung/gtrex/raw/main/docs/assets/levels-light.svg">
    <img alt="The five grounding levels. gtrex checks G0, G1 and G2. G3 and G4 are outside the tool." src="https://github.com/orhung/gtrex/raw/main/docs/assets/levels.svg" width="100%">
  </picture>
</p>

| Level | Question | gtrex |
|---|---|---|
| G0 retention | Is the evidence present and unchanged after storage and export? | `gtrex audit-export` checks that evidence is present. It does not check that it is unchanged. |
| G1 containment | Is the quotation in the source, under a declared normalization? | `verify` reports the verdict, the tier and the policy fingerprint |
| G2 location | Is the quotation at the stored offsets? | `verify_at` checks a stored location |
| G3 field support | Does the quotation state the record's other fields? | outside the tool |
| G4 claim support | Does the record's claim follow from the quotation? | outside the tool |

A grounded quotation is evidence that was found in the source. It is not
support for the extracted field: G3 and G4 need a reader or a model. The
levels are not a chain: a paraphrase can support a field or a claim and fail
G1.

## Verify

<!-- example: verify -->
```python
from gtrex import Policy, Verifier

source = "The ferry leaves the north pier at dusk.\nNo bicycles are carried after noon."
verifier = Verifier(source, Policy())
cert = verifier.verify("the ferry leaves the north pier at dusk")

assert cert.verdict == "grounded" and cert.grounded    # the policy accepts the quotation
assert cert.tier == "case"                             # how much normalization it took
assert cert.span_text == "The ferry leaves the north pier at dusk"   # the source's characters
assert source[cert.start:cert.end] == cert.span_text   # offsets into the source text
```

Verification always checks the whole quotation, so a verbatim opening with an
invented tail is not grounded. By default a match must start and end at a
word or number boundary (`match_boundaries`, see Known limitations,
below). `verify` returns the first
occurrence at the tightest tier that matches. There are five verdicts:

| Verdict | The quotation is |
|---|---|
| `grounded` | contained at a tier the policy accepts |
| `grounded_loose` | contained only at a tier past the policy's cut. It is not grounded. |
| `stitched` | split at an ellipsis: contained at no tier as a whole, but each part is found on its own (see Stitched quotations, below) |
| `unlocated` | contained at no tier, or not at the stored offsets. This is not the same as fabricated. |
| `degenerate` | without a letter or digit (exactly: without an alphanumeric character). There is nothing to verify. |

## Policies

A grounding rate depends on choices: which normalizations to apply, what to
do with an ellipsis, whether stitched fragments count, and which tier counts
as grounded. A `Policy` records all of them. `Policy.fingerprint` is a
16-character digest of that configuration and of the verifier revision. The
revision changes whenever the code would give another verdict or repair
decision for the same settings. Gun and Liang call the fingerprint the policy identifier. Report the fingerprint, the package version and the Unicode
database version with any grounding rate; the run manifest records all three.

The tiers are cumulative: each one forgives what the tiers above it forgive,
and one thing more. Verification reports the tightest tier that contains the
whole quotation.

<p align="center">
  <img alt="The five tiers as layers of ground: exact, whitespace, typography, case, skeleton. The example quotation is found at tier case. The skeleton tier is unsound." src="https://github.com/orhung/gtrex/raw/main/docs/assets/tiers.svg" width="100%">
</p>

| Tier | What it forgives | Sound | In the `default` ladder | In the `strict` ladder |
|---|---|---|---|---|
| `exact` | nothing (declared markers are replaced by spaces first) | yes | yes | yes |
| `whitespace` | line breaks, indentation, repeated spaces, and other space characters such as the non-breaking space | yes | yes | yes |
| `typography` | HTML entities, curly quotes, dashes and minus signs, hyphen variants, the ellipsis character, soft hyphens and zero-width characters, Unicode compatibility forms (not superscripts or subscripts, and not a fraction that touches a digit) | yes | yes | yes |
| `case` | letter case | yes | yes | no |
| `skeleton` | all punctuation, symbols and spacing: every character that is not alphanumeric | no | yes | no |

*Sound* is a declared assumption: the tier forgives presentation, not
content. `skeleton` is unsound, because removing punctuation makes different
statements collide:

```
"Operating loss was ($10.0 million)."  ->  operatinglosswas100million
"Operating loss was $100 million."     ->  operatinglosswas100million
```

Counting an unsound tier as grounded requires `allow_unsound=True`.

Three policies are built in:

| Policy | Ladder | Accepts through | `ellipsis_policy` | `repair_mode` |
|---|---|---|---|---|
| `STRICT` | `strict` | `exact` | `reject` | `off` |
| `DEFAULT` | `default` | `case` | `fragments` | `substitute` |
| `PERMISSIVE` | `default` | `skeleton` | `ignore` | `off` |

- `STRICT` accepts only character-identical quotations. A quotation that
  differs in whitespace or typography is `grounded_loose`. The `strict`
  ladder has no `case` and no `skeleton` tier, so a quotation that matches
  only after case folding, or only as a skeleton, is `unlocated`. `STRICT`
  only verifies.
- `DEFAULT` accepts the four sound tiers. A quotation that matches only as a
  skeleton is `grounded_loose`. A quotation that joins passages with an
  ellipsis is at most `stitched` (see below), which `DEFAULT` does not
  accept.
- `PERMISSIVE` accepts the unsound `skeleton` tier (`allow_unsound=True`),
  treats an ellipsis as ordinary characters, sets `require_contiguous=False`
  and has the numeric and polarity guards off. It exists to measure how much
  such a policy inflates a rate, not as a recommendation, and it only
  verifies.

`gtrex explain --policy strict` prints a policy with every assumption and its
fingerprint.

## Stitched quotations

Under `ellipsis_policy="fragments"`, a quotation with an ellipsis (two or
more full stops, or the ellipsis character) that is contained at no tier is
split at the ellipsis. Each fragment is searched on its own, through the
tiers the policy accepts. `fragment_statuses` records `found`, `not_found` or
`too_short` for each fragment. A fragment of fewer than
`min_fragment_tokens` (8) tokens is `too_short` and is not searched. When
every fragment is `found`, the verdict is `stitched`. An ellipsis at the
start or at the end of a quotation leaves no fragment on that side.

`DEFAULT` does not accept a stitched quotation. `require_contiguous=False`
makes a policy accept it. The fragments may then stand in any order and at
any distance, and the text between them is not checked. The certificate has
no location: `start`, `end` and `span_text` are `None`.

## Declare your parser's markers

The verifier compares the quotation with the text you give it. If your parser
put marks into that text that the document does not have, such as heading
tags or cell separators, a quotation that crosses one does not ground under
`DEFAULT`. Declare them with `marker_pattern`, a regular expression in Python
`re` syntax. Each match is replaced by one space before comparison, in the
source and in the quotation. Offsets and `span_text` still refer to the text
as you gave it, markers included.

<!-- example: markers -->
```python
from gtrex import Policy, Verifier

MARKERS = "|".join([
    r"\[\[/?HEAD\]\]",              # heading tags
    r"\|",                          # the bar between table cells
    r"^Page [0-9]+ of [0-9]+$",     # a page number on its own line
    r"^Harbour Board Minutes$",     # a running header on its own line
    r"\*\*",                        # Markdown bold marks
    "\ufffd",                       # U+FFFD, written for bytes a decoder could not read
])
policy = Policy(
    marker_pattern="(?m)" + MARKERS,    # (?m): ^ and $ match at line ends
    upstream={"parser": "harbour-parser 2.3", "prompt": "minutes-v4"},
)

parsed = (
    "[[HEAD]]Harbour dues[[/HEAD]]\n"
    "berth|length|dues\n"
    "north quay|40 metres|12 crowns\n"
    "A vessel that stays past noon pays\n"
    "Page 3 of 9\n"
    "Harbour Board Minutes\n"
    "a second day of dues. The board made a **firm** offer to the pilots.\n"
    "The caf\ufffd on the pier opens at dawn.\n"
)
plain, marked = Verifier(parsed, Policy()), Verifier(parsed, policy)

row = "north quay 40 metres 12 crowns"
assert plain.verify(row).verdict == "grounded_loose"        # only as a skeleton
cert = marked.verify(row)
assert cert.grounded and cert.tier == "exact"
assert cert.span_text == "north quay|40 metres|12 crowns"   # the text as parsed
assert parsed[cert.start:cert.end] == cert.span_text

across = "A vessel that stays past noon pays a second day of dues."
assert plain.verify(across).verdict == "unlocated"
assert marked.verify(across).tier == "whitespace"           # across the page break

heading = "Harbour dues berth length dues"                  # across the closing heading tag
assert plain.verify(heading).verdict == "unlocated"
assert marked.verify(heading).tier == "whitespace"

assert marked.verify("The board made a firm offer to the pilots.").grounded
assert marked.verify("The caf on the pier opens at dawn.").grounded
assert not marked.verify("north quay40 metres").grounded    # the bar still separates the cells
assert policy.fingerprint != Policy(marker_pattern="(?m)" + MARKERS).fingerprint
```

- A marker becomes one space. Where the marker stood between two words with
  nothing else, as the bar in the table row, the match is `exact`. Where it
  stood next to a space or a line break, as the page number and the bold
  marks, the source then has more whitespace than the quotation. The
  quotation grounds at `whitespace`, which `STRICT` does not accept.
- Verification does not compare text that the pattern matches. Write each
  pattern as narrowly as your parser's output allows. The repair guards read
  a quotation as given: a figure inside a marker that the quotation carries
  still counts for the numeric guard.
- A bold mark that touches punctuation, as in `**final**,`, leaves a space
  that the quotation does not have. Such a quotation does not ground at a
  sound tier.
- The character that U+FFFD stands for stays lost. A quotation that leaves it
  out can ground. A quotation that writes the character the model guessed,
  such as `café`, does not. Correct the decoding in the parser where you can.
- `upstream` takes identifiers of what produced the text and the quotations,
  such as the parser version and the prompt. They are part of the
  fingerprint, so runs with another parser or prompt get another one. gtrex
  does not check them.

On the command line, `--marker-pattern` declares the pattern for `verify`,
`repair`, `calibrate`, `explain` and `sensitivity`.

## Repeated passages: store offsets and use `verify_at`

`verify` answers G1: is the quotation in the source? It returns the first
occurrence at the tightest tier that matches. When a sentence occurs twice,
that may not be the copy the model read. If your extraction stores a
location, `verify_at(quote, start, end)` checks that location only (G2). A
match elsewhere in the document does not validate it.

Offsets are zero-based indices into the source string, counted in code points
as Python counts them, not in bytes. `end` is exclusive. The interval must
hold the quotation and nothing else: no surrounding space or punctuation.

<!-- example: repeated-passages -->
```python
from gtrex import Policy, Repairer, Verifier

sentence = "The ferry leaves the north pier at dusk."
source = (
    "Winter timetable. " + sentence + " Tickets are sold on board.\n"
    "Summer timetable (caf\u00e9 deck open). " + sentence + " Tickets are sold at the kiosk.\n"
)
policy = Policy(repair_threshold=0.9)       # a threshold chosen for this example
verifier = Verifier(source, policy)

# G1: the sentence is in the source. `verify` reports the first copy.
first = verifier.verify(sentence)
assert first.grounded and first.start == source.index(sentence)

# G2: the extraction stored the location of the second copy.
start = source.index(sentence, first.end)
end = start + len(sentence)
second = verifier.verify_at(sentence, start, end)
assert second.grounded and second.scope == "span"
assert (second.start, second.end) == (start, end) != (first.start, first.end)
assert source[start:end] == second.span_text == sentence
assert len(source[:start].encode("utf-8")) == start + 1   # a byte offset is another number

# One character too wide: not grounded at that location.
padded = verifier.verify_at(sentence, start, end + 1)
assert padded.verdict == "unlocated" and not padded.grounded
assert padded.found_elsewhere is True

# The model wrapped its quotation in marks that the source does not have.
raw = '"' + sentence + '"'
as_given = verifier.verify(raw)
assert as_given.verdict == "grounded_loose" and as_given.tier == "skeleton"
PAIRS = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019"}
inner = raw[1:-1] if len(raw) > 2 and PAIRS.get(raw[0]) == raw[-1] else raw
without_marks = verifier.verify_at(inner, start, end)
assert without_marks.grounded and without_marks.tier == "exact"
record = {
    "quote": raw,                                  # the model's wording, unchanged
    "quote_verified": inner,                       # what the second certificate is about
    "certificate_as_given": as_given.as_dict(),
    "certificate_verified": without_marks.as_dict(),
}

# After a repair, bind the stored text to the span the aligner chose.
repair = Repairer(source, policy).repair("The ferry leaves north pier at dusk.")
assert repair.action == "substituted" and repair.text == sentence
bound = verifier.verify_at(repair.text, repair.alignment.start, repair.alignment.end)
assert bound.grounded and bound.scope == "span"
assert (repair.alignment.start, repair.alignment.end) == (first.start, first.end)
```

`found_elsewhere` is set only when a span check ends `unlocated`. `True` says
that `verify` finds the quotation in the document at other offsets than the
ones you gave, at an accepted or a looser tier. It does not say where, how
many copies there are, or which copy the model read. It does not say that
another copy exists either: an interval that is one character too wide gets
`True` from the copy inside it. `False` says that `verify` finds no
contiguous match.

The verifier does not remove quotation marks that a model put around its
quotation. The example removes one enclosing pair by hand, and only after
the quotation as given failed. It keeps both wordings and both certificates,
so the record shows what the model wrote and what was verified.

A substitution stores the span the aligner chose, at `alignment.start` and
`alignment.end`. The aligner does not know which copy the model read; in the
example it chose the first. Bind the stored text to those offsets with
`verify_at`, and compare them with the location your extraction stored. The
`after` certificate of a repair comes from `verify`, so its offsets are those
of the first occurrence.

## Repair

A `Repairer` handles near misses: quotations that failed verification, or
that are grounded only at an unsound tier.

```
verify -> [fragment salvage, opt-in] -> locate a span -> threshold -> four guards -> verify the span
```

In the default `substitute` mode it locates the best-matching source span by
local alignment and stores the source's own characters. `annotate` keeps the
model's wording and attaches the located span. `off` only verifies. A
substitution may store a span that is shorter or longer than the quotation.

Every result keeps the model's wording (`original`) and the certificate of
the quotation as given (`before`). `after` is the certificate of the stored
text when that text differs from the quotation. It is `None` when the text
is kept as given and when the repair is rejected before a span is verified.

A quotation that is already grounded at a sound tier needs no threshold and
no guard. In `substitute` mode it is stored as the source's characters: the
action is `accepted` when they equal the quotation, and `normalized` when
they differ, for example in case or spacing. In the other modes it is kept
as given (`accepted`).

**The threshold.** A located span must score at least the threshold.
`repair_threshold` is unset by default, and a repair then uses
`DEFAULT_REPAIR_THRESHOLD`, 0.65. That value was hand-picked for an earlier
pipeline and was never calibrated. A `Repairer` that falls back on the
default emits `DefaultThresholdWarning` once, when it is created. Each of its
results records `threshold` and `threshold_source` (`default`, or `policy`
when the policy carries a threshold). Under a policy that only verifies
(`repair_mode="off"`) no threshold is in force, and a result records none.
Set a threshold, or certify one from labelled repairs with `gtrex calibrate`.
A coverage threshold (`calibrate_coverage`) bounds the share of good repairs
that score below the threshold. The guards can still refuse a repair above
it. It is not a risk certificate, and `gtrex repair --calibration` refuses
it.

<!-- example: default-threshold -->
```python
import warnings

from gtrex import DefaultThresholdWarning, Repairer

source = "The ferry leaves the north pier at dusk. No bicycles are carried after noon."
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    result = Repairer(source).repair("The ferry leaves north pier at dusk.")

assert [warning.category for warning in caught] == [DefaultThresholdWarning]
assert (result.threshold, result.threshold_source) == (0.65, "default")
assert result.action == "substituted"
assert result.original == "The ferry leaves north pier at dusk."    # the model's wording
assert result.text == "The ferry leaves the north pier at dusk."    # the source's characters
assert not result.before.grounded and result.after.grounded         # one certificate each
```

**The guards.** A span that reaches the threshold goes through four guards in
this order. The first one that fails rejects the repair, and `stage` names
it:

| Order | `stage` | Refuses the span when | Policy fields |
|---|---|---|---|
| 1 | `numeric_guard` | it lacks a figure or a scale word of the quotation, has the quotation's figures in another order (except in a wrapped table row), or has another sign next to a figure | `numeric_guard` |
| 2 | `polarity_guard` | watched negation or modal words differ between quotation and span, a negative word stands just before the span, or the span lacks or reorders the quotation's direction words | `polarity_guard`, `polarity_tokens` |
| 3 | `span_guard` | the alignment covers too little of the quotation, or the span is much longer than the quotation | `min_repair_coverage` (0.7), `max_source_expansion` (1.5) |
| 4 | `boundary_guard` | it starts or ends inside a word or a number | `match_boundaries` |

The first two catch edits that a similarity score cannot see, because the
edited text shares almost every word with the source:

```
claim: "Operating loss was $100 million for the year ended ..."
span:  "Operating loss was ($10.0 million) for the year ended ..."       -> numeric_guard

claim: "We believe that we will be able to compete effectively ..."
span:  "We believe that we will not be able to compete effectively ..."  -> polarity_guard
```

In `substitute` mode a span that passes the guards is then verified like any
quotation. If it is not grounded, the repair is rejected at `post_verify`,
and `after` holds the certificate of that span.

The guards are partial checks. They block common edits that change the
meaning. No guard shows that the stored span says what the model's quotation
said.

**What readers found.** In the study by Gun and Liang, two readers labelled a random 100 of
the 805 substitutions made at threshold 0.65 on one
corpus, the quotations of a ten-model study. After their disagreements were
resolved, 93 of the 100 were not judged meaning-changing (90 preserved, 3
unclear) and 7 were judged changed. In all seven the model's quotation leaves
out text that the source has at that place. In five of them the stored span
restores that text, and in the other two the span leaves it out too. The
sample says nothing about other corpora, thresholds or policies. Keep the
model's wording (`gtrex.claim_original`) and review substituted records where
it matters.

**Quotations with an inner ellipsis.** A quotation with an ellipsis in the
middle can be substituted. The stored span then holds the source text
between the fragments, which the model left out, or it covers only one part
of the quotation. To list every such repair, take the substituted records
whose `claim_original` has an ellipsis with text on both sides.
`before.had_ellipsis` says that the quotation has an ellipsis somewhere. Two
narrower marks help to sort that list. Neither finds every case:

- Under the default `ellipsis_policy="fragments"`, `before.fragment_statuses`
  has two or more entries when the quotation matched at no tier and its
  fragments were searched. It is empty under `reject` and `ignore`, and for
  a quotation that matched as a skeleton.
- `gtrex repair --changes` sets `interior_fill` when the stored span has
  extra words between two words that the quotation also has. It stays false
  when the span restores only punctuation, and when a word next to the
  ellipsis differs as well.

In `annotate` mode the record keeps the model's wording, and the span is
attached as evidence.

**The change record.** `gtrex repair --changes` adds a `changes` object to
every record whose stored text differs from the quotation as given. It holds
a `class` (`same_tokens`, `adds_only`, `drops_only` or `mixed`), the words
`added`, `dropped` and `replaced`, and two flags, `interior_fill` and
`numeric_punctuation_changed`. Both texts are compared after the projection
the guards read and after case folding, so a curled apostrophe, a capital or
a line break in place of a space is not a change. A word is a run of letters
and digits. An
apostrophe between two of them belongs to the word, and a combining mark
stays in the word of the letter it follows. The Python helper is
`word_changes(repair.original, repair.text)`. The record is computed after
the repair decision and takes no part in it. It orders a review and
certifies nothing: `same_tokens` does not say that the meaning is unchanged,
because punctuation alone can change a figure.

The classes follow this word rule. Gun and Liang grouped the substitutions
of one corpus (424, 201, 110 and 70) by comparing letters and digits with
all spacing and punctuation removed. Here a restored
grouping comma (`1000` and `1,000`), a joined or split word (`e-mail` and
`email`) or an added apostrophe (`dont` and `don't`) is a replaced word, so
the class is `mixed`. When a word recurs, the alignment can report a word
gained and a word lost where one insertion would do: `a a a` against
`a b a a` is `mixed`, with `interior_fill` false.
`numeric_punctuation_changed` compares separators only when the two word
lists are equal, and signs only for a figure that both texts write the same
way. `Entry 1,234 net` against `Entry 1.234 gross` is not flagged.

## The guards read English

The numeric guard reads figures by the English convention: `,` groups
thousands in threes and `.` marks the decimals, so `1,200` equals `1200` and
`88.50` equals `88.5`. A figure in another convention, such as `1.200,50`,
is compared as written. The scale words it knows are `thousand`, `million`,
`billion` and `trillion`. It does not read spelled-out numbers or units.

The polarity guard watches 55 English words (`DEFAULT_POLARITY_TOKENS`):
negation such as `not`, `never` and `unless`, modals such as `may`, `will`
and `must`, and direction words such as `increase`, `decrease`, `higher` and
`lower`. It reads `n't` as `not`. On text in another language the list finds
few words or none, so the guard compares little. It still acts on a word
that the language shares with the list, such as Spanish `no`.

`polarity_tokens` replaces the list as a whole. To extend it, pass the
default words with yours:

<!-- example: polarity-tokens -->
```python
from gtrex import DEFAULT_POLARITY_TOKENS, Policy

wider = Policy(polarity_tokens=sorted(DEFAULT_POLARITY_TOKENS | {"hardly", "seldom"}))
assert wider.watched_polarity() == DEFAULT_POLARITY_TOKENS | {"hardly", "seldom"}
assert wider.fingerprint != Policy().fingerprint    # another list is another policy
```

For another language, pass that language's words instead. Entries are single
words; a phrase or a contraction is refused. With your own words the guard
requires the same watched words in the same order in quotation and span. Two
refinements stay tied to the English words: the looser rule for direction
words, and the check of negative words just before the span.

## Encoding check

A quotation with `Ã©` where the source has `é` is usually UTF-8 text that a
client decoded as Latin-1 or Windows-1252. It fails verification, although
the model may have quoted correctly. Correct this in the inference client:
decode the response bytes as UTF-8, and test the client with known non-ASCII
text. gtrex does not re-decode quotations. The stored strings do not show
where the damage arose: a model that wrote the damaged text itself leaves
the same strings.

To count the failures in stored output that ground after re-decoding,
re-decode a failed quotation and count it only if the re-decoded text
grounds:

<!-- example: encoding-check -->
```python
from gtrex import Verifier

# The five bytes that Windows-1252 leaves undefined. Python's codec refuses
# them. A browser reads each as the control character with the same number.
UNDEFINED = "\x81\x8d\x8f\x90\x9d"


def redecoded(text):
    """The text as UTF-8, when it is UTF-8 that was read as Latin-1 or Windows-1252."""
    for wrong in ("latin-1", "cp1252"):
        try:
            raw = b"".join(
                bytes([ord(char)]) if char in UNDEFINED else char.encode(wrong)
                for char in text
            )
            fixed = raw.decode("utf-8")
        except UnicodeError:
            continue
        if fixed != text:
            return fixed
    return None


source = (
    "The caf\u00e9 on the pier sells Zo\u00eb\u2019s cider \u2014 at \u20ac3 a glass, "
    "\u201cdry\u201d or sweet."
)
verifier = Verifier(source)
quote = "Zo\u00eb\u2019s cider \u2014 at \u20ac3 a glass"
as_latin_1 = quote.encode("utf-8").decode("latin-1")
as_cp1252 = quote.encode("utf-8").decode("cp1252")
curly = "\u201cdry\u201d or sweet"             # the closing mark holds the byte 9D
as_browser = "".join(
    chr(byte) if chr(byte) in UNDEFINED else bytes([byte]).decode("cp1252")
    for byte in curly.encode("utf-8")
)
for stored in (as_latin_1, as_cp1252, as_browser):
    assert not verifier.verify(stored).grounded

damaged = 0
for stored in (quote, curly, as_latin_1, as_cp1252, as_browser, "Zo\u00eb\u2019s perry"):
    if verifier.verify(stored).grounded:
        continue
    fixed = redecoded(stored)
    if fixed is not None and verifier.verify(fixed).grounded:
        damaged += 1
assert damaged == 3

# Ordinary accented text does not survive the round trip, so it is left alone.
assert redecoded(quote) is None and redecoded("The caf\u00e9") is None
```

## Command line

```bash
gtrex explain                        # the policy and every assumption
gtrex verify    claims.jsonl -o certified.jsonl --manifest run.json
gtrex calibrate labelled.jsonl -o calibration.json --alpha 0.05
gtrex repair    claims.jsonl -o repaired.jsonl --calibration calibration.json --changes
gtrex sensitivity claims.jsonl       # the same claims under the three built-in policies
gtrex audit-export answers.csv -o audit.json
python -m gtrex --version            # the same command line as `gtrex`
```

`verify`, `repair` and `sensitivity` read JSON Lines. Each record needs a
string `claim` and exactly one of an inline `source` or a `source_path` (read
as UTF-8, byte for byte):

```jsonl
{"id": "q1", "claim": "We depend on a limited number of suppliers", "source_path": "docs/report.txt"}
```

A relative `source_path` starts in the working directory, or in the folder
that `--root` names. The example run in `paper/example` gives its source as
`source.txt`, so from the repository root the command is
`gtrex verify paper/example/claims.jsonl --root paper/example`. A completed
run ends with exit status 0, also when quotations fail. Read `grounded` in
each certificate, or the accepted share in the manifest.

`verify` and `repair` write each record back with its results under one key,
`gtrex`. Other fields pass through unchanged and in input order, except an
inline `source`, which is left out of the output. Both commands refuse a
record that already has a `gtrex` field unless you pass `--replace-existing`.
`verify --at-offsets` requires `start` and `end` in every record and checks
only that span.

`repair` takes its threshold from `--calibration`, from `--threshold`, or
from the policy; otherwise it uses the uncalibrated default 0.65 and says so
on standard error. With `--calibration` it uses the threshold that
`calibrate` wrote, after checking that it was made for this policy's scorer
and pipeline. The manifest records the threshold and its source
(`calibration`, `threshold_flag`, `policy` or `default`). Both are `null`
under a policy that only verifies.

For an accepted record, `claim` holds the text that is kept: the source's own
characters when the repair rewrote it, and the model's wording otherwise. A
rejected record keeps its `claim` as given, with `gtrex.accepted` false;
`--drop-rejected` leaves rejected records out. `gtrex.claim_original` is the
model's wording. `gtrex.before` is the certificate of the quotation as given.
`gtrex.after` is the certificate of the stored text when the text changed.
Otherwise it is `null`, unless a located span failed verification
(`post_verify`). `gtrex.accepted` says the record was kept; `gtrex.grounded`
says its text verifies. An annotation is accepted and not grounded.
`--changes` adds the change record described in the Repair section.

`sensitivity` reports, for each built-in policy, the share of claims it
accepts and the share contained as one contiguous run at a tier it accepts.
With `--marker-pattern`, all three policies run with that pattern declared,
and the table prints the fingerprint each policy has with it.

`calibrate` reads JSON Lines of `{"score": ..., "faithful": true, "group":
...}`. `score` is a repair's `gtrex.alignment.score`, `faithful` is your
judgement of that repair, and `group` names what the example shares with
others, such as its document. By default it runs the risk method, and the
coverage method too when at least one example is faithful. When the risk
calibration fails, standard error says what was missing. For twelve faithful
examples that share the group `minutes-of-1840`:

<!-- example: calibrate-stderr -->
```
Risk calibration failed: 1 groups contribute more than one example (e.g. [('minutes-of-1840', 12)]); the binomial guarantee needs independent examples. Keep one example per group, or pass allow_repeated_groups=True and do not report the guarantee.
  note       the risk test did not run. Examples: 12; distinct groups: 1; repeated groups: 1; examples without a group: 0.
  note       with no unfaithful example accepted, alpha=0.05 and delta=0.05 need at least 59 independent examples, and more when some accepted examples are unfaithful.
  WARNING    the coverage threshold bounds recall on genuine repairs only. It is not a risk calibration, and `gtrex repair --calibration` refuses this report.
gtrex calibrate: risk calibration failed; exit status 1
```

The run still writes a coverage threshold and ends with exit status 1. At the
default `--alpha` and `--delta` (0.05 each) the risk test needs at least 59
independent examples. With 59 examples from 59 groups and no unfaithful one,
it certifies a threshold, and `repair --calibration` accepts the report.
`--allow-repeated-groups` (`allow_repeated_groups=True` in Python) runs the
test on examples that share a group and records the result as `uncertified`.
It does not lower the number of examples the test needs: the twelve examples
above still fail with it.

`audit-export` checks that a CSV export kept an evidence value for every
populated answer cell. By default an answer column starts with `Q` and a
digit, and its evidence column has the same name with `_evidence` added.

<!-- example: audit-export -->
```csv
filing,Q1_value,Q1_value_evidence,Q2_value,Q2_value_evidence
A-1,12 crowns,"The dues are 12 crowns a day.",N/A,"No dues are charged on feast days."
A-2,40 metres,[],yes,N/A
A-3,,,no,"The quay is closed in winter."
```

This export has 5 populated answer cells. 3 have evidence and 2 do not: in
row `A-2`, `[]` and `N/A` are placeholders, not evidence. The answer `N/A` in
row `A-1` counts as a populated answer, and it has evidence. The report says
`"complete": false`, and the exit status is 1. Without row `A-2` the export
is complete and the exit status is 0. Without the column `Q2_value_evidence`
the report names it in `missing_evidence_columns`, and the exit status is 1.
The audit checks that evidence is present. It does not verify the evidence.

For other column names, pass `--answer-prefix` and `--evidence-suffix`. The
digit is required only after the prefix `Q`. With any other prefix, every
column that starts with it is an answer column, unless its name ends with
the evidence suffix. When several answers share one evidence column, pass
`--evidence-map FILE`, a JSON object from answer columns to evidence columns
(see [EVIDENCE_MAP.example.json](EVIDENCE_MAP.example.json)). The map
changes which evidence column belongs to an answer column. It adds no answer
column.

Exit status is 0 on success. It is 1 when the input is invalid (the message
names the file, and the line of a bad record), when a requested calibration
fails, or when `audit-export` finds missing evidence. It is 2 for a usage
error, such as an unknown option. Output files are UTF-8, and so are records
and reports written to standard output. Messages and tables for the reader
use the encoding of the console.

## Calibration, precisely

A span passes the threshold when `score >= threshold`, and calibration uses
the same rule. The guards come after it and can still refuse the span.
`calibrate_risk` implements Learn-then-Test with fixed-sequence testing
over the observed scores (plus 1.0, or a grid you supply), using the exact
binomial tail as the p-value, and returns the least conservative certifiable
threshold among those candidates. The controlled quantity is the joint risk

    P(score >= threshold AND the repair is unfaithful)

for claims like the calibration claims that reach the alignment-score filter.
It is **not** `P(unfaithful | accepted)`, which is reported only as a point
estimate, and it does not cover claims accepted at verification or by
fragment salvage. The guarantee, `P(risk <= alpha) >= 1 - delta` over the
calibration draw, holds **only if the calibration examples are independent
draws from the claims you will repair**. Several examples from one document,
or several perturbations of one quotation, are not independent: give each
example a `group` (such as a document id), and `calibrate_risk` refuses
repeated groups. Overriding that is recorded in the calibration as
`uncertified`.

`calibrate_coverage` is split conformal on `1 - similarity`, giving
`P(a genuine repair is accepted) >= 1 - alpha` for exchangeable scores at the
same stage; the guards may still block some of those repairs afterwards.

A calibration records its target, stage, assumptions, a digest of its data,
and the identity of the scorer and pipeline its scores came from.
`gtrex calibrate` binds it to the policy that its options give. The labelled
rows carry no fingerprint, so gTrex cannot check which policy produced their
scores. Pass the policy options of the repair run that produced the scores
to `calibrate`, and pass them again to the repair run that uses the
threshold. In Python, pass
`policy=` to `calibrate_risk` or `calibrate_coverage`; without it the
calibration is unbound. A manifest or `repair --calibration` refuses an
unbound calibration and one made for another configuration, and the loader
rejects incompatible method revisions, acceptance rules, targets, stages and
unknown fields. This validates the file's declared format; it does not
protect it against deliberate editing. A threshold calibrated on synthetic
perturbations is calibrated for those perturbations. Use the certified value
at full precision (scores and thresholds are exported unrounded). A risk
threshold that is rounded down admits scores the certificate excluded, and a
coverage threshold that is rounded up rejects scores the guarantee counted.
Both functions raise `CalibrationError` rather than return an uncertifiable
threshold.

## Use with coding agents

The repository holds an agent skill, `skills/gtrex`, for coding agents that
read skill folders. It guides the agent through adding gtrex to an
extraction pipeline in your own repository: find where the pipeline asks a
model for quotations and which text the model saw, add `gtrex==1.4.9` to
your dependencies, verify every quotation and keep the certificates and a
run manifest, route failures to rejection, review or repair (repair stays
off unless you turn it on), audit exports for missing evidence, and add a
gate to your tests or CI. The skill tells the agent to show each change and
to ask before it installs a package or changes CI.

Install it with one line (this needs Node.js):

```bash
npx skills add orhung/gtrex
```

Other ways:

```bash
gh skill install orhung/gtrex gtrex                           # GitHub CLI
gemini extensions install https://github.com/orhung/gtrex      # Gemini CLI, as an extension
```

`gh skill install` installs into the current repository by default;
`gh skill install --help` names the option for an install in your home
folder, for all projects.

Without an installer, copy the folder `skills/gtrex` of a clone of the
repository into `~/.agents/skills/` (read by Codex, Gemini CLI, GitHub
Copilot and Cursor) or `~/.claude/skills/` (read by Claude Code).

Or give your agent this line, which installs the skill and the package in
one step:

```text
Install the gTrex skill: copy the folder https://github.com/orhung/gtrex/tree/main/skills/gtrex into your skills folder and run `pip install gtrex`. Then use the skill to add gTrex to this project's extraction pipeline.
```

Then ask the agent, for example, to add gTrex to the extraction pipeline.
The skill and `gemini-extension.json` are not part of the installed package.

## What it does not check

- **Entailment.** A verbatim quotation can be attached to the wrong entity,
  relation or direction. Containment (G1) does not establish field or claim
  support (G3, G4), and a paraphrase can support a claim without passing G1.
- **Recall.** Nothing here measures what the model failed to extract.
- **Other fields.** Verify the quotation, then validate your schema's other
  fields against it separately.

A rejected claim is not a detected hallucination. It is a claim the policy
will not vouch for, which also covers splicing, reordering, paraphrase,
parser artifacts, and a source that was not the document the model saw.

## Known limitations

- **Lexical boundaries are heuristic.** By default a match may not start or
  end inside a word, hyphenated term, signed figure, decimal, grouped number
  or time. HTML entities are decoded before the edges are checked, and
  apostrophe-suffixed names and sentence punctuation are allowed. Scripts
  that do not separate words with spaces need a language-specific tokenizer.
  `match_boundaries=False` turns the check off.
- **"Sound" is an assumption.** Case folding merges `mW` and `MW`, and
  typography folding merges a minus sign with a hyphen. Choose the ladder for
  your domain.
- **The guards are partial, and they read English** (see above). A malformed
  number, or one written with a fraction character such as `1½`, must match
  verbatim, and a superscript is a separate figure. The numeric guard ignores
  physical units, uncommon scale words and many sign conventions. The
  polarity guard misses some shifted negation scopes and negation by prefix
  (`limited` against `unlimited`). It counts the month "May" as a modal, and
  it can refuse a valid repair because of a negation earlier in the sentence,
  such as in a preceding clause or table row. The guards run on alignment
  repair, not on claims that already verify as literal source text.
- **The fingerprint covers the configuration**, including every
  normalization step's id, version and parameters, plus the verifier
  revision. It is not a hash of the code, so report the package version with
  it.
- **Unicode.** Normalization is per character, so a decomposed accent does
  not match its precomposed form. Verdicts depend on Python's Unicode
  database, which the manifest records; the same fingerprint under another
  database is not a claim of identical verdicts.
- **Calibration is synthetic until you label your own repairs.** The
  guarantees hold for the population the calibration examples were drawn
  from, at the alignment stage only.
- **Repair.** Substitution trusts the aligner's best span above your
  threshold. Opted-in salvage keeps one verified fragment and records what it
  dropped; what was dropped is not certified.
- **Speed.** A source is normalized once for each tier that a quotation
  needs, and the result is reused. Build one `Verifier` per source document,
  not one per quotation.

## Upgrading

1.4.9 keeps the verifier revision (7), the scorer revision (4) and the
built-in fingerprints of 1.1.0:

| Policy | Fingerprint in 1.1.0 and 1.4.9 |
|---|---|
| `STRICT` | `5d19090f1289b5d1` |
| `DEFAULT` | `e7f3cb264417247b` |
| `PERMISSIVE` | `1c08d07c06721bdd` |

The additions of 1.4.9 add no policy field. Two are options: `gtrex
sensitivity --marker-pattern`, and `gtrex repair --changes` with
`word_changes`. `python -m gtrex` is a second way to start the command line.
Two changes need no option: a failing `gtrex calibrate` prints more detail on
standard error, and a marker pattern that cannot be compiled is refused as an
invalid pattern. The changelog lists them.

Policy files of schema 1 (written by 0.1.0a1, or by the package under its
earlier name `groundcheck`) and of verifier revisions 2 to 6 (0.1.0a2 to
1.0.0) load into revision 7 with a warning and get a new fingerprint. The old
one is kept in `migrated_from`. Revision 6 files (0.1.0b1 to 1.0.0) keep
every setting as written. Older files also take the defaults they lacked;
`docs/DECISIONS.md` lists them. A calibration stays bound to the policy it
was made for, so redo it after a migration. The repository includes the
0.1.0b4 default policy as
`tests/fixtures/gtrex-0.1.0b4-policy.json`. Its stored fingerprint is
`63c0146e38cdb3cd` (`df7bcdec27c3b89e` once migrated to revision 7).

## Export as W3C PROV

`paper/prov_export.py` in the repository exports the certificates and the
manifest of a `gtrex verify` run as W3C PROV-JSON. It is a repository script
and not part of the installed package; `paper/README.md` describes it, and
`paper/example` holds a run on invented text with its export.
