---
name: gtrex
description: Verify quotation provenance in language model extraction pipelines. Use for grounding or locating quoted evidence, checking citations for hallucinated quotations, and auditing exports for missing evidence.
license: MIT
compatibility: Python 3.10 to 3.14 with gtrex 1.4.9. Verification runs offline with no runtime dependencies.
metadata:
  version: "1.4.9"
  repository: "https://github.com/orhung/gtrex"
---

# gTrex in an extraction pipeline

gTrex checks whether a quotation that a language model gives as evidence is
in its source text, under a declared and fingerprinted policy. Each check
gives a certificate: verdict, normalization tier, and the character offsets
of the source span. A run gives a manifest with the policy, its fingerprint
and the counts.

It checks presence (G1) and location (G2) of the quotation. It does not
check that the quotation supports the extracted value or claim. A quotation
that fails is one the policy will not vouch for. It is not proof that the
model invented it.

## Rules for this work

- Work in the developer's repository. For an audit, inspect existing
  inputs and report findings. Change the pipeline when integration is requested.
- Ask before you install a package, add a dependency, or change CI. Show
  the exact command or diff when seeking approval. Honor approval already
  given for the same change.
- Keep the model's wording. Never replace an extracted quotation in place
  without keeping the original next to it.
- A substituted span is verified source text, but nothing checks that it
  says what the model's quotation said. Count a repair as evidence for the
  extracted value only after a person has reviewed it. Repair is off unless
  the developer turns it on.
- Never send the developer's documents, prompts or outputs anywhere. gTrex
  runs locally and needs no network after the install.
- Do not loosen the policy, the markers or the gate to raise a rate. Report
  the rate the default policy gives, and let the developer decide.

## Workflow

For an integration, use the steps that apply to the pipeline:

```
- [ ] 1. Survey the repository and find the call, the quotations and the source text
- [ ] 2. Add gtrex==1.4.9 to the project's dependency file (ask first)
- [ ] 3. Verify every quotation, keep the certificates, write a run manifest
- [ ] 4. Decide what happens to records that do not verify
- [ ] 5. Locations, repeated passages and parser markers, where they apply
- [ ] 6. Audit the export for missing evidence, if the pipeline exports a table
- [ ] 7. Add a gate to the tests or CI (ask first); PROV export if wanted
- [ ] 8. Run once and report to the developer
```

### 1. Find the call, the quotations and the source text

Resolve bundled scripts and references relative to this SKILL.md. From the
skill's folder, pass the absolute path of the developer's repository to the
read-only survey. Its JSON lists places to inspect:

```bash
python scripts/survey.py PATH/TO/REPO
```

The survey reports the gtrex distribution installed for the interpreter
that runs it. Once gtrex is installed, check what the pipeline actually
imports from its own working directory and environment:
`python -c "import gtrex; print(gtrex.__version__, gtrex.__file__)"`.
The survey finds call shapes and field names only. Read the code and answer
three questions:

1. Where does the pipeline call the model, and where do quotations or
   evidence come back? Note the field names (for example `quote`,
   `evidence`, `extraction_text`).
2. What exact text did the model see? Follow the document from the file to
   the prompt: PDF or HTML conversion, cleaning, chunking. The source given
   to gTrex must be that text, character for character. A quotation checked
   against another conversion of the document can fail although the model
   quoted correctly.
3. Does the pipeline store a location (offsets) for each quotation, and in
   which text?

If the text the model saw is not kept, the first change is to keep it: write
each distinct model-visible source as UTF-8 with `newline=""` to preserve
line endings. If the model saw a chunk, give the verifier that chunk and keep
its ID on the record. A match elsewhere in the parent document can otherwise
certify words the model never saw. Keep parent-document coordinates separately.

### 2. Add the dependency

With approval, add `gtrex==1.4.9` using the project's package manager and
dependency file. Use the environment that runs the pipeline. gtrex 1.4.9 supports
Python 3.10 to 3.14 and pulls in no other package. If the pinned version is unavailable on
the index, use a maintainer-supplied 1.4.9 wheel with approval or pause the
installation. For an index that carries this version:

```bash
python -m pip install gtrex==1.4.9
python -m gtrex --version
```

### 3. Verify, keep certificates, write a manifest

Use the built-in `DEFAULT` policy unless the developer decides otherwise:

- `DEFAULT` accepts exact text and differences in whitespace, typography
  and letter case. This is the one to start with.
