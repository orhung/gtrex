# Artifact notes

These notes hold procedural detail that the paper leaves out for space: the
releases and settings of the runs, how the samples were drawn, and the rules
of the baseline and of the planted edits. Section and table numbers refer to
the paper.

The results are in the paper and are not repeated here. Where a result of the
study appears below, the paper prints it. The sampling parameters (pool
sizes, years, length limits) are procedure and are given only here. Only the software is released: the
extraction outputs, the model responses and the reader labels stay private,
so the paper's counts cannot be recomputed from this repository. The sampling
rules and the settings below describe the study as it was run. They cannot be
checked from this repository either.

## Software and runtime

- The verification and repair results on Corpus A and Corpus B in the paper
  were computed with **gtrex 1.1.0** on Python 3.12.14 (Unicode 15.0.0),
  except the Corpus A counts of unmarked joins (Section V-A3) and of fields
  (Section V-A8), which come from earlier runs. A rerun on Python 3.14.6
  (Unicode 16.0.0) gives identical counts for both corpora.
- A rerun of the Corpus C audit with 1.1.0 reproduced the counts that the
  paper reports. The Corpus D offset audit and the Corpus E export audit come
  from earlier runs and were not repeated.
- Verifier revision 7, scorer revision 4.
- The current release is 1.4.9. It keeps both revisions and the built-in
  fingerprints below. With default settings it gives the same verdicts,
  tiers, offsets and repair decisions as 1.1.0, which
  `tests/test_replay_1_1_0.py` checks on a fixed set of invented cases. The
  corpora of the paper were not run again with 1.4.9 for these notes.
- Policy fingerprints (strict / default / permissive):
  - Corpus A, built-in policies: `5d19090f1289b5d1` / `e7f3cb264417247b` /
    `1c08d07c06721bdd`.
  - Corpus B, with the marker pattern `\[\[/?HEADING_CANDIDATE\]\]|\|`:
    `07d85fc8b143eb84` / `247653c8b1a2f4bf` / `3111f6242df13870`.
  - Repairs at threshold 0.65 on Corpus B: `b5c9fcc45da6d242`.
- The repair threshold is 0.65 unless the paper states 0.90.
- LangExtract is version 1.7.0. Release 1.7.1 (October 2026) leaves the
  alignment defaults unchanged.

## Corpus A

- The MD&A sections were re-parsed for verification. Nothing shows that the
  re-parse equals the text the models saw (Section VII).
- No markers are declared for Corpus A, so the built-in policies apply.
- Corpus A records are not released.

## Corpus B

### Sampling

The models read 708 windows of at most 12,000 characters, from 30 documents
in each of six domains.

- **MD&A:** a length-filtered, shuffled pool of 600 candidate Corpus A filings,
  then year stratification.
- **Covenants:** stored extraction windows of eligible earlier jobs, keeping
  the upstream window boundaries.
- **Court opinions:** year-stratified reservoirs from a CourtListener bulk
  snapshot (2000-25).
- **Patents:** two applications per year (2004-18), sampled from the first
  200 MiB (compressed) of each annual HUPD archive, so the candidate pool is
  biased toward the start of each archive.
- **Terms of service:** five eligible English documents per snapshot year
  (2021-26).
- **News:** selected CC-News shards (2016-24), stratified by year, with at
  most two articles per publisher.

Newly chunked texts use non-overlapping windows of at most 12,000 characters.
Source texts other than news are generally length-filtered to 8,000-96,000
characters. These are structured convenience samples, not samples
representative of their domains. The seeded sampling scripts are not
released.

### Responses

- One response was kept for each model and window. A call was repeated only
  after a failed or invalid response.
- A kept response is empty when it holds no record. The rates of the paper
  cover returned quotations only (Table III).
- Models ran with reasoning disabled or at the lowest supported setting; Muse
  Glimmer requires reasoning to be enabled.
- No quotation check ran during extraction. The raw quotations were verified
  afterwards against the windows the models saw, with the marker pattern
  above declared.
- The length of a quotation is counted as `len(quote.split())`.

### Replay

One script computed, with gtrex 1.1.0 and without running a model, the
verdict counts (Tables V and VI, and the per-model shares of Table III), the
repair outcomes at 0.65 (Section V-E and the totals of Table IX), the
planted-edit outcomes and the baseline comparison (Table VII).

The script reads the study's source windows, parsed quotation records and
planted-edit candidates. These are not released, and the script is not in
this repository. The sections below give its rules.

## Baseline (Section V-C)

