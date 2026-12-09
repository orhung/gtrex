# Every decision this tool makes for you

Nothing below is a neutral default. Each one is a judgement about what
"quoted from the source" means, and each one moves the grounding rate you will
report. This document exists so that you can disagree with any of them
deliberately rather than inherit them by accident.

Each entry gives the parameter, what it assumes, what it costs, and when to
change it. Every parameter here is part of the policy that `Policy.fingerprint`
digests, together with the verifier revision, so a grounding rate is only
comparable to another one carrying the same fingerprint. The fingerprint is a
digest of the configuration, not of the code: report the package version and
the Unicode database version next to it (the run manifest records all three;
see section 12).

Print the active set at any time:

```bash
gtrex explain --policy default
```

---

## 1. The normalization ladder

**Parameter:** `ladder_name` (`default` | `strict`), or a custom `Ladder`.

Each rung applies one more normalization to both the claim and the source
before asking "is the claim inside the source?"
The tiers are cumulative and ordered, so the answer to "at which tier does
this quotation first match?" is a well-defined measure of how far the model's
text drifted from the document's.

| Tier | What it forgives | Sound? |
|---|---|---|
| `exact` | nothing (after declared layout markers become spaces) | yes |
| `whitespace` | line breaks, indentation, repeated spaces, and other space characters such as the non-breaking space | yes |
| `typography` | HTML entities, curly quotes, dashes and minus signs, hyphen variants, the ellipsis character, soft hyphens and zero-width characters, Unicode compatibility forms (with the exceptions below) | yes |
| `case` | capitalization | yes |
| `skeleton` | **all punctuation, symbols and spacing: every character that is not alphanumeric** | **no** |

**"Sound" is a declared assumption, not a proof.** A tier is marked sound when
the policy's author regards everything it forgives as presentation rather
than content *in this domain*. That can fail: case folding merges `mW` and
`MW`, and typography folding merges a minus sign with a hyphen. The flag and
each tier's rationale are written into every manifest so a reader can
disagree. `skeleton` is unsound even on ordinary text, and the counterexample
is not hypothetical:

```
"Operating loss was ($10.0 million)."  ->  operatinglosswas100million
"Operating loss was $100 million."     ->  operatinglosswas100million
```

Sign, scale, and parenthetical negation all vanish. A rate counted through
the skeleton tier includes such collisions, so its gain over the rate at
`case` is not evidence about the model.

- **Default:** `default` ladder, accepting through `case`.
- **Change it when:** casing carries meaning in your domain (ticker symbols,
  defined terms, gene names, units, case-sensitive identifiers). Use
  `ladder_name="strict"`, which stops at `typography` and keeps case. Set it
  in Python or in a policy file; the command line has no flag for it. It is
  not the built-in `STRICT` policy (`--policy strict`), which uses this
  ladder and also accepts only `exact`, rejects ellipses and turns repair
  off.
- **Cost of the strict ladder:** a few points of recall on models that
  lowercase their output.

**A match must cover whole source characters.** Some folds expand one
character into several: `¼` into one, fraction slash, four; `ﬁ` into `fi`;
`ß` into `ss`. A normalized match may not begin or end inside such an
expansion, because it would map back to the whole original character while
having matched only part of it (`Ownership: 1` is not in `Ownership: ¼`). The
located source span, normalized on its own, must also reproduce the
normalized claim. When the first occurrence fails either test, the verifier
tries the next one.

**Fractions do not fuse with digits.** Per-character folding would turn `1½`
(one and a half) into one, one, fraction slash, two: eleven halves. A
composite numeric form (a vulgar fraction, a circled or parenthesized number,
a digit with a full stop) is folded only when no digit touches it; `½ cup`
still matches its folded spelling. Superscripts and subscripts are never
folded (`2023¹` is not `20231`).

**Custom ladders.** A ladder is built from registered transforms: each step
has an id, a version and parameters, which are serialized with the policy
and digested by its fingerprint, so `Policy.from_dict` can rebuild a custom
ladder exactly. Built-in steps (`casefold`, `nfkc`, `separate_markers(pattern)`,
...) are registered already. Wrap your own function in
`gtrex.normalize.Transform` and call `register_transform` before building the
policy (and before loading it elsewhere); an unregistered callable is refused
when the policy is constructed. A custom ladder needs its own `ladder_name`:
it may not borrow `default` or `strict`, and a serialized built-in ladder that
differs from the built-in one is refused on load rather than replaced.

---

## 2. Where the ladder is cut

**Parameters:** `accept_through`, `allow_unsound`.

The tier at which containment stops counting as grounded. Defaults to the
last *sound* tier. Setting it to `skeleton` raises a `ValueError` unless you
also pass `allow_unsound=True`, so an unsound tier is never counted by
accident.