- `STRICT` accepts only character-identical quotations.
- `PERMISSIVE` also accepts matches after all punctuation is removed, which
  makes different statements collide. Use it only to measure how much such
  a policy inflates a rate.

Choose the check before choosing the interface. Use `verify` for presence.
For stored offsets, use `verify_at(claim, start, end)` or
`gtrex verify --at-offsets`. Offsets are zero-based Unicode code points
in the retained source, with an exclusive end. A repeated phrase at another
location can pass the presence check.

**Command line.** The pipeline writes one JSON line per quotation with a
string `claim` and exactly one of `source_path` or an inline `source`.
The CLI omits inline source text from its output. Keep the original input
records and source snapshots for replay. Resolve relative source paths from
the working directory or set the input root explicitly:

```bash
gtrex verify claims.jsonl -o certified.jsonl --manifest run.json
```

**Python.** Reuse one `Verifier` per distinct source text and keep the
certificate with each record. This example runs as printed:

<!-- example: wire-python -->
```python
import json
from pathlib import Path

from gtrex import DEFAULT, LadderProfile, Manifest, Verifier

# The pipeline keeps the text it sent to the model, once per document.
sent = "The harbour board met on Monday.\nIt raised the berth fee to 14 crowns."
Path("texts").mkdir(exist_ok=True)
Path("texts/minutes-03.txt").write_text(sent, encoding="utf-8", newline="")

records = [  # what the pipeline extracted, one record per quotation
    {"id": "r1", "field": "fee", "claim": "raised the berth fee to 14 crowns",
     "source_path": "texts/minutes-03.txt"},
    {"id": "r2", "field": "fee", "claim": "raised the berth fee to 41 crowns",
     "source_path": "texts/minutes-03.txt"},
]

policy = DEFAULT
profile = LadderProfile(tiers=list(policy.resolved_ladder().names()),
                        policy_fingerprint=policy.fingerprint)
verifiers = {}
certified = []
for record in records:
    path = record["source_path"]
    if path not in verifiers:     # one Verifier per document, read as gtrex verify reads it
        verifiers[path] = Verifier(Path(path).read_bytes().decode("utf-8"), policy)
    certificate = verifiers[path].verify(record["claim"])
    profile.add(certificate)
    certified.append({**record, "gtrex": certificate.as_dict()})

manifest = Manifest(policy=policy, profile=profile,
                    inputs={"documents": len(verifiers), "claims": len(certified)})
Path("certified.jsonl").write_text(
    "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in certified), encoding="utf-8")
Path("run.json").write_text(manifest.to_json(), encoding="utf-8")

assert [row["gtrex"]["verdict"] for row in certified] == ["grounded", "unlocated"]
assert profile.accepted_rate == 0.5
```

Keep `certified.jsonl` and `run.json` next to the pipeline's outputs for the
same run. The manifest records the policy, its fingerprint, the package
version and the Unicode version; report the fingerprint with any rate. With
`source_path` in each record, `gtrex verify` on the same records gives the
same certificates, so the run can be checked again later. Add the outcome to
the pipeline's own records (for example `evidence_grounded` and
`needs_review`) and leave the extracted text as it is.

A placeholder such as `N/A` in an evidence field is verified like any other
text. It ends `unlocated` unless the source holds the same text: a source
line `Net earnings: N/A.` grounds it, and under `DEFAULT` so does one with
`n/a`. So mark missing evidence before
verification (an empty or null field, or a placeholder the pipeline uses),
and report those records as missing evidence, whatever their verdict. Keep
them in the run, so the share counts them. Preserve the raw evidence value.
When a populated field requires evidence and its evidence list is absent or
empty, emit one missing-evidence record for that field. A record whose quotation is null
goes in with `claim` set to `""`, which ends `degenerate` (`verify` takes a
string only). Never drop such a record before verification: the share would
rise without anyone noticing.

The record and certificate formats, verdicts, tiers and policy table are in
[references/records-and-policies.md](references/records-and-policies.md).
Every command and option is in [references/commands.md](references/commands.md).

### 4. Records that do not verify

Ask the developer which of three routes each kind of record takes:

- **Reject**: drop the record or mark it as without evidence.
- **Flag for review**: keep it, mark it, and send it to a person.
- **Repair**: let gTrex look for the nearest source span and store the
  source's own characters, under four guards. This is off unless the
  developer turns it on.

If the developer turns repair on, say these four things:

1. Without a threshold, repair uses `DEFAULT_REPAIR_THRESHOLD`, 0.65, which
   was never calibrated, and warns (`DefaultThresholdWarning`).
2. A repair can change what the quotation says. The guards block common
   changes to figures, negation and direction words; they do not prove the
   stored span says what the model's quotation said. Every repair needs
   review before it counts as evidence.
3. `gtrex repair claims.jsonl -o repaired.jsonl --changes` keeps the model's
   wording in `gtrex.claim_original` with or without the changes option.
   The option adds a word-level diff for review. The default repair mode
   can substitute source text in the output claim. To retain the extracted
   claim there as well, use `gtrex repair --repair-mode annotate`.
4. Calibrate the threshold from labelled repairs with `gtrex calibrate`
   before relying on it. At the default `--alpha` and `--delta` (0.05 each)
   the risk test needs at least 59 independent examples, one per document,
   when none is unfaithful. Then pass `--calibration` to `gtrex repair`.

Details and the review queue: [references/repair-and-review.md](references/repair-and-review.md).

### 5. Locations, repeated passages and markers

- If records store offsets, check that location (G2): `verify_at` in Python,
  or `gtrex verify --at-offsets` with `start` and `end` in each record.
  `verify` alone reports the first copy of a repeated passage.
- If the parser writes marks the document does not have (heading tags, cell
  bars, page lines), declare them with a marker pattern and compare the
  three built-in policies with and without it:
  `gtrex sensitivity claims.jsonl --marker-pattern REGEX`.

Recipes: [references/location-and-markers.md](references/location-and-markers.md).

### 6. Missing evidence in exports

If the pipeline exports a CSV of answers with evidence columns, run
`gtrex audit-export answers.csv -o audit.json`. It fails (exit status 1) when
a populated answer has no evidence. It checks presence only, not the
evidence itself. It finds answer columns by name only. With the prefix `Q`
(the default, also when passed as `--answer-prefix Q`) an answer column
starts with `Q` and a digit. With any other `--answer-prefix`, every column
that starts with that prefix is one. If the export's answer columns share
no prefix, audit a copy whose columns have one (for example `ans_<field>`
and `ans_<field>_evidence`). Exit status 1 also means that the CSV could not
be audited; the message on standard error says which. Column rules are in
[references/commands.md](references/commands.md).

### 7. A gate in tests or CI

Measure the baseline with the intended policy. Show the counts and agree
with the developer on the lowest acceptable share. Copy
`scripts/gate.py` into their repository (for example to `tools/`), and run it
on the verification manifest and its matching certificates. A successful
verification command can still produce ungrounded records. The gate checks
the accepted share and refuses repair output. A literal placeholder can
pass the gate, so check missing evidence separately when it matters. When
the run checks stored offsets (`--at-offsets`), also pass
`--expect-scope span` to `gate.py`: the policy fingerprint does not record
the scope of the check.
The threshold below is an example:

```bash
python tools/gate.py run.json --min-share 0.95 --expect-policy e7f3cb264417247b --certified certified.jsonl
```

`e7f3cb264417247b` is the fingerprint of `DEFAULT` without markers. A marker
pattern or any other setting gives another fingerprint: take it from the
first line of `gtrex explain` with the same options (for example
`gtrex explain --marker-pattern REGEX`), or from `policy.fingerprint` in
Python. Keep `certified.jsonl` and
`run.json` with the run's outputs. They hold the quotations and the source
spans, so ask the developer before a CI step uploads them to the CI service
or anywhere else. CI examples, a pytest form, and the optional
W3C PROV-JSON export are in
[references/gate-and-provenance.md](references/gate-and-provenance.md).

### 8. Report to the developer

Verify a saved extraction and its captured source, or run the integrated
pipeline once within the user's authorized scope. Report in this shape:

```
Wired: <files changed, one line each>
Policy: <name>, fingerprint <16 hex characters>, gtrex <version>
First run: <N> quotations; <n> grounded (<share>); by tier: exact <a>, whitespace <b>,
           typography <c>, case <d>; grounded_loose <e>; stitched <f>; unlocated <g>; degenerate <h>
Missing evidence: <m> of <n populated fields that require evidence>
Failures go to: <reject | review | repair>, as wired in <file>
Gate: <command>, minimum share <value>, in <file>
You decide: <the open choices, such as repair on or off, the minimum share, markers>
```

When the first run fails many quotations, read
[references/troubleshooting.md](references/troubleshooting.md) before you
change anything.
