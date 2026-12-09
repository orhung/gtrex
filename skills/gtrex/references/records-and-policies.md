# Records, certificates and policies

Contents: input records; output records; certificate fields; verdicts;
tiers; built-in policies; the manifest; building records from a pipeline.

## Input records

`gtrex verify`, `gtrex repair` and `gtrex sensitivity` read JSON Lines, as
UTF-8. Each record needs a string `claim` (the quotation) and exactly one of
an inline `source` or a `source_path`:

```jsonl
{"id": "r1", "claim": "raised the berth fee to 14 crowns", "source_path": "texts/minutes-03.txt"}
```

- `source_path` is read as UTF-8, byte for byte, with no newline
  translation. A relative path is taken from the current folder, or from
  `--root` when given.
- An `id` names the record in messages, in `gate.py` and in the PROV export.
  Without one, a `gtrex` message names the record by its line in the file
  (`#12`). `gate.py` and the PROV export name a record that has no `id`, or
  the id `null`, by its record number: records are counted from 1, and blank
  lines are not counted.
- Records that share a source are grouped, so each document is read and
  indexed once.
- `verify --at-offsets` also needs integer `start` and `end` in every record:
  zero-based code-point offsets into the source, `end` exclusive.

## Output records

`verify` and `repair` write each record back with its result under one key,
`gtrex`. Other fields pass through unchanged and in input order, except an
inline `source`, which is left out. A record that already has a `gtrex` field
is refused unless `--replace-existing` is given.

For `verify`, `gtrex` holds the certificate. For `repair`, it holds the
repair result (see [repair-and-review.md](repair-and-review.md)).

## Certificate fields

| Field | Meaning |
|---|---|
| `verdict` | one of the five verdicts below |
| `grounded` | whether the policy accepts the quotation |
| `tier` | the tightest tier that contains the whole quotation, or `null` |
| `tier_sound` | whether that tier is declared sound |
| `start`, `end` | offsets of the source span, `end` exclusive; `null` without a location |
| `span_text` | the source's own characters at those offsets |
| `contiguous` | whether the match is one run of source text |
| `had_ellipsis` | whether the quotation has an ellipsis |
| `fragments`, `fragments_found`, `fragment_statuses` | the ellipsis fragments, when they were searched |
| `scope` | `document` for `verify`, `span` for `verify_at` |
| `requested_span` | the offsets a span check was asked about |
| `found_elsewhere` | on a failed span check: whether a match exists at other offsets |
| `policy_fingerprint` | the 16-character identity of the policy |
| `source_sha256` | SHA-256 of the source text as UTF-8 |
| `notes` | remarks of the verifier |

`source[start:end] == span_text` holds for every certificate with offsets.

## Verdicts

| Verdict | The quotation is |
|---|---|
| `grounded` | contained at a tier the policy accepts |
| `grounded_loose` | contained only at a tier past the policy's cut. It is not grounded. |
| `stitched` | split at an ellipsis: not contained as a whole, but each part is found on its own. `DEFAULT` does not accept it. |
| `unlocated` | contained at no tier, or not at the stored offsets |
| `degenerate` | without a letter or digit; there is nothing to verify |

## Tiers

The tiers are cumulative. Each forgives what the tiers above it forgive, and
one thing more.

| Tier | Forgives | Sound |
|---|---|---|
| `exact` | nothing (declared markers become spaces first) | yes |
| `whitespace` | line breaks, indentation, repeated and special spaces | yes |
| `typography` | HTML entities, curly quotes, dashes, minus signs, hyphen variants, the ellipsis character, soft hyphens, zero-width characters, compatibility forms | yes |
| `case` | letter case | yes |
| `skeleton` | every character that is not a letter or digit | no |

`skeleton` is unsound: removing punctuation makes `($10.0 million)` and
`$100 million` the same text.

## Built-in policies

| Policy | Accepts through | Ellipsis | Repair mode | Fingerprint |
|---|---|---|---|---|
| `STRICT` | `exact` | `reject` | `off` | `5d19090f1289b5d1` |
| `DEFAULT` | `case` | `fragments` | `substitute` | `e7f3cb264417247b` |
| `PERMISSIVE` | `skeleton` | `ignore` | `off` | `1c08d07c06721bdd` |

- `STRICT` has no `case` and no `skeleton` tier; a quotation that differs in
  whitespace or typography is `grounded_loose`.
- `DEFAULT` accepts the four sound tiers. Its repair mode only matters when
  `Repairer` or `gtrex repair` runs; `Verifier` and `gtrex verify` never
  repair.
- `PERMISSIVE` accepts the unsound tier, treats an ellipsis as ordinary
  characters and turns the numeric and polarity guards off. It exists to
  measure inflation, not to report a rate.

Any change to a setting, a marker pattern or the `upstream` identifiers gives
another fingerprint. `gtrex explain` prints a policy with every assumption.
`Policy(upstream={"parser": "...", "prompt": "..."})` seals the identifiers of
the parser and prompt into the fingerprint; gTrex does not check them.

## The manifest

`gtrex verify --manifest run.json`, or `Manifest(...).to_json()` in Python,
writes one JSON object. The keys a gate or a report reads:

| Key | Holds |
|---|---|
| `tool.version`, `tool.verifier_revision`, `tool.unicode_version` | what produced the run |
| `policy`, `policy_fingerprint` | the full policy and its identity |
| `rates.policy_accepted_rate` | share of claims whose certificate is grounded |
| `rates.exact_floor` | share contained at `exact` |
| `profile.total`, `profile.accepted`, `profile.by_tier` | the counts |
| `inputs.claims`, `inputs.documents` | what was read |

## Building records from a pipeline

Each quotation becomes one record. When one model answer carries several
quotations, make one record per quotation and keep a field that points back
to the answer and the extracted field. Keep the pipeline's own fields; gTrex
passes them through.

<!-- example: records-from-answers -->
```python
from gtrex import DEFAULT, Verifier

source = "The ferry leaves the north pier at dusk.\nDogs are not carried after noon."
answer = {  # three quotations and a populated field with no evidence
    "doc": "timetable-7",
    "fields": {
        "departure": {"value": "dusk", "evidence": ["The ferry leaves the north pier at dusk."]},
        "dogs": {"value": "allowed", "evidence": ["Dogs are carried after noon.",
                                                  "carried after noon"]},
        "capacity": {"value": 80, "evidence": []},
    },
}
records = [
    {"id": "{}:{}:{}".format(answer["doc"], name, number), "field": name,
     "claim": "" if quote is None else quote, "missing_evidence": not quote}
    for name, item in answer["fields"].items()
    for number, quote in enumerate(item.get("evidence") or [None])
]
verifier = Verifier(source, DEFAULT)
verdicts = {record["id"]: verifier.verify(record["claim"]).verdict for record in records}
assert verdicts == {
    "timetable-7:departure:0": "grounded",
    "timetable-7:dogs:0": "unlocated",   # the model dropped the negation inside the quotation
    "timetable-7:dogs:1": "grounded",    # a short quotation can leave the negation outside
    "timetable-7:capacity:0": "degenerate",
}
```

The second dogs quotation is grounded: the words are in the source. Containment does
not check what the quotation leaves out, nor whether it supports the value
`allowed`. Check the field against the quotation separately, and treat very
short quotations with care.