- **Report both.** `Manifest.headline()` always gives the accepted rate *and*
  the `exact` floor. The gap between them is the share of your grounding claim
  that rests on normalization rather than on the model.
- **Two rates, labelled apart.** The headline rate is the share of claims the
  policy accepts, the mean of the individual `grounded` verdicts, stitched
  acceptances included. The ladder's cumulative rates (`rate_at`) count only
  claims contained as one run; a stitched claim has no tier. The two differ
  only under `require_contiguous=False`.

---

## 3. Layout markers from your parser

**Parameter:** `marker_pattern` (regex, default `None`).

If your HTML-to-text stage injects sentinels — `[[HEADING_CANDIDATE]]`, cell
delimiters, page markers — they sit in the source text but not in the
model's quotation, so a quotation that crosses one does not match at a sound
tier.

**An undeclared marker lowers the grounding rate, and nothing in the output
points to the parser**: the quotations that cross one come back `unlocated`
or `grounded_loose`. If your parser injects anything, declare it here.

<!-- example: marker-pattern -->
```python
from gtrex import Policy, verify

policy = Policy(marker_pattern=r"\[\[/?HEADING_CANDIDATE\]\]|\|")
parsed = "[[HEADING_CANDIDATE]]Dues[[/HEADING_CANDIDATE]]\nnorth quay|12 crowns\n"

cert = verify("north quay 12 crowns", parsed, policy)
assert cert.grounded and cert.tier == "exact"
assert cert.span_text == "north quay|12 crowns"         # the source's characters
assert not verify("north quay12 crowns", parsed, policy).grounded
```

Each declared marker is replaced by one space, in the source and in the
claim. The space preserves the boundary between two cells: with the marker
deleted, `north quay|12 crowns` would read `north quay12 crowns`. Offsets and
`span_text` refer to the source as given, markers included. The
aligner uses the same marker-aware projection and maps its chosen span back
to original source offsets. The older `strip_markers` operation remains
available for serialized custom ladders, but is no longer the built-in default.

Because a marker becomes a space, a claim that crosses a marker on a line of
its own, such as a page number, differs from the source in whitespace and
matches at the `whitespace` tier, not at `exact`. Verification does not
compare text that the pattern matches, so write the pattern as narrowly as
the parser's output allows. The repair guards read a claim as given: a figure
inside a marker that the claim carries still counts for the numeric guard.
The guide (`guide.md`) has recipes for heading tags, cell separators, page numbers,
running headers, bold marks and U+FFFD.

**Parameter:** `match_boundaries` (default `True`).

The verifier checks the edges of each located quote against an entity-decoded
view of the original source. It rejects clipped words, hyphenated compounds,
signed figures, decimal and grouped figures, and times. The alignment repair
stage applies the same check to its chosen source span before substitution.
The rule allows possessive apostrophes, em-dash sentence separators and
common parser joins such as `ServicesAny`. It does not segment Chinese,
Japanese, Korean or Thai words. Set this switch to `False` only when historical
literal-substring behavior is required; report the resulting fingerprint.

---

## 4. Ellipses and stitched quotations

**Parameters:** `ellipsis_policy` (`reject` | `fragments` | `ignore`),
`min_fragment_tokens`, `require_contiguous`.

A model that returns `"We depend on suppliers ... could materially affect
results"` has not necessarily fabricated anything — but it has not returned a
quotation either. The three positions:

- **`reject`** — a quotation with an ellipsis is not verbatim. Cleanest, most
  conservative, loses genuine evidence.
- **`fragments`** *(default)* — check each fragment separately and record how
  many were found. The whole is still reported as `stitched`, **not**
  `grounded`, unless you also set `require_contiguous=False`.
- **`ignore`** — treat `...` as ordinary characters.

**Why this matters quantitatively.** In one 10-K corpus, one model joined
fragments with an ellipsis in 8,787 records whose every fragment occurs in the
filing. Counting them as grounded inflates that model's rate on identical
output.

Fragment presence does not establish original order, proximity, or that the
qualifications between the fragments were preserved. `require_contiguous`
defaults to `True` for that reason.

`min_fragment_tokens` (default 8) stops fragments like "the Company" or "we
believe" from counting as located evidence. A short fragment is still
counted: it is recorded as `too_short` in `fragment_statuses`, it is not
verified, and it prevents a stitched verdict. Otherwise `<a verbatim
sentence> ... but not anymore` would pass as "all fragments found" while
saying the opposite of the source. Empty fragments (an ellipsis at either end,
or two in a row) are not counted.

