# Paper artifacts

This folder holds the PROV export script, an example run on invented text
and the notes behind the paper

> A. Orhun Gun and Pierre Jinghong Liang. *gTrex: Making LLM Extractions
> Auditable. Compliance-Grade Provenance with Five Levels of Grounding and
> Guarded Repair.*
> [arXiv:2612.09958](https://arxiv.org/abs/2612.09958)

This repository is gtrex 1.4.9. The paper's results come from release 1.1.0,
except the counts that "Which release produced the results" lists below.

## What is here

| File | Purpose |
|---|---|
| `NOTES.md` | Procedural detail the paper leaves out: releases and settings, policy fingerprints, sampling rules, the rules of the baseline and of the planted edits |
| `prov_export.py` | Exports gtrex certificates and their manifest as W3C PROV-JSON |
| `example/` | A `gtrex verify` run on invented text, made with gtrex 1.4.9: the source text, the claims, the certificates, the manifest and their PROV export. `example/README.md` gives the commands. |

The folder holds no script and no record of the study, and no table of its
results. `NOTES.md` gives procedure. The few results that it names are
printed in the paper; its sampling parameters (pool sizes, years, length
limits) are given only in `NOTES.md`.

## PROV export

`prov_export.py` writes the certificates of one run and selected fields of its
manifest as one W3C PROV-JSON document. It is a repository script, not part of
the installed package, and it needs only the standard library.

    gtrex verify claims.jsonl -o certified.jsonl --manifest run.json
    python paper/prov_export.py certified.jsonl run.json -o run.prov.json
    python paper/prov_export.py certified.jsonl run.json -o run.prov.json --check

`example/` holds one such run on invented text, with its export.

**Inputs.** The JSONL written by `gtrex verify -o` and the manifest written by
`gtrex verify --manifest` in the same run. The output of `gtrex repair` is not
exported. The certificate file must hold every record of the run: the script
compares the number of records with the number of claims in the manifest
(`inputs.claims`), and the numbers of records and of accepted records with the
manifest's profile (`profile.total`, `profile.accepted`). The record id is the `id` field of a record, or the record's
number when it has none or the id is null. Records are counted from 1, and
blank lines are not counted.

**What the document holds.** One bundle per run. The bundle holds the policy as
a plan, the run as an activity that gtrex carried out under that plan, each
source text (by its SHA-256), each model quotation, and one result per record.
A record with a `model` field that is not empty also gets an extraction
activity that is associated with that model.

**What is written for each verdict.**

| Verdict | Written as | Attributes | Location and derivation |
|---|---|---|---|
| `grounded` | certified span `g:span-<id>` (`g:CertifiedSpan`) | verdict, tier, policy identifier, the span text as `prov:value`, `g:start`, `g:end` | `prov:location` `char=<start>,<end>` and a `prov:Quotation` derivation from the source text |
| `grounded_loose` | result `g:result-<id>` (`g:Verdict`) | verdict, tier, policy identifier | none: the match lies at a tier the policy does not accept |
| `stitched` | result `g:result-<id>` | verdict, policy identifier, and `g:grounded` true when the policy accepts a quotation that is not contiguous | none |
| `unlocated` | result `g:result-<id>` | verdict, policy identifier | none |
| `degenerate` | result `g:result-<id>` | verdict, policy identifier | none |

A span is written only for a certificate that has the verdict `grounded`, is
accepted and contiguous, has integer offsets with `0 <= start < end` and has
a string `span_text` of `end - start` characters. Every other certificate
becomes a result.
Offsets count characters of the source text, from zero, and `end` is exclusive.
They are written as `xsd:int`, and as `xsd:integer` when they do not fit 32
bits.

**Names.** The record id and the model name are percent-encoded inside the
names of the PROV records. ASCII letters and digits, `_`, `.`, `-` and `~` stay
as they are. When the encoding changes an id, the raw id is kept as `g:recordId` on the
span or result. When it changes a model name, the raw name is kept as `g:name`
on the model. The policy identifier, the tool version and the first 16
characters of a source digest go into names in the same way; a version keeps
`+` and `!`. The prefix `g` stands for a namespace URI that is used as an
identifier only. The export does not need a page at that address.

The run and its bundle are named after the policy identifier and a digest of
the manifest's time, which is given to the second. Two runs under one policy
that end in the same second get the same two names. Their exports are
separate documents; do not merge them into one.

The association of an extraction with its model is named `_:assoc-<id>`. The
name `_:assoc-run` belongs to the association of the run with gtrex and the
plan, so for a record with the id `run` the extraction's association is named
`_:model-assoc-run`.

**What the export leaves out.** It carries the manifest's schema, policy
identifier, accepted tier, verifier revision, tool version, Python and Unicode
versions and time. The full policy and the profile stay in the manifest, so the
manifest file must travel with the export.

**Refusals.** The script checks all input before it touches the output file.
On a refusal it prints one line that starts with `prov_export:` to stderr and
ends with exit status 1, and an output file from an earlier run keeps its
content. It refuses:

- a manifest without `tool`, `policy`, `policy_fingerprint` or `schema`, or
  with a value of the wrong type in a field that is exported (a tool version
  that is not text, a time that is not written as a date and time, or a UTC
  offset outside -14:00 to +14:00);
- a record that is not an object with a string `claim` and an object `gtrex`;
- the output of `gtrex repair`: a record that holds a repair result (the
  message gives the line), or the manifest of a repair run, which has a
  `repairs` field;
- a certificate without `verdict`, `grounded`, `policy_fingerprint` or
  `source_sha256`, or with a value of the wrong type in one of them or in
  `tier`;
- a certificate whose verdict contradicts its `grounded` flag: gtrex accepts
  `grounded` always, `stitched` under some policies, and the other three
  verdicts never;
- a certificate made under another policy than the manifest's (the message
  gives the line and both policy identifiers);
