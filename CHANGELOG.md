# Changelog

A change to any default that can move a verdict also changes the policy
fingerprint, so every such entry names the fingerprints before and after.

## 1.4.9

Released 2026-12-06.

**The license is MIT.** Releases through 1.1.0 were published under
Apache-2.0 and keep that license. 1.4.9 is released under the MIT license
(see `LICENSE`).

**Compatibility with 1.1.0.** The outputs of gTrex 1.4.9 and 1.1.0
matched across all 108 sections of the synthetic replay.
The verifier revision stays 7 and the scorer revision
stays 4. The policy, manifest and calibration schemas are unchanged, and so
are the built-in fingerprints:

| Policy | 1.1.0 | 1.4.9 |
|---|---|---|
| STRICT | `5d19090f1289b5d1` | `5d19090f1289b5d1` |
| DEFAULT | `e7f3cb264417247b` | `e7f3cb264417247b` |
| PERMISSIVE | `1c08d07c06721bdd` | `1c08d07c06721bdd` |

`tests/fixtures/replay_1_1_0.json` holds the outcomes of
the published 1.1.0 wheel on a fixed set of invented cases.
`tests/test_replay_1_1_0.py` replays those cases and fails when 1.4.9
gives another verdict, tier,
offset, repair decision or policy fingerprint.

The additions are opt-in. None adds a policy field, so none is part of a
policy fingerprint. Without the new flags, standard output and every output
file equal those of 1.1.0 apart from the version string. Only a failing
`gtrex calibrate` prints more on standard error.

- `gtrex sensitivity --marker-pattern REGEX` declares the parser's layout
  markers under all three built-in policies, so the three-policy comparison
  in the paper by A. Orhun Gun and Pierre Jinghong Liang can be run from the command line. Each policy then has the
  fingerprint that 1.1.0 gives it with that pattern.
