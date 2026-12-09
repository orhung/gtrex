# Troubleshooting

Contents: many quotations fail; one kind of failure; command errors;
repair and calibration messages; the wrong gtrex is imported.

Do not change the policy, the markers or the gate to make a failure go
away. Find the cause, fix it where it arises, and report what changed.

## Many quotations fail on the first run

Read five failed records next to their source before changing anything.

- **The source is not the text the model saw.** The pipeline sent a cleaned, converted or chunked text to the
  model, and gTrex got the original file or another conversion. Search the
  source for a short, distinctive phrase of a failed quotation. If the
  phrase is missing or written differently, pass the text the model saw.
- **Line ends were translated.** Text written on Windows with Python's
  default newline handling gets CRLF line ends. gTrex reads `source_path`
  byte for byte, so offsets then count the extra characters. Write the text
  with `newline=""` and UTF-8.
- **Encoding damage.** A quotation with `Ã©` where the source has `é` is
  usually UTF-8 that the inference client decoded as Latin-1 or
  Windows-1252. Decode the response bytes as UTF-8 in the client. gTrex does
  not re-decode quotations; the gTrex guide (`docs/guide.md` in the repository) has a check that counts such
  failures in stored output.
- **Parser marks.** Heading tags, table bars or page lines inside the text
  make quotations across them fail. Declare them as markers
  ([location-and-markers.md](location-and-markers.md)).

## One kind of failure

| Certificate | Usual cause | What to do |
|---|---|---|
| `grounded_loose` at `skeleton` | the quotation differs in punctuation from the source, or the model wrapped it in quotation marks | review; for wrapping marks, see [location-and-markers.md](location-and-markers.md) |
| `grounded_loose` under `STRICT` | whitespace or typography differs | expected under `STRICT`; `DEFAULT` accepts these |
| `unlocated` under `STRICT`, grounded at `case` under `DEFAULT` | only letter case differs | expected: the `STRICT` ladder has no `case` tier |
| `stitched` | the quotation joins passages with an ellipsis | `DEFAULT` does not accept it; treat it as a failure or review it |
| `unlocated` with a changed figure, word or negation | the model changed the text | a failure; repair, if on, refuses most such changes at a guard |
| `unlocated` at stored offsets, `found_elsewhere` true | the offsets are wrong or count bytes or another text | fix the offsets; they are code points into the text the model saw |
| `degenerate` | the quotation has no letter or digit | the model gave no quotation |
| `unlocated` for `N/A`, `none` or a similar placeholder | the model gave no evidence | count it as missing evidence in the report; `gtrex audit-export` finds such cells in a CSV export |
| `grounded` for `N/A` or a similar placeholder | the source holds the same text, for example in a table; under `DEFAULT` also in another letter case (`n/a`) | still missing evidence: mark placeholders before verification and count them apart from the share |
| grounded, but the field is wrong | containment does not check support | check the field against the quotation separately |

A decomposed accent does not match its precomposed form, because
normalization works per character. Verify against the text exactly as the
model received it.

## Command errors

- `record ... already has a 'gtrex' field`: the input is an output of an
  earlier run. Use the original records, or pass `--replace-existing`.
- `not valid UTF-8`: convert the file to UTF-8 first.
- `record has neither 'source' nor 'source_path'`, or both: give exactly
  one per record.
- `--at-offsets requires start and end`: every record needs integer offsets.
- `invalid policy (...)`: the message names the setting, such as a marker
  pattern that cannot be compiled.

## Repair and calibration messages

- `DefaultThresholdWarning`, or `note: no threshold given; repairing at the
  default 0.65, which was never calibrated`: set a threshold the developer
  chose, or calibrate one.
- `Risk calibration failed: ...`: too few independent examples, or examples
  that share a group. At the default settings the risk test needs at least
  59 independent examples when none is unfaithful. The note lines on
  standard error say what was missing.
- `gtrex repair --calibration` refuses a coverage-only report, an unbound
  calibration, and one made for another policy. Run `gtrex calibrate` with
  the same policy options as the repair.

## The wrong gtrex is imported

An interpreter can import an older installed copy. Check which one runs:

```bash
python -c "import gtrex; print(gtrex.__version__, gtrex.__file__)"
```

The version must be 1.4.9, and the path must be in the environment the
pipeline uses.