`ellipsis_policy` governs **verification**: the verdict on the claim as
given. It does not promise that the repair cascade rejects such a claim. A
claim with an ellipsis that fails verification can still be repaired by
substitution if the aligner finds a span above threshold, and, if salvage is
enabled, by keeping one fragment (section 6a).

---

## 5. Over-long quotations are verified whole

There is no clipping parameter. Earlier versions clipped every claim to its
first 60 tokens before comparing, which certified a quotation whose opening
was verbatim and whose tail was invented. A claim is now verified as given,
however long: a verbatim over-long quotation is still grounded, and one with
an invented continuation is not.

That is a statement about *verification*. If a near-miss should be rescued,
that is the repair cascade's job, and a repair can store a source span
*shorter* than the claim: the aligned region, or a salvaged fragment. The
record then carries two certificates, and they certify different texts:
`before` certifies the claim as given (and says it did not verify), `after`
certifies the stored text. Neither says the stored text means everything the
original claim meant.

---

## 6. What to do with a near-miss

**Parameter:** `repair_mode` (`off` | `substitute` | `annotate`).

- **`off`** — verify only. A claim the policy accepts is kept exactly as
  given; everything else is rejected.
- **`substitute`** *(default)* — locate the source span and **replace the
  model's text with the document's own characters**. The record then quotes
  the filing rather than the model.
- **`annotate`** — keep the model's wording and attach the located span, its
  text, offsets and scores as evidence.

| Mode | Claim already grounded | Near-miss above threshold (guards pass) | Otherwise |
|---|---|---|---|
| `off` | kept as given, `accepted` | rejected | rejected |
| `annotate` | kept as given, `accepted` | kept as given, `annotated`, with the span | rejected |
| `substitute` | replaced by the source's characters (`accepted` if identical, else `normalized`) | replaced by the located span, `substituted` | rejected |

Use `substitute` when readers of the output need exact substrings of the
source next to the model's wording, and review the substitutions where the
wording matters. Use `annotate` or `off` when the stored quotation must not
be rewritten. `substitute` changes the data: `Repair.as_dict()["changed"]` and
the action name (`normalized`, `salvaged`, `substituted`) say exactly how, and
the result keeps the model's own wording (`claim_original`) next to the
certificate of the claim as given (`before`) and of the text now stored
(`after`, present only when the text changed). Both repairing modes use a
substitution threshold (section 7).

**Retained is not grounded.** `accepted` says a record keeps a text;
`grounded` says that text verifies. An annotation is accepted and not
grounded: its text is the model's wording, which did not verify. Report the
two separately (`RepairSummary` has `retained` and `grounded`).

**Substitution happens even on a successful match at a sound tier past
`exact`.** If the model typed a straight apostrophe where the filing has a
curly one, the stored record gets the filing's. In `substitute` mode every
accepted quotation in the output is therefore an exact substring of the
source. For that reason a stitched claim, even one the policy accepts with
`require_contiguous=False`, is not stored as it stands in `substitute` mode:
it has no single source span, so it goes through the cascade like any other
near-miss.

### 6a. Fragment salvage

**Parameter:** `salvage_policy` (`off` | `longest_grounded`, default `off`).

A claim that splices two passages with an ellipsis can be rescued by keeping
the longest fragment that verifies on its own (`longest_grounded`). That
fragment is genuine, but what was dropped may have qualified or contradicted
it, so salvage is **off by default** since 0.1.0a2. When enabled, the result
records the kept fragment, its certificate, every discarded fragment, and a
caveat that the discarded content and any meaning of the original that
depended on it are not certified. In `annotate` mode the claim is kept and
the salvage is attached as evidence. The repair threshold does not calibrate
salvage; salvaged records are outside the calibrated stage (section 7).

---

## 7. The substitution threshold — *calibrate this one*

**Parameter:** `repair_threshold` (default: unset, `None`).

The similarity at or above which a near-miss is repaired rather than
rejected. The right value depends on your documents, your models, and how
much you mind a wrong quotation relative to a lost one, so the policy sets
none.

**Unset means 0.65, with a warning.** When the policy sets no threshold and
no calibration supplies one, a repair uses `DEFAULT_REPAIR_THRESHOLD` (0.65).
`Repairer` emits `DefaultThresholdWarning` once, when it is created,
`gtrex repair` prints a note on standard error, and each result records
`threshold` and `threshold_source="default"`. A policy with
`repair_mode="off"` has no threshold, and its results record none. The policy
field stays `None`, so the fingerprint still says that nobody chose a
threshold. The run manifest of `gtrex repair` records the threshold and where
it came from: `calibration`, `threshold_flag`, `policy` or `default`.

