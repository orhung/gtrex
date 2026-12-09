# Locations, repeated passages and parser markers

Contents: checking a stored location; repeated passages; quotations wrapped
in marks; declaring parser markers; measuring their effect.

## Checking a stored location (G2)

`verify` answers whether the quotation is in the source, and reports the
first occurrence at the tightest tier. When the pipeline stores where the
quotation is, check that location with `verify_at(quote, start, end)`. A
match elsewhere in the document does not validate it.

Offsets are zero-based indices into the source string, counted in code
points as Python counts them, not in bytes. `end` is exclusive. The interval
must hold the quotation and nothing else. If the pipeline stores offsets
into a chunk, add the chunk's start in the document, or verify against the
chunk.

<!-- example: verify-at -->
```python
from gtrex import DEFAULT, Verifier

sentence = "Tickets are sold on board."
source = "Winter: " + sentence + "\nSummer: " + sentence + "\n"
verifier = Verifier(source, DEFAULT)

first = verifier.verify(sentence)               # G1 reports the first copy
start = source.index(sentence, first.end)       # the extraction stored the second copy
second = verifier.verify_at(sentence, start, start + len(sentence))
assert second.grounded and second.scope == "span"
assert source[second.start:second.end] == second.span_text

wide = verifier.verify_at(sentence, start, start + len(sentence) + 1)
assert wide.verdict == "unlocated" and wide.found_elsewhere is True
```

On the command line, give every record integer `start` and `end`:

```bash
gtrex verify located.jsonl -o certified.jsonl --manifest run.json --at-offsets
```

`found_elsewhere` is set only when a span check ends `unlocated`. `True` says
that `verify` finds the quotation at other offsets; it does not say where,
nor which copy the model read.

## Repeated passages

A boilerplate sentence can occur many times in one document. If the
pipeline does not store a location, `verify` tells you the quotation is in
the document, not which copy the model used. When the copy matters (for
example, the section the answer came from), add offsets to the extraction
output and check them with `verify_at`.

A substitution stores the span the aligner chose, at `repair.alignment.start`
and `repair.alignment.end`. Bind the stored text to those offsets with
`verify_at(repair.text, repair.alignment.start, repair.alignment.end)`, and
compare them with the location the extraction stored. Do not take the
offsets from `repair.after`: that certificate comes from `verify`, so its
offsets are those of the first occurrence. `repair.alignment` is set only
when the alignment ran. A quotation accepted or normalized at verification
has none; its `repair.before` certificate comes from `verify` too. The
aligner does not know which copy the model read either.

## Quotations wrapped in marks

The verifier does not remove quotation marks that a model put around its
quotation. Such a quotation fails or grounds only at `skeleton`. Remove one
enclosing pair only after the quotation as given failed, verify the inner
text, and keep both wordings and both certificates in the record, so the
record shows what the model wrote and what was verified.

## Declaring parser markers

If the parser writes marks into the text that the document does not have,
such as heading tags, table cell bars, page numbers or running headers, a
quotation that crosses one does not ground under `DEFAULT`. Declare them
with `marker_pattern`, a Python regular expression. Each match becomes one
space before comparison, in the source and in the quotation. Offsets and
`span_text` still refer to the text as given.

<!-- example: markers -->
```python
from gtrex import Policy, Verifier

MARKERS = "|".join([
    r"\[\[/?HEAD\]\]",              # heading tags
    r"\|",                          # the bar between table cells
    r"^Page [0-9]+ of [0-9]+$",     # a page number on its own line
])
policy = Policy(marker_pattern="(?m)" + MARKERS,
                upstream={"parser": "tide-parser 1.2", "prompt": "fees-v3"})
parsed = "[[HEAD]]Dues[[/HEAD]]\nberth|length|dues\nnorth quay|40 metres|12 crowns\n"

row = "north quay 40 metres 12 crowns"
assert Verifier(parsed, Policy()).verify(row).verdict == "grounded_loose"
cert = Verifier(parsed, policy).verify(row)
assert cert.grounded and cert.tier == "exact"
assert cert.span_text == "north quay|40 metres|12 crowns"
assert policy.fingerprint != Policy().fingerprint     # markers are part of the policy
```

Write each pattern as narrowly as the parser's output allows: verification
does not compare text that the pattern matches. `upstream` takes the
identifiers of the parser and the prompt; they enter the fingerprint, so a
run with another parser or prompt gets another one.

On the command line, `--marker-pattern` declares the pattern for `verify`,
`repair`, `calibrate`, `explain` and `sensitivity`.

## Measuring the effect of markers

Compare the three built-in policies on the same claims, without and with
the pattern:

```bash
gtrex sensitivity claims.jsonl
gtrex sensitivity claims.jsonl --marker-pattern "(?m)\[\[/?HEAD\]\]|\||^Page [0-9]+ of [0-9]+$"
```

With the pattern, the table prints the fingerprint each policy has with it.
Report the rate with the fingerprint of the policy that was actually used.