- two records with the same record id (the message gives both lines);
- two different source digests that begin with the same 16 characters, or two
  different quotations whose digests do, because the export names sources and
  quotations by these characters;
- a certificate file that does not hold as many records as the manifest counts
  claims (the message gives both numbers). The file is incomplete or belongs
  to another run. A manifest whose `inputs.claims` is missing or is not an
  integer is not checked;
- a certificate file whose number of records or of accepted records differs
  from `profile.total` or `profile.accepted` in the manifest (the message
  gives both numbers). The certificates and the manifest come from different
  runs. A profile count that is missing or is not an integer is not checked.

The document is written to a temporary file in the output folder and then
moved into place, so the output file is always a complete document.

**`--check`.** Loads the document with the reference `prov` library
(`pip install prov`), serializes it, loads it again, compares the two, and
prints a PROV-N rendering with the number of bundles and records. The script
imports the library only for this flag. When the library is missing, the script
ends with exit status 1 and writes nothing. A document that the library rejects
is not written. The rendering is printed before the output file is written;
when it cannot be printed (the reading program has ended), the script ends
with exit status 1 and an earlier output file keeps its content.

## Which release produced the results

The paper's results come from **gtrex 1.1.0** (verifier revision 7), except
the counts listed below. Corpora A and B were verified with the 1.1.0 wheel
on Python 3.12.14 (Unicode 15.0.0); Python 3.14.6 (Unicode 16.0.0) gives the
same counts. The repair threshold is 0.65 unless 0.90 is stated. A rerun of
the Corpus C audit with 1.1.0 reproduced the reported counts. The Corpus D
offset audit, the Corpus E export audit, and the Corpus A counts of unmarked
joins and fields come from earlier runs with pre-release builds.

The current release is 1.4.9. With default settings and the three built-in
policies it gives the same verdicts, tiers, offsets and repair decisions as
1.1.0, with the same policy fingerprints. `tests/fixtures/replay_1_1_0.json`
holds the outcomes of the published 1.1.0 wheel on a fixed set of invented
cases, and `tests/test_replay_1_1_0.py` fails when this tree gives another
verdict, tier, offset, repair decision or policy fingerprint.
`pip install gtrex==1.1.0` is needed only when you want the release that
produced the paper's results.

`NOTES.md` lists the policy fingerprints of these runs.

## Data

Only the software is released. The extraction outputs, the model responses
and the reader labels stay private. The sources are public: SEC EDGAR,
CourtListener, the Harvard USPTO Patent Dataset, archived terms of service,
and CC-News. The paper reports aggregates and short excerpts, which do not
allow record-level reproduction. The text in `example/` is invented and
belongs to no corpus.

## What is not provided

- **The records of the five corpora, the aggregate result files and the
  scripts that computed the paper's numbers.** `NOTES.md` says how the
  Corpus B numbers were computed: the policies, the repair thresholds, the
  rules of the planted edits and the baseline.
- **LangExtract alignment results.** The paper audits the alignment step of
  LangExtract 1.7.0. Release 1.7.1 (October 2026) leaves the alignment
  defaults unchanged. The results are reported in the paper; the scripts and
  outputs behind them are not in this folder.
- **Reader labels.** Two readers labelled a random 100 of the 805
  substitutions on Corpus B, and all 70 substitutions with mixed token
  changes, 10 of which are among the 100. The labels exist and are not
  released. No reader judged the 222 guard refusals; the repair and refusal
  counts are mechanical.

## Rights

The code is licensed under the MIT license. The text in `example/` was written
for this repository. The repository holds no document from the study's sources
(SEC EDGAR filings, CourtListener opinions, the Harvard USPTO Patent Dataset,
archived terms of service and CC-News articles). Those documents keep their
original rights.