**0.65 is inherited, not derived.** It is the value used by the pipeline this
package was extracted from. It was not chosen against measured error, and on
another corpus it bounds nothing. `LEGACY_REPAIR_THRESHOLD`, the name the
value had before 1.1.0, is kept as an alias.

Use `gtrex calibrate` where the repair rate matters. Label repairs as
faithful or not
(`{"score": 0.91, "faithful": true, "group": "doc-17"}` per line; labels must
be JSON booleans; scores are the aligner's, at full precision) and get a
threshold with the guarantee it carries, then hand it to `repair`:

```bash
gtrex calibrate labelled.jsonl -o calibration.json --alpha 0.05 --delta 0.05 --compare 0.65
gtrex repair claims.jsonl -o repaired.jsonl --calibration calibration.json --manifest run.json
```

**One threshold rule.** A span passes the threshold when
`score >= threshold`, in deployment and in calibration alike, and scores are
exported unrounded so that a threshold chosen on exported scores makes the
same decision on the raw ones. The guards of section 8 come after the
threshold and can still refuse the span.

**Span limits.** Even above threshold, gtrex requires
`min_repair_coverage=0.7` and `max_source_expansion=1.5` by default (the span
guard, section 8c). These limits are fingerprinted policy fields. Calibrate
the threshold again after changing them or upgrading a verifier/scorer
revision.

Two different procedures are available, and they are not interchangeable:

| Function | Controls | Use when |
|---|---|---|
| `calibrate_risk` | P(score ≥ τ and unfaithful) ≤ α, except with probability δ | you need a bound on repairs that pass the threshold and are unfaithful — the usual case |
| `calibrate_coverage` | P(a genuine repair has score ≥ τ) ≥ 1−α | you need a bound on genuine repairs lost at the threshold |

A coverage threshold is not a risk certificate: it says nothing about the
repairs it accepts that are wrong. `gtrex repair --calibration` accepts a
risk calibration only.

`delta` is the failure probability of the guarantee over the calibration
draw; the confidence is `1 - delta`.

**How many examples.** With no unfaithful example among those accepted, the
risk test passes at the default `alpha=0.05` and `delta=0.05` from 59
independent examples on, and it needs more when some accepted examples are
unfaithful. When the risk calibration fails, `gtrex calibrate` prints the
number for the levels you chose on standard error.

**What the risk bound is about.** It is a *joint* rate over one stage and one
population: among claims like the calibration claims that reach the
alignment-score filter, the probability of being accepted there *and*
unfaithfully repaired. It is not `P(unfaithful | accepted)` (reported only as
a point estimate), and it says nothing about claims accepted earlier, at
verification (normalization tiers) or by fragment salvage. The guards only
ever reject, so they cannot raise the joint risk on that population, but they
do lower the acceptance rate a coverage guarantee describes.

**Candidates and ties.** `calibrate_risk` tests candidate thresholds from the
most conservative down and stops at the first it cannot certify. The
candidates are the observed scores at full precision plus 1.0 (or a grid you
supply), and the result is the least conservative certifiable one *among
them*, always a finite number in [0, 1]. Tied scores are decided by the same
`>=` rule used in deployment, so a population of repairs that are all labelled
faithful and all score 0.9 certifies 0.9. The threshold can accept none of
the calibration examples
(1.0 is certifiable whenever enough examples score below it); the calibration
notes then say so, because such a threshold says nothing about yield.
Choosing candidates from the data is valid here because the loss is monotone
in the threshold: the event "the returned threshold has risk above α" is
contained in a single test at a fixed threshold rejecting, which happens with
probability at most δ. The argument is written out in `gtrex.conformal`.

Neither procedure assumes a score distribution, but both assume something
about how the calibration set was drawn:

- `calibrate_risk` needs the examples to be **independent** draws from the
  claims you will repair. Several examples from one document, or several
  perturbations of one quotation, are not independent; give each example a
  `group` (the document id) and it refuses repeated groups.
  `--allow-repeated-groups` overrides that, and the calibration is then
  recorded as `uncertified`. Unique groups do not prove independence; they
  rule out one known violation, and the record says what was checked
  (`assumptions.group_check`).
- `calibrate_coverage` needs the scores to be exchangeable with deployment.
- A synthetic perturbation benchmark supports claims about that benchmark.
  For a threshold you will rely on, label repairs the models actually needed.

**Binding.** A calibration records the identity of the policy its scores came
from, minus the threshold itself (`pre_threshold_fingerprint`: the scorer,
ladder, ellipsis, salvage, repair-mode and guard settings, and upstream
provenance). `gtrex
repair --calibration` and `Manifest` refuse a calibration bound to any other
configuration, and one that is not bound at all, including every calibration
written by 0.1.0a1. `gtrex calibrate` binds to the policy selected with
`--policy` or `--policy-file` (the default policy if neither is given); in
Python, pass `policy=` to `calibrate_risk`.
For current-schema files, loading checks the exact `>=` acceptance rule,
method revision, target, stage, risk `delta`, and known fields. Binding also
checks the scorer and verifier revision fields. These are consistency checks,
not a signature or proof that someone has not deliberately edited the file.

Use the certified threshold at full precision. If you must round, round a
risk threshold up and a coverage threshold down. A lower risk threshold
admits scores the certificate excluded. A higher coverage threshold rejects
scores the guarantee counted, and `Manifest` refuses it. Both procedures
refuse to return a threshold when the calibration set is too small, rather
than returning one that looks calibrated and is not, and `gtrex calibrate`
exits with status 1 if any calibration it ran failed.

---

## 8. The guards: four checks after the threshold

A risk calibration bounds a rate: the probability that a claim passes the
threshold and is repaired unfaithfully. Within that rate it still admits
single edits that score high and reverse a statement, such as a dropped `not`
or a changed figure. Such edits get a check of their own instead of a
threshold.

Four guards run on a located span, in this order. The first one that fails
rejects the repair, and the result's `stage` names it:

| Order | `stage` | Section | Refuses a span that |
|---|---|---|---|
| 1 | `numeric_guard` | 8a | lacks a figure or scale word of the claim, reorders its figures, or changes a sign |
| 2 | `polarity_guard` | 8b | differs from the claim in watched negation or modal words, or lacks or reorders the claim's direction words |
| 3 | `span_guard` | 8c | covers too little of the claim, or is much longer than the claim |
| 4 | `boundary_guard` | 8d | starts or ends inside a word or a number |

In `substitute` mode a span that passes all four is then verified like any
claim. If it is not grounded under the policy, the repair is rejected with
`stage="post_verify"`. In `annotate` mode the claim is kept after the four
guards, with the span attached.

The numeric and the polarity guard exist because of one pathology: a record
that is **verbatim source text and still does not say what the model
extracted**. That is worse than a rejection, because a later check of the
quotation passes: it verifies. The span and the boundary
guard refuse a span that is not a fair replacement for the claim: one that
matches only part of it, swallows much more than it, or cuts a token.

The guards are consulted **only for spans the threshold would otherwise have
accepted**. A claim already below threshold is rejected on score, and its
`stage` says `alignment`. This keeps the reported guard counts honest: they
measure what the guards caught that the threshold would have let through,
which is the only reason to have them. Because only the first failing guard
is named, a count by guard depends on this order.

The guards are partial checks. No guard shows that a substituted span says
what the claim said.

### 8a. The numeric guard

**Parameter:** `numeric_guard` (default `True`).

Refuses a substitution when the claim contains a number the located span does
not. A similarity score does not show such a change when the other words
match:

```
claim: "Operating loss was $100 million"
span:  "Operating loss was ($10.0 million)"
score:  0.75   ->  above the default threshold of 0.65
```

Five of six tokens agree, so the score is high. Substituting would produce a
record that is *verbatim source text* and still contradicts what the model
extracted — wrong by an order of magnitude and wrong in sign.

The figure check is one-directional: a span carrying *more* figures than the
claim can pass this guard, subject to the independent span-expansion limit.
Claimed figures must appear in the
same order, with repetitions preserved; swapping `5%` and `10%` is rejected.
One exception covers a wrapped table row, where a parser can emit a value
before its label: when the span has a line break and a run of three or more
spaces, and the claim has no line break, the same figures in another order
pass.
Adjacent unary `-`, Unicode minus and `+` signs on decimal figures are also
compared, including compatible Unicode/HTML spellings and a sign immediately
before the aligned span. Signed occurrences stay in order, so reversing
`+5%, -5%` to `-5%, +5%` is rejected. Offset-preserving projection also
recovers an adjacent sign through an arbitrarily long run of invisible format
characters. Accounting parentheses around a single figure, including
`$(3.5)`, are read as negative. A claimed common scale word such as
`million` must occur in the selected span; physical units and spelled-out
numbers remain outside this partial check.

Numbers are read by the **English convention**: `,` groups thousands in
threes, `.` marks the decimals, and a leading `.` starts a decimal. So `1,200`
matches `1200`, `88.50` matches `88.5` and `.5` matches `0.5`, while `10.0`
and `100`, `.5` and `5`, and `.05` and `05` stay distinct. A number that does
not fit the convention (`1,2`, a European `1.200,50`) is compared verbatim,
so it only ever matches itself; nothing here parses other locales. Values are
compared as strings, never as binary floats. A `.` after a letter or another
`.` is punctuation (`No.5` is 5). Digits in other scripts (fullwidth,
Arabic-Indic) count as digits. A fraction or other composite numeric form is
part of the figure it touches, and makes it compare verbatim: `1½%` is not
`1%`. A superscript or subscript run is a figure of its own, so `10²` carries
`10` and `²`, and a footnote marker neither fuses with a year nor vanishes.

- **Turn it off** only for prose where no figure is load-bearing. The policy
  fingerprint records that you did.

### 8b. The polarity guard

**Parameters:** `polarity_guard` (default `True`), `polarity_tokens`.

Refuses a substitution when the claim and located span disagree about watched
negation or modality. It also checks negative words in up to twelve nearby
words before the span, within the same clause, to catch negations clipped by
local alignment. A dropped `not` reverses a statement while leaving
almost every token intact:

```
claim: "We believe that we will be able to compete effectively"
span:  "We believe that we will not be able to compete effectively"
score:  0.97   ->  above a threshold of 0.90
```

A threshold cannot tell this edit from a harmless one-word difference with
the same score, which is why this is a check and not a weight.

**For negation and modal words this is an equality test, not a subset test.**
The numeric guard lets a span carry more figures than the claim. Here a `not`
on one side only means that the other side dropped it, so both directions are
compared.

Truncation within a clause remains eligible when it preserves the watched
words in order. Fourteen of the default words are direction words: `less`,
`more`, `minimum`, `maximum`, `insufficient`, `sufficient`, `inability`,
`ability`, `increase`, `increased`, `decrease`, `decreased`, `higher` and
`lower`. They follow a looser rule: the direction words of the claim must
appear in the span in the same order, and the span may hold more of them. The
guard reads an `n't` contraction as `not`. The clause
boundary heuristic recognizes sentence punctuation and a comma followed by a
coordinator such as `but`; single line breaks, HTML entity terminators and
parenthetical punctuation, common titles and lowercase abbreviation
continuations stay inside the clause. It is not a
syntactic parser; a moved negation can
still attach to a different action without changing watched-word order.

`polarity_tokens` is the watched vocabulary. The default is English negation
and modality (`not`, `no`, `never`, `cannot`, `unless`, `may`, `will`,
`could`, `must`, `expects`, `believes`, …). **Replace it wholesale for another
language**, and narrow it if your domain uses one of these words as a term of
art. Entries must be single words the tokenizer can match; phrases and
contractions such as `no longer` and `didn't` are rejected rather than silently
stored as ineffective settings. HTML entities, Unicode compatibility and
format characters, combining grapheme joiners and line-end hyphenation are
folded before watched words are counted. The resolved
set is in the fingerprint.

With a vocabulary of your own, the guard requires the same watched words in
the same order in the claim and in the span. The looser rule applies to the
fourteen direction words above, and the check before the span to eighteen
negative words: `not`, `no`, `never`, `cannot`, `nor`, `none`, `neither`,
`without`, `unable`, `unlikely`, `fail`, `fails`, `failed`, `unless`,
`nothing`, `absent`, `lack` and `lacks`. Both act on these words only when
your vocabulary contains them.

### 8c. The span guard

**Parameters:** `min_repair_coverage` (default `0.7`), `max_source_expansion`
(default `1.5`).

Refuses a span when the alignment matches less than `min_repair_coverage` of
the claim's tokens, or when the span has more than `max_source_expansion`
times as many tokens as the claim. Declared markers inside the span are not
counted. A span can clear the threshold and still fail here, as when the two
ends of a claim match the two ends of a long passage:

```
claim: "The quay shall be swept each morning ... before the first ferry of the day arrives."
span:  "The quay shall be swept each morning, the lamps trimmed, the ropes coiled, the bell
        rung twice and the gate opened before the first ferry of the day arrives."
score:  0.74   ->  span_guard: 33 source tokens for 19 claim tokens
```

The limit is a ratio, so it stops a long fill and lets a short one through. A
claim whose ellipsis left out four words can be substituted with those words
restored. Whether that changes what the record says is not checked (see
section 4 and the guide, "Quotations with an inner ellipsis").

- **Change them** only with a calibration made under the new values: both are
  in the fingerprint and in the pre-threshold identity.

### 8d. The boundary guard

**Parameter:** `match_boundaries` (default `True`; section 3).

Refuses a span that starts or ends inside a word, a number or another lexical
unit, by the rule that verification applies to a located quotation. A local
alignment ends where its score peaks, and that can be in the middle of a
token the parser glued together:

```
claim: "The tenant shall keep the quay in good repair at all times."
source: "Page 7The tenant shall keep the quay in repair at all times."
span:  "The tenant shall keep the quay in repair at all times."   ->  boundary_guard
```

The span begins right after the digit of a page marker, so the stored text
would start inside the token `7The`. Declaring the page marker (section 3)
removes the cause. With `match_boundaries=False` this guard passes every
span.

The four refusals above, as code:

<!-- example: four-guards -->
```python
from gtrex import Policy, Repairer

policy = Policy(repair_threshold=0.65)      # set here, so no default-threshold warning


def stage(claim, source):
    result = Repairer(source, policy).repair(claim)
    assert result.action == "rejected" and result.alignment.score >= 0.65
    return result.stage


assert stage(
    "Operating loss was $100 million",
    "Operating loss was ($10.0 million)",
) == "numeric_guard"
assert stage(
    "We believe that we will be able to compete effectively",
    "We believe that we will not be able to compete effectively",
) == "polarity_guard"
assert stage(
    "The quay shall be swept each morning ... before the first ferry of the day arrives.",
    "The quay shall be swept each morning, the lamps trimmed, the ropes coiled, the bell "
    "rung twice and the gate opened before the first ferry of the day arrives.",
) == "span_guard"
assert stage(
    "The tenant shall keep the quay in good repair at all times.",
    "Page 7The tenant shall keep the quay in repair at all times.",
) == "boundary_guard"
```

---

## 9. How the source span is found

**Parameters:** `AlignmentParams` — `seed_ngram`, `match_score`,
`mismatch_score`, `gap_open`, `gap_extend`, `max_regions`,
`region_pad_tokens`, `coverage_weight`, `case_sensitive`.

Seeded local alignment: index the source by token *k*-gram, cluster seed hits
on the alignment diagonal, and run affine-gap Smith-Waterman inside the few
regions that could plausibly win.

**What this replaces.** The common implementation cuts the source into
sentences, pads them into fixed-width windows, and scores every window with
`difflib.SequenceMatcher`. That scheme has three defects: it can only return
spans starting on a stride boundary, it cannot return a span that straddles a
sentence boundary, and its cost grows with document length rather than with
shared content. It also needs two parameters (window width, stride), and the
score of one quotation changes with their values. Neither parameter exists
here.

- `coverage_weight` (default `0.65`) blends token coverage against the
  normalized alignment score. Raising it favours recall of paraphrase;
  lowering it favours precision on reordered text. Both components are
  reported separately on every `Alignment`, so the blend is auditable.
- `seed_ngram` (default `3`) trades index size against sensitivity. Claims
  shorter than *k* tokens fall back to single-token seeding automatically.
- **Validated on construction:** `seed_ngram` and `max_regions` are integers
  ≥ 1; `region_pad_tokens` an integer ≥ 0; `match_score` a finite number
  > 0; `mismatch_score`, `gap_open` and `gap_extend` finite numbers ≤ 0 (a
  positive penalty would reward mismatches and gaps); `coverage_weight` a
  finite number in [0, 1]; `case_sensitive` a bool. Booleans are not
  accepted as numbers, and `2` and `2.0` are the same configuration.
- The score is exported at full precision, together with the located span's
  text and offsets, so an annotation can be checked without the source.

---

## 10. Span hygiene

**Function:** `trim_span` (always on).

A local alignment stops wherever its score peaked, which is regularly in the
middle of a parenthetical. Returned spans have dangling punctuation trimmed
and unbalanced brackets resolved.

**Brackets are extended, not trimmed, when the partner is within reach** (48
characters). Trimming the opener off `($10.0 million` would yield `$10.0
million` — and in financial text that bracket is what marked the figure
negative. Turning a loss into a profit is not a formatting fix.

---

## 11. What is *not* checked

Be clear about the boundary of the claim this tool supports.

- **Semantic entailment.** A verbatim quotation can still be attached to the
  wrong entity, the wrong relation, or the wrong direction. Containment does
  not establish support, and a paraphrase can be supported without being
  contained. Pair it with an entailment or adjudication step.
- **Recall.** Nothing here measures what the model failed to extract.
- **Whether the source is the right source.** The certificate carries a
  `source_sha256`; checking that it is the document you meant is yours.
- **Attribute grounding.** If your schema has fields beyond the quotation —
  a category, a strength, a date — those are unverified by this tool. Verify
  the quotation, then validate the fields against it separately.

A rejected claim is **not** a detected hallucination. It is a claim this
policy will not vouch for, which also covers splicing, reordering, paraphrase,
parser drift, and a source document that was not the one the model saw.
Reporting rejections as a hallucination rate overstates what was measured.

Containment respects lexical boundaries by default (`match_boundaries=True`):
`Revenue was $10` is not grounded in `Revenue was $100 million`. With
`match_boundaries=False`, matching falls back to literal substring containment
and the same claim is grounded.

---

## 12. Identity, reproducibility and migration

A policy has three identities, all in the manifest (`policy_identities`):

- **`fingerprint`** — the whole configuration: every field, including each
  normalization step's registered id, version and parameters (so a marker
  regex is part of it), plus the verifier revision. Tier rationales and a
  migrated policy's `migrated_from` record are written out but not digested:
  they document, they do not change a verdict.