- `gtrex repair --changes` adds a `changes` object to every record whose
  stored text differs from the claim: the words that were added, dropped or
  replaced, a class (`same_tokens`, `adds_only`, `drops_only`, `mixed`), and
  two flags, `interior_fill` and `numeric_punctuation_changed`. The Python
  helper is `word_changes(claim, stored)`. The record is computed after the
  repair decision. It orders a review and certifies nothing. Its classes
  follow a word rule of their own, which differs from the grouping Gun and Liang
  report (see "The change record" under Repair in the
  [guide](https://github.com/orhung/gtrex/blob/main/docs/guide.md#repair)).
- `gtrex calibrate` says more on standard error when the risk calibration
  fails: how many independent examples the chosen `--alpha` and `--delta`
  need when no example is unfaithful (59 at the defaults), and that a
  coverage threshold alone is not a risk calibration. The report, standard
  output and the exit status are unchanged.
- `paper/prov_export.py`, the repository script that exports certificates
  and a manifest as W3C PROV-JSON, now checks its input before it writes. It
  refuses `gtrex repair` output, mixed policy fingerprints, duplicate record
  ids, a time with a UTC offset outside -14:00 to +14:00, and a certificate
  file whose number of records or of accepted records differs from the
  manifest. It escapes record ids and model names inside identifiers, and
  writes a location only for a grounded contiguous quotation whose span text
  has the length its offsets give. The export of valid `gtrex verify` output
  does not change when its record ids and model names are plain (ASCII
  letters and digits, `_`, `.`, `-`, `~`), no record with a model has the id
  `run`, and it holds no accepted stitched quotation. For a record with a
  model and the id `run`, the earlier script gave the run and the extraction
  the same association name; the extraction's association is now
  `_:model-assoc-run`. The script reads certificates and touches
  no policy. It is not part of the installed package.
- `python -m gtrex` starts the same command line as `gtrex`.

Fixed: a marker pattern that the regex compiler cannot build, because a
repetition count is too large or groups are nested too deeply, is refused as
an invalid marker pattern. `Policy` raises `ValueError`, and each command
that takes `--marker-pattern` prints one line and ends with exit status 1.
In 1.1.0 `Policy` raised `OverflowError` or `RecursionError`, and `verify`,
`repair`, `calibrate` and `explain` ended in a traceback. No valid pattern is
affected.

Packaging: the project metadata carries the repository URLs and the
authors, and the summary no longer calls the acceptance thresholds
calibrated. A `test` extra (`pytest`, `prov`) serves the tests of this
repository. The package still has no runtime dependency.

Documentation: the README, the design notes and the paper notes were brought
in line with the code and the paper by Gun and Liang (the four repair guards, the default
repair threshold, the migration table, what the release contains). The
repository holds the software only: the result files and the replay script
of the study are no longer in `paper/`, `paper/NOTES.md` gives the procedure
of the study and no results, and `paper/example` is now a run on invented
text.

Agent skill: `skills/gtrex` guides a coding agent through wiring gtrex into an extraction pipeline, and `gemini-extension.json` lets the Gemini CLI install it from the repository ([guide](https://github.com/orhung/gtrex/blob/main/docs/guide.md#use-with-coding-agents)); none of these files is in the wheel or the sdist.

## 1.1.0

**Repair defaults to 0.65.** A policy with no `repair_threshold` no longer
raises when it repairs: `Repairer` and `gtrex repair` use
`DEFAULT_REPAIR_THRESHOLD` (0.65; `LEGACY_REPAIR_THRESHOLD` is kept as an
alias), emit `DefaultThresholdWarning` (a note on stderr in the CLI), and
record `threshold` and `threshold_source` on every result. The run manifest
records `repair_threshold` and `repair_threshold_source` (`calibration`,
`threshold_flag`, `policy` or `default`). The policy field stays `None`, so
its fingerprint still says that no threshold was chosen; a calibration or an
explicit threshold overrides the default as before.

**Unsound-tier matches are no longer normalized.** In `substitute` mode a
claim that verifies is rewritten to the source's characters without the
threshold or guards. 1.0.0 did this at any accepted tier, so a policy that
accepts the unsound `skeleton` tier stored "Operating loss was ($10.0
million)" for the claim "Operating loss was $100 million" (the two share a
skeleton). Only a sound tier is normalized now; a claim grounded only at an
unsound tier goes through the alignment stage, threshold and guards. A policy
that accepts an unsound tier, substitutes, and has the numeric or polarity
guard off now warns. This changes a repair decision for an unchanged
configuration, so the verifier revision is 7.

**`PERMISSIVE` only verifies** (`repair_mode="off"`). It measures how much an
unsound policy inflates a rate; with its guards off it could not repair
safely.

Revision 6 policy files (0.1.0b1-1.0.0) migrate with every field kept as
written, warn, and record their old fingerprint in `migrated_from`. Their
pre-threshold identity changed, so calibrations made under 1.0.0 must be
redone.

On the 33,372 quotations of the ten-model, six-domain extraction study
(Corpus B in the paper by Gun and Liang), 1.1.0 and 1.0.0 give identical
verdicts, tiers and offsets under all three policies, and identical repair
actions, stages and texts at 0.65 and 0.90 under `DEFAULT` with the study's
marker pattern. Only the fingerprints differ:

| Policy | 1.0.0 | 1.1.0 |
|---|---|---|
| STRICT | `7a19cc958fa6d43b` | `5d19090f1289b5d1` |
| DEFAULT | `4729e40976339c97` | `e7f3cb264417247b` |
| PERMISSIVE | `23914b431df756e3` | `1c08d07c06721bdd` |

## 1.0.0

The first stable API release retains the ordinary `verify` behavior of the
last betas. In a paired replay of 33,457 extracted quotes from a ten-model,
six-domain extraction study plus an 85-quotation pilot, the archived b2, b3
and b4 wheels produced identical ordered verdict/tier/offset signatures, as
did the final 1.0.0 wheel. This is mechanical quotation grounding, not a
human-adjudicated misquote or repair-faithfulness estimate.

The built-in policies now watch `higher` and `lower` in the polarity guard.
This blocks substitutions that reverse a reported direction while leaving
ordinary quotation verification unchanged. The two words follow the existing
direction-word rule: a source span may contain a direction word omitted from
the claim, but a conflicting direction in the claim blocks substitution.
Alpha-5 policy migration now recognizes its historical default vocabulary and
upgrades it to the current default after checking the stored fingerprint.
Because the built-in policy
configuration changed, its fingerprints changed from the b4 defaults:

| Policy | 0.1.0b4 | 1.0.0 |
|---|---|---|
| STRICT | `ddd428e220a5db79` | `7a19cc958fa6d43b` |
| DEFAULT | `63c0146e38cdb3cd` | `4729e40976339c97` |
| PERMISSIVE | `2d19400f2feff9cc` | `23914b431df756e3` |

Serialized beta policies that recorded their full token vocabulary load
unchanged with their original fingerprints. A calibration remains bound to
its original policy; use it with that policy file or recalibrate for the new
default. The guard and its backward-compatibility regression cases are in
`tests/test_release_1_0_0.py`.

Offset-bound certificates now record `scope`, `requested_span`, and whether a
failed span check found the quotation elsewhere. `verify_at` accepts integer
index objects (such as NumPy integer scalars) while still rejecting booleans.
`gtrex verify --at-offsets` applies the same check to JSONL records carrying
`start` and `end`. The default document-wide CLI behavior is unchanged.

The evidence-export gate rejects additional placeholder and structurally
empty JSON evidence, excludes ordinary columns such as `Quarter` from the
default `Q` answer selector, supports explicitly mapped `Q3_quote` fields,
accepts large evidence cells, and hashes the exact byte snapshot it parses.
The eight tax-position exports from 10-K filings still fail, with 218,438
populated answers lacking retained evidence. The verifier and scorer revisions are unchanged from b4;
the built-in policy fingerprints changed as described above.

## 0.1.0b4

A tax-position export from 10-K filings contained none of the prompted
evidence fields. A new `gtrex audit-export` command and `audit_evidence_csv`
Python function fail an export when a populated answer has no matching
evidence column/value. An explicit map supports question-level evidence
shared across several answer columns; the default remains one field per answer. Placeholder
evidence and header-only exports fail the gate. The
machine-readable report records file SHA-256 and separates schema omissions
from empty evidence cells. It is an evidence-*completeness* check, not a source
grounding or factual-correctness certificate.

Across all eight tax-position exports, none of 218,438 populated answer cells
retained matching evidence; all eight failed the new gate. The 525-test suite
passed on Python 3.10, 3.12 and 3.14; no quotation policy or scorer identity
changed.

## 0.1.0b3

A covenant-extraction replay showed that a successful document-wide quote search
can certify the wrong occurrence when a pipeline already stores source offsets.
`Verifier.verify_at(claim, start, end)` and the one-shot `verify_at` now certify
the specified half-open span of the original source string. They retain the
normalization ladder, lexical-boundary checks, certificate fields and full
source hash; a match elsewhere cannot validate the supplied location.

In 738 of 10,000 already located covenant facts, ordinary verification chose
an earlier occurrence; offset-bound verification returned the recorded
location with unchanged verdicts. The complete 513-test suite passed on
Python 3.10, 3.12 and 3.14. No default behavior, policy fingerprint, verifier
revision or scorer revision changed from b2.

## 0.1.0b2

A 10-K risk-factor replay exposed the cost of eagerly projecting
every source through every normalization tier. A `Verifier` now builds a source
tier only when a claim reaches it, caches the result, and synchronizes tier
construction when callers share a verifier across threads. Explicit access to
`Verifier.projections` still returns the historical list of all tiers. The
repair path uses the exact-tier projection without forcing the other tiers.

This is a performance change, not a verdict or scorer change. The policy schema
remains `gtrex/policy/2`, `VERIFIER_REVISION` remains 6, `SCORER_REVISION`
remains 4, and the default policy fingerprints are unchanged from b1. A bound
calibration compatible with b1's policy and scorer identities remains bound to
those same identities in b2; this does not establish its real-world faithfulness.

A 10,000-quotation 10-K replay gave identical verdict and tier counts with
elapsed time roughly halved; a covenant replay was also decision-identical.
The full 510-test suite passed on Python 3.10, 3.12 and 3.14; an independent
review found a concurrency race in the first candidate, which was fixed and
covered by a two-thread regression before release.

## 0.1.0b1

The first beta hardens quotation provenance against partial words and numbers.
The
policy schema stays `gtrex/policy/2`; `VERIFIER_REVISION` becomes 6. Existing
bound calibrations must be regenerated under the new policy and tested on
human-adjudicated alignment-stage claims before any repair-faithfulness claim.

- `match_boundaries=True` now requires source spans to start and end at lexical
  boundaries. Entity spellings cannot hide adjacent letters, signs or numeric
  separators. The rule blocks clipped words, hyphenated terms, signed figures,
  decimal and grouped figures, times, and quotes from inside HTML entities.
  Apostrophe-suffixed names and em-dash clauses remain quotable; CJK and Thai
  text is not split by a whitespace-based word heuristic. The switch is
  fingerprinted and can be disabled for historical substring matching.
- The built-in typography tier folds U+2010, U+2011 and U+2012 to ASCII hyphen
  through the new `fold_hyphen_variants/1` transform. Historical
  `map_typography/1` remains unchanged for custom ladders.
- Alignment substitutions now reject clipped source spans at `boundary_guard`
  and require the substituted text's certificate to be grounded. Existing
  numeric, polarity and span guards retain their earlier precedence.
- Complete a2–a5 policy files migrate after their stored fingerprints and
  historical ladder specifications are checked. Migration warns that both
  grounding and repair verdicts can change.

Across 2,435 source-derived adversarial probes, b1 passed all 2,435; a5
passed 971, falsely accepted 1,218 clipped quotes, and falsely rejected 246
hyphen variants. These probes test known edge cases, not population error
rates.

Default policy fingerprints (STRICT / DEFAULT / PERMISSIVE):

| Release | STRICT | DEFAULT | PERMISSIVE |
|---|---|---|---|
| 0.1.0a5 | `97fc37be443edcbd` | `9e54cc9cccd89571` | `846aae94e9265453` |
| 0.1.0b1 | `ddd428e220a5db79` | `63c0146e38cdb3cd` | `2d19400f2feff9cc` |

## 0.1.0a5

Hardens alignment and substitution after an independent review of published
0.1.0a4. The policy schema remains `gtrex/policy/2`. `VERIFIER_REVISION` is 5
and `SCORER_REVISION` is 4; old bound calibrations must be regenerated.

- The aligner uses the verifier's declared marker projection and maps selected
  spans back to raw source offsets. Built-in marker handling replaces each
  marker with a separator, preventing adjacent table cells from fusing.
  Historical `strip_markers/1` remains registered for custom ladders.
- Pure numeric alignment tokens use the same English decimal spelling
  canonicalization as the numeric guard. A short `3.5 to 1.0` claim can align
  the entire `3.50 to 1.00` source ratio.
- Substitution requires at least 70% claim-token coverage and no more than
  1.5 source tokens per claim token. A longer source passage that fills an
  elided claim is rejected with `span_guard`. Both limits are policy fields
  and affect its fingerprint.
- The polarity guard still checks watched words within the selected span,
  but checks only negative words in the preceding twelve words of its source
  clause. It detects common `n't` contractions and selected financial
  direction reversals. Claimed direction words must occur in source order;
  additional source direction words do not alone trigger a block.
- The numeric guard checks common scale words and accounting parentheses.
  Identical figure multisets may be reordered only in a wrapped, fixed-width
  table row; ordinary prose still requires figure order.
- Complete a2/a3/a4 policy files migrate after checking their original
  fingerprint. Built-in marker ladders receive the new separator operation;
  custom ladder specifications retain their declared transforms.

On 9,667 saved study quotations, a5 changed 85 records relative to a4:
36 prior rejections became substitutions, 36 prior substitutions became
rejections (all at `span_guard`), and four normalized records became exact
acceptances. The remaining nine changes moved between rejection stages.
This is a decision-difference audit, not a fidelity label set. It does not
validate a repair threshold for release use.

Default policy fingerprints (STRICT / DEFAULT / PERMISSIVE):

| Release | STRICT | DEFAULT | PERMISSIVE |
|---|---|---|---|
| 0.1.0a4 | `b1c5b7fa577f33ac` | `17627d58f1365a28` | `710d003860809029` |
| 0.1.0a5 | `97fc37be443edcbd` | `9e54cc9cccd89571` | `846aae94e9265453` |

## 0.1.0a4

Hardens repair decisions and input validation after an independent stress
pass on the published 0.1.0a3 wheel. The policy schema remains
`gtrex/policy/2`; `VERIFIER_REVISION` advances from 3 to 4 because guard
decisions change. The alignment score itself is unchanged, so
`SCORER_REVISION` remains 3. The pre-threshold fingerprint changes and old
bound calibrations are refused; recalibrate under the new policy.

- The polarity guard applies the verifier's compatibility folding before
  reading watched words. Fullwidth and mathematical styled `not`, `may` and
  other watched words can no longer disappear from the guard. It compares
  watched words in order as well as by count.
- An HTML entity's semicolon is no longer mistaken for a source-clause
  boundary. `do not &nbsp; expect` and other entity spellings retain `not`
  in the guard's context. Parenthetical punctuation and common abbreviations
  such as `e.g.` and `Dr.` also stay inside the inspected context.
- The numeric sign check resolves HTML entities, typography and compatibility
  characters, and canonicalizes decimal digits from other scripts. It catches
  clipped signs before fullwidth and Arabic-Indic figures. Claimed figures
  must also appear in source order, including repeated magnitudes with
  different signs. Offset-preserving sign recovery detects a sign before an
  aligned span even after a long run of invisible format characters.
- CLI claim records must provide exactly one of `source` and `source_path`;
  ambiguous records fail with a file-and-line error before output.
- Current-schema calibration files must declare the supported acceptance
  rule, method revision, target, stage and risk `delta`, and cannot contain
  unknown fields. Binding checks its recorded scorer and revision metadata.
  These are consistency checks, not cryptographic authentication. Explicit
  0.1.0a1 legacy records remain unbound and uncertified.
- Fully serialized 0.1.0a2 and 0.1.0a3 policies migrate after verifying their
  stored fingerprint. Their old identity is kept in `migrated_from`.

Default policy fingerprints (STRICT / DEFAULT / PERMISSIVE):

| Release | STRICT | DEFAULT | PERMISSIVE |
|---|---|---|---|
| 0.1.0a3 | `6bb41ea7fcb1e112` | `c540cc84c7ae2d6d` | `9ee9995ffac5bb58` |
| 0.1.0a4 | `b1c5b7fa577f33ac` | `17627d58f1365a28` | `710d003860809029` |

The guards remain partial. They do not establish semantic entailment, parse
units or scale words, handle all sign conventions, or catch every shifted
negation scope. Literal substring verification is unchanged.

## 0.1.0a3

Repairs three residual alignment/guard defects found in the 0.1.0a2 stress
test. No verification tier or statistical calibration method changes. The
policy schema remains `gtrex/policy/2`; `VERIFIER_REVISION` and
`SCORER_REVISION` advance from 2 to 3 because repair decisions and returned
alignment spans can change.

- The polarity guard compares the claim with both the aligned span and its
  enclosing source clause. Local alignment can begin after `do not` and
  otherwise substitute `expect revenue to grow` from `We do not expect
  revenue to grow`. Comma-interrupted negation (`do not, in fact, expect`)
  is also checked. Contrast commas bound the inspected context on both sides;
  an `and`/`or` comma bounds it after the span. Other comma interruptions and
  single line breaks stay inside the inspected clause so a dropped `not`
  cannot disappear in those cases.
- The guard resolves HTML entities, Unicode format characters and line-end
  hyphenation before counting watched words. `un\u00adlikely`,
  `un\u2060likely`, `un&NoBreak;likely` and `un-\nlikely` no longer evade a
  watch on `unlikely`.
- Span trimming keeps the point in a leading decimal such as `.5%`, `.05%`
  or `.75%`. Alignment evidence and the stored source quotation retain the
  source figure, even when the numeric guard is explicitly disabled.
- The numeric guard also checks adjacent unary `-`, Unicode minus and `+`
  signs on ASCII figures, including a sign just outside the aligned span.
  Other sign conventions remain outside this partial check.
- `polarity_tokens` rejects phrases, contractions and other entries the
  guard's single-word tokenizer cannot match. A policy can no longer get a
  distinct fingerprint from an inert `"didn't"` or `"no longer"` entry.
- 0.1.0a2 policies with schema 2 and verifier revision 2 load through a
  checked migration: a saved fingerprint is required and verified, the original identity
  is kept in `migrated_from`, and a warning explains the new identity. An
  old bound calibration cannot be applied to this revision; regenerate labels
  and calibrate against the new scorer before deployment. An old policy with
  an inert custom polarity entry must be corrected before it can load.

Default policy fingerprints (STRICT / DEFAULT / PERMISSIVE):

| Release | STRICT | DEFAULT | PERMISSIVE |
|---|---|---|---|
| 0.1.0a2 | `154596cf2cd758f8` | `826164faf91a51c5` | `6e9bd2488a1bd1c1` |
| 0.1.0a3 | `6bb41ea7fcb1e112` | `c540cc84c7ae2d6d` | `9ee9995ffac5bb58` |

The polarity and numeric guards remain partial checks. A certificate for the
stored span establishes literal provenance under its policy, not that a model's
original claim was semantically faithful. This release adds regression tests
for the cases above and preserves the existing 0.1.0a2 contract suite.

## 0.1.0a2

A reliability release. It fixes the eleven defects (F01-F11) found by an
independent review of 0.1.0a1, each reproduced before it was fixed and each
covered by the review's contract suite, now `tests/test_release_contracts.py`.
Verdicts, repair decisions, schemas and fingerprints all change, so
`VERIFIER_REVISION` is 2, the policy schema is `gtrex/policy/2`, and files
written by 0.1.0a1 load only through the migrations described below.

**Verification**
- A normalized match may no longer begin or end inside the expansion of one
  source character, and its source span must normalize back to the claim; if
  the first occurrence fails, later ones are tried. `Ownership: 1` no longer
  matches `Ownership: ¼`, nor `f` part of `ﬁ` or `s` half of `ß`, while
  complete fractions and ligatures still match. (F01)
- Composite numeric forms (fractions, circled and parenthesized numbers) are
  not folded next to a digit, so `1½` no longer matches eleven halves. The
  `nfkc` step is version 2. (F01)
- Every ellipsis fragment with content now counts. A fragment shorter than
  `min_fragment_tokens` is reported as `too_short`, is not verified, and
  prevents a stitched verdict; certificates carry `fragment_statuses`. `<a
  verbatim sentence> ... but not anymore` is no longer accepted as stitched.
  (F11)
- Certificates now include `span_text` in `as_dict()`.
- The typography and case tiers' rationales no longer call their folds
  universally sound; "sound" is documented as a declared domain assumption.

**Repair**
- Fragment salvage is **opt-in**: `salvage_policy="longest_grounded"`
  (`--salvage longest_grounded`) restores it; the default is `off`. A salvage
  records the kept fragment, its certificate, the discarded fragments and a
  caveat. (F02)
- Repair modes hold at every stage. `off` and `annotate` keep an
  already-grounded claim exactly as given instead of storing the source's
  characters, and `annotate` never replaces a claim with a salvaged fragment.
  (F02)
- `after` is present only when the stored text differs from the claim, and
  always certifies the text actually stored. `Repair.grounded` (and
  `"grounded"` in the output) is distinct from `accepted`: an annotation is
  accepted and not grounded. (F02)
- Alignment evidence is exported with the located span's `text` and with
  unrounded `score`, `coverage` and `alignment_score`, so exported and raw
  scores make the same threshold decisions. (F02, F05)
- A leading decimal (`.5`) is one number, equal to `0.5` and distinct from
  `5`, in both the tokenizer and the numeric guard; `Revenue increased .5%`
  is no longer substituted by `5%`. Numbers follow the English convention,
  and malformed groupings (`1,2`) compare verbatim instead of collapsing to
  `12`. (F09)
- The numeric guard also reads digits in other scripts, fractions and other
  composite numeric forms (part of the figure they touch, compared
  verbatim: `1½%` is no longer substituted by `1%`), and superscripts as a
  separate figure (`10²` is no longer read as `10`).
- Claims with no letter or digit are rejected in every mode.

**Calibration**
- Candidate thresholds are the observed scores at full precision plus 1.0,
  tested with the deployment rule `score >= threshold`, instead of rounded
  scores plus `1e-9`. Tied scores can now be accepted: 100 faithful repairs
  scoring 0.9 certify 0.9 (0.1.0a1 returned 0.900000001, accepting none).
  Every threshold is finite and in [0, 1]; one that accepts no calibration
  example is flagged in `notes`. (F06)
- Scores, grid values and thresholds must be finite numbers in [0, 1]:
  NaN, infinities, booleans and strings are refused everywhere, including
  `LabelledRepair`, `calibrate_coverage` and `evaluate_threshold`. (F07)
- A calibration records `schema` (`gtrex/calibration/1`), `target`
  (`joint_false_acceptance` or `genuine_repair_coverage`), `stage`
  (`alignment_score_filter`), `acceptance_rule`, `method_revision`,
  `guarantee_status` (`conditional`, or `uncertified` when repeated groups
  were allowed), `assumptions` (what was assumed and what was checked), a
  data digest, and an optional `binding` to the policy its scores came from.
  The guarantee text now states the joint risk, its stage and its
  population. (F07)
- `gtrex repair --calibration` uses a calibration's threshold after checking
  its binding; `Manifest` validates the same. (F07)

**Reporting**
- The headline rate, `sensitivity()["grounded_rate"]` and the manifest's
  `rates.policy_accepted_rate` are the mean of the individual verdicts,
  stitched acceptances included. The contiguous ladder rates are reported
  separately (`contiguous_rate`). A single accepted stitched claim was
  reported as 0% by 0.1.0a1. (F04)
- `LadderProfile` and `RepairSummary` record the policy fingerprint and
  refuse results from another policy; `profile_certificates` and
  `summarize_repairs(repairs, policy)` validate it; `LadderProfile.merge()`
  combines profiles safely. A `Manifest` refuses a profile, repair summary or
  calibration made under another configuration. (F04)
- The quickstart repairs, profiles and reports under one policy (0.1.0a1
  repaired at 0.65 but wrote a manifest with no threshold). (F04)
- JSON reports are no longer rounded; display rounding is confined to text.
  (F05)
- The manifest has a `schema` (`gtrex/manifest/1`), `policy_identities`,
  `rates`, and records the Unicode database version. (F03, F04)

**Policy and fingerprints**
- Every normalization step is a registered `Transform` with an id, a version
  and parameters, serialized with the policy and digested by its
  fingerprint. Two custom ladders that differ only in their steps no longer
  share a fingerprint; a custom ladder round-trips through JSON; an
  unregistered callable is refused when the policy is built;
  `register_transform` makes your own steps loadable. A step that borrows a
  registered name for different code is refused, not given that name's
  fingerprint. (F03)
- `Policy.from_dict` never replaces a serialized ladder with a built-in one:
  a custom ladder may not borrow a built-in name, and a mismatch is refused.
  A `marker_pattern` on a custom ladder is refused instead of ignored. (F03)
- `upstream` is deep-copied and frozen, nested lists included, must be
  JSON-compatible, and is exported as a detached copy. (F03)
- Every field is type-checked at construction: switches must be bools,
  `min_fragment_tokens` an integer, `repair_threshold` a finite number;
  `AlignmentParams` rejects non-positive n-grams and regions, negative
  padding, NaN or infinite scores, positive penalties, and a
  `coverage_weight` outside [0, 1]. Equal numbers (`2` and `2.0`) are one
  configuration. (F03, F08)
- Tier rationales are serialized but no longer digested. New identities:
  `Policy.pre_threshold_fingerprint` (everything but the threshold) and
  `Policy.scorer_fingerprint`. Two policies are equal exactly when their
  fingerprints are, so equality and hashing agree. Policies, transforms and
  calibrations can be pickled and deep-copied (for worker processes).
- Fingerprints of the built-in policies:

  | policy | 0.1.0a1 | 0.1.0a2 |
  |---|---|---|
  | `STRICT` | `e5d0e7e668dd009a` | `154596cf2cd758f8` |
  | `DEFAULT` | `aceccc83810752ce` | `826164faf91a51c5` |
  | `PERMISSIVE` | `5c7d533662b87aca` | `6e9bd2488a1bd1c1` |

  `DEFAULT.with_threshold(LEGACY_REPAIR_THRESHOLD)` is `ae593ad1a5456c08`.

**Command line** (F10)
- A requested calibration that fails exits with status 1 (both requested
  methods must succeed; `--method` chooses them) and the report records each
  method's status. Invalid input exits with status 1 and a message naming the
  file and line: a missing or non-string `claim`, a bad source, invalid UTF-8,
  a missing file, an unpaired surrogate escape, an out-of-range score, or an
  invalid policy value. No traceback is printed for these.
- JSON goes to stdout only when stdout is the requested output; human-readable
  text then moves to stderr.
- JSON Lines on stdout are always UTF-8. On Windows 0.1.0a1 wrote a
  redirected stdout in the ANSI code page, so curly quotes became invalid
  UTF-8 and most other characters crashed the write. Human-readable text that
  the console cannot encode is escaped instead of raising.
- New flags: `repair --calibration`, `--repair-mode`, `--salvage`, and
  `calibrate --method` and policy flags (the calibration is bound to the
  selected policy). `--alpha`, `--delta` and `--compare` are range-checked;
  `--delta`'s help now calls it the failure probability.
- Each source file is read once per run.

### Migrating from 0.1.0a1

- **Policies** (`gtrex/policy/1`) load with a warning, re-fingerprinted, with
  their original schema and fingerprint kept in `migrated_from`. Salvage is
  off after migration; set `salvage_policy="longest_grounded"` if you relied
  on it. Policies with custom ladders cannot be migrated.
- **Calibrations** from 0.1.0a1 load as unbound and `uncertified`, and
  `repair --calibration` refuses them. Recalibrate with `gtrex calibrate`
  (full-precision scores; `--policy` for a non-default policy).
- **Code**: `Repair.after` is `None` when the text is unchanged (use
  `Repair.certificate`); `LadderProfile` refuses mixed policies; a `Manifest`
  needs its profile, repairs and calibration under its own policy;
  `gtrex calibrate` may now exit 1; score and rate fields in JSON are
  unrounded.
- **Reported numbers**: rates change where stitched claims were accepted, and
  verdicts change for partial expansions, digit-adjacent fractions, short
  ellipsis fragments and leading decimals. Re-run rather than compare
  across versions.

### Known limitations and deferred work

Containment is still literal substring matching (`$10` is contained in
`$100`); a boundary-respecting policy is future work. Units, scale words,
signs, order and spelled-out numbers are not compared; direction words and
contractions are not guarded. Calibration controls a joint risk at one stage;
there is no conditional (accepted-output) risk control. The guarantees rest
on synthetic or user-labelled data and on independence the tool cannot check;
nothing here is a production-readiness claim.

## 0.1.0a1

First public pre-release. The package was developed under the working name
`groundcheck`, which on PyPI belongs to an unrelated project; it is published
as **gtrex** (grounded text extraction), which is also the import package and
the command-line tool. Changes relative to the unreleased `groundcheck` 0.1.0:

**Verification**
- The whole claim is verified. Claims are no longer clipped to 60 tokens
  before comparison, which had certified quotations whose tail was invented.
  The `max_claim_tokens` policy field is gone.
- A claim containing an ellipsis is first looked up as it stands; the
  `ellipsis_policy` applies only when it is not found, so a verbatim quotation
  of source text that itself contains ".." is grounded under `STRICT`.
- Claims with no letter or digit get the verdict `degenerate` instead of
  matching somewhere in the source.
- The typography tier no longer folds superscripts and subscripts onto
  ordinary characters ("2023¹" and "20231" stay different).

**Repair**
- `repair_threshold` has no default; repairing without one raises. The
  uncalibrated legacy value is available as `LEGACY_REPAIR_THRESHOLD` (0.65).
- There is no clipping stage. Results keep the model's wording
  (`claim_original`) and the certificates of the claim as given (`before`)
  and of the stored text (`after`).
- The aligner returned the wrong span start and match count when the best
  path ran through an extended gap; each gap state now carries its own
  traceback.

**Command line**
- Results are added under one key, `gtrex`; a record that already has one is
  refused unless `--replace-existing` is passed. Records keep their input order.
- Source files are read as UTF-8 without newline translation, so offsets and
  hashes describe the file's own characters; invalid UTF-8 is an error.
- `repair` profiles the claims as given, not the substituted text.
- `calibrate` requires JSON booleans for `faithful`, accepts a `group` per
  example, prints the threshold at full precision, and refuses repeated groups
  unless `--allow-repeated-groups` is passed.

**Policy and fingerprints**
- The schema id is `gtrex/policy/1`, and the serialized policy carries
  `verifier_revision` (1). Enumerated fields are validated; `upstream` is
  read-only; the resolved polarity vocabulary is part of the fingerprint.
- `Policy.from_dict` rejects unknown schemas, a stored fingerprint that does
  not match, and policies from another verifier revision. Policies written by
  `groundcheck` load through an explicit migration with a warning.
- Fingerprints of the built-in policies:

  | policy | groundcheck 0.1.0 | gtrex 0.1.0a1 |
  |---|---|---|
  | `STRICT` | `530f88b9a53e54fd` | `e5d0e7e668dd009a` |
  | `DEFAULT` | `e09fa0368a117414` | `aceccc83810752ce` |
  | `PERMISSIVE` | `427dab76153c709b` | `5c7d533662b87aca` |

**Calibration**
- `calibrate_risk` states and checks its independence assumption: examples
  sharing a `group` are refused unless explicitly allowed.
- Calibrated thresholds are stored at full precision.

**Packaging**
- Version single-sourced from `gtrex.__version__`; SPDX licence expression
  `Apache-2.0`; `py.typed`; Python 3.10 to 3.14.

### Known limitations

See "Known limitations" in the [guide](https://github.com/orhung/gtrex/blob/main/docs/guide.md#known-limitations).