The baseline deletes the declared markers, unescapes HTML entities, folds
eight typographic characters (curly quotes, en and em dashes, the non-breaking
hyphen and the non-breaking space), case-folds, collapses whitespace and calls
`str.find`. For Corpus A no markers are declared. The baseline keeps no map
from the normalized text back to the source, so the index it returns is a
position in the normalized text. A quotation counts as repeated when
`str.find` finds it again after the first match.

## LangExtract audit (Section V-D)

- `Resolver.align` of LangExtract 1.7.0, one `Extraction` (class `quote`) per
  call, token and character offsets `(0, 0)`.
- Three settings: the defaults; `accept_match_lesser=False`; and
  `accept_match_lesser=False` with `enable_fuzzy_alignment=False`. All other
  thresholds and the tokenizer stay at their defaults.
- The 29 degenerate quotations raise `ValueError` under every setting and are
  excluded from the located counts.

## Planted edits (Sections V-D and V-E)

- A fixed seed. From each domain, 150 quotations that are grounded at the
  exact tier and have at least eight words.
- Every applicable edit is applied to each base: one changed digit; a negation
  added or removed; a modal swap; a direction swap; a scale swap; one clause
  dropped; and three cosmetic edits (quotation marks, case of the first
  character, a doubled space). An edit that leaves the quotation unchanged
  gives no variant.
- The rules. The words below are matched as whole words in lower case.
  Digit: one digit, chosen at random, becomes another digit.
  Negation: the first `not` is removed; when there is none, `not` is put
  after the first auxiliary verb (`is`, `are`, `was`, `were`, `will`, `may`,
  `could`, `would`, `can`, `should`, `has`, `have`, `had`, `did`, `does`,
  `do`). Modal: `may` and `will` change places; `could` and `might` become
  `will`. Direction: `increased` and `decreased`, `increase` and `decrease`,
  `higher` and `lower`, `more` and `less` change places. Scale: `million`
  and `billion` change places; `thousand` becomes `million`. Each of these
  three edits changes the first such word of the quotation. Clause: a
  quotation with at least three parts between commas loses one inner part,
  chosen at random. Cosmetic: straight quotation marks become curly ones;
  the first character changes case; the first space is doubled.
- Repair was run on every variant with gtrex 1.1.0 at thresholds 0.65 and
  0.90.
- Similarity (Section V-D): `difflib.SequenceMatcher(None, variant, base,
  autojunk=False).ratio()` against the source quotation, and RapidFuzz 3.14.6
  `fuzz.partial_ratio(variant, window)` against the window.

## Guarded repair (Sections III-D and V-E)

- The repair requires alignment coverage of at least 0.7 and limits the
  projected source span to 1.5 times the claim's tokens.
- Above the threshold, checks run in a fixed order: numeric guard, polarity
  guard, span guard, boundary guard, then verification of the proposed text.
  Only the first refusal is counted.
- Two readers labelled the same random 100 of the 805 substitutions, and all
  70 substitutions with mixed token changes, 10 of which are among the 100
  (Section V-E). The labels are not released. No reader judged the 222
  refusals.

## Timings (Section V-F)

- gtrex 1.1.0 in one CPU process on an Intel Core Ultra 7 265K, Python
  3.12.14.
- Corpus B: one warm-up and five measured runs for each task; the paper
  reports medians. Each run builds fresh source views and reuses them for all
  quotations of a window. Loading the input is not timed.
- Corpus A: every quotation against its full MD&A section under the default
  policy, with parsing not timed. The range in the paper is over repeated
  runs in one process. The run with eight worker processes uses
  `ProcessPoolExecutor` with one source for each task.
- The sizes of a certificate and of its export are averages over the Corpus B
  run through the command line: `gtrex verify` with the marker pattern, then
  `prov_export.py`.

## PROV export (Section III-C)

`prov_export.py` converts the output of `gtrex verify -o ... --manifest ...`
into one PROV-JSON document. The example export that the paper mentions was
made with gtrex 1.1.0 from quotations of the study. It is not in this
repository.

`example/` holds a run on invented text in its place, made with gtrex 1.4.9:
the source text, the claims, the certificates (`certified.jsonl`), the
manifest (`run.json`) and their export (`run.prov.json`). The certificates
and the export can be made again from the source text and the claims;
`example/README.md` gives the commands. To export the stored certificates and
manifest again, run this from the repository root:

```bash
python paper/prov_export.py paper/example/certified.jsonl paper/example/run.json -o paper/example/run.prov.json
```

With the `prov` package installed (`pip install prov`), `--check` loads the
document with that reference implementation, round-trips it and prints it as
PROV-N. The example contains one bundle and 80 records.
