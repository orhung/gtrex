# Example run

One run of `gtrex verify` on invented text, with its PROV export. The source
text and the eight claims were written for this repository, so that every
verdict occurs. They are not the output of an extraction run, and the two
model names are invented.

| File | Content |
|---|---|
| `source.txt` | The source text |
| `claims.jsonl` | Eight claims. Each has an `id` and a `source_path`; seven have a `model` |
| `certified.jsonl` | The certificates, written by `gtrex verify -o` |
| `run.json` | The manifest of the run, written by `gtrex verify --manifest` |
| `run.prov.json` | The PROV export of the certificates and the manifest, written by `../prov_export.py` |

## Commands

The three output files were written by these two commands, run in this folder
with gtrex 1.4.9 (default policy):

    gtrex verify claims.jsonl -o certified.jsonl --manifest run.json
    python ../prov_export.py certified.jsonl run.json -o run.prov.json

With the reference `prov` library installed (`pip install prov`), `--check`
loads the export, round-trips it and prints it as PROV-N:

    python ../prov_export.py certified.jsonl run.json -o run.prov.json --check

The last line it prints for this run is

    valid PROV-JSON: 1 bundle(s), 80 records, round trip unchanged

## What the run holds

The default policy accepts 4 of the 8 claims.

| Record | Model | Verdict | Tier | Offsets | In the export |
|---|---|---|---|---|---|
| `q1` | `example-model-a` | `grounded` | `exact` | 35 to 81 | `g:span-q1`, with location and derivation |
| `q2` | `example-model-a` | `grounded` | `whitespace` | 82 to 155 | `g:span-q2`, with location and derivation |
| `q3` | `example-model-b` | `grounded` | `typography` | 254 to 315 | `g:span-q3`, with location and derivation |
| `q4` | none | `grounded` | `case` | 317 to 382 | `g:span-q4`, with location and derivation |
| `q5` | `example-model-b` | `grounded_loose` | `skeleton` | 157 to 252, not accepted | `g:result-q5`, no location |
| `q6` | `example-model-a` | `stitched` | none | none | `g:result-q6`, no location |
| `q7` | `example-model-b` | `unlocated` | none | none | `g:result-q7`, no location |
| `q8` | `example-model-a` | `degenerate` | none | none | `g:result-q8`, no location |

`q2` and `q3` cross a line break of the source. `q3` has straight quotation
marks where the source has curly ones. `q5` has a comma where the source has
a dash, which only the `skeleton` tier ignores. `q6` joins two sentences with
an ellipsis. `q7` changes a number. `q8` holds no letter or digit.

## A new run

A new run gives the same certificates. The manifest changes: it records the
time of the run, the Python and Unicode versions and the platform. The files
here come from Python 3.12.14 (Unicode 15.0.0). The export names the run and
its bundle after the policy fingerprint and a digest of that time, and it
carries the time and the versions, so `run.prov.json` changes with the
manifest. The manifest gives the time to the second. Two runs under one
policy that end in the same second get the same run and bundle names, so
keep their exports in separate files.

On Windows gtrex writes `certified.jsonl` and `run.json` with CRLF line ends.
This repository stores them with LF, and the tests accept both. The export is
the same for both.

`tests/test_prov_export.py` checks that the certificates here equal what the
verifier of this repository gives for `claims.jsonl` and `source.txt`, and
that `run.prov.json` equals a new export of `certified.jsonl` and `run.json`
byte for byte.