- **`pre_threshold_fingerprint`** — the same without `repair_threshold`. A
  calibration is bound to this, so it can never be bound to the threshold it
  produced. It keeps `repair_mode`, because the mode decides which claims
  reach the alignment stage (a stitched claim the policy accepts stops at
  verification except in `substitute` mode).
- **`scorer_fingerprint`** — the aligner's parameters and scorer revision
  alone: the identity of the number a threshold is compared with.

`upstream` provenance is deep-copied and frozen when the policy is built
(nested lists become tuples), must be JSON-compatible, and is exported as a
detached copy, so neither the caller's dict nor an exported one can change a
policy's fingerprint after the fact.

**Execution identity.** Normalization uses Python's Unicode database. The
manifest records its version (`tool.unicode_version`) next to the package
version and verifier revision. The fingerprint deliberately does not include
it, so that one configuration has one fingerprint, but the same fingerprint
under another Unicode database is not a claim of identical verdicts.

**Loading older files.** This release writes schema `gtrex/policy/2` at
verifier revision 7. `Policy.from_dict` loads older policy files as follows:

| Written by | Schema | Verifier revision | Loads as revision | Warning | What changes |
|---|---|---|---|---|---|
| `groundcheck` (the package's earlier name) | `groundcheck/policy/1` | recorded, not used | 7 | yes | new fingerprint; later defaults taken; fragment salvage off; claims no longer clipped |
| 0.1.0a1 | `gtrex/policy/1` | recorded, not used | 7 | yes | new fingerprint; later defaults taken; fragment salvage off |
| 0.1.0a2 | `gtrex/policy/2` | 2 | 7 | yes | stored fingerprint checked; later defaults taken; new fingerprint |
| 0.1.0a3 | `gtrex/policy/2` | 3 | 7 | yes | as for revision 2 |
| 0.1.0a4 | `gtrex/policy/2` | 4 | 7 | yes | as for revision 2 |
| 0.1.0a5 | `gtrex/policy/2` | 5 | 7 | yes | as for revision 2 |
| 0.1.0b1 to 1.0.0 | `gtrex/policy/2` | 6 | 7 | yes | stored fingerprint checked; every setting kept as written; new fingerprint |
| 1.1.0 and 1.4.9 | `gtrex/policy/2` | 7 | 7 | no | nothing: the stored fingerprint must match |

- Every migrated policy records the schema, revision and fingerprint it was
  written with in `migrated_from`.
- A schema-1 policy (the first two rows) is re-fingerprinted under
  `gtrex/policy/2` without a check of its old fingerprint, which cannot be
  reproduced. A verifier revision in the file is copied to `migrated_from`
  and has no other effect. Fragment salvage is off, the default since
  0.1.0a2; set `salvage_policy="longest_grounded"` to restore the old
  cascade. A schema-1 policy with a custom ladder cannot be migrated, because
  its transforms were never recorded.
- The later defaults that a schema-1 policy and a policy of revisions 2 to 5
  take are `match_boundaries=True`, the current default watched words where
  the file holds the default list of its version, and the current steps of a
  built-in ladder (marker separation and the hyphen fold). A file written
  before 0.1.0a5 also takes `min_repair_coverage=0.7` and
  `max_source_expansion=1.5`, the limits of the span guard, which it lacks.
- A revision 6 policy keeps every setting. The texts that describe the tiers
  of a built-in ladder (`rationale`) are not settings; the current ones
  replace them.
- A calibration is bound to the policy identity it was made for. After a
  migration that identity is another one, so calibrate again before using a
  threshold.
- A current-schema policy with any other revision, or with a stored
  fingerprint that does not match its fields, is refused. A hand-written
  document that records neither (nor a `schema`) is read as the current
  schema and revision.
- An unpublished 1.4.0 candidate also used the revision number 7, for other
  guard rules. A policy file or a fingerprint from that candidate is not a
  1.4.9 policy. Write the policy again with 1.4.9 and redo any calibration
  made with it.
- Calibrations written by 0.1.0a1 still load, as unbound and `uncertified`:
  they were chosen by a rule that rounded scores and could not accept ties,
  and they name no scorer. Recalibrate before deploying a threshold.
