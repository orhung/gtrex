# Command reference

Contents: common options; `verify`; `repair`; `calibrate`; `sensitivity`;
`audit-export`; `explain`; exit status. `gtrex --help` and
`gtrex COMMAND --help` print the same options.

`python -m gtrex` starts the same command line as `gtrex`.

## Options that set the policy

`verify`, `repair`, `calibrate` and `explain` take these:

| Option | Effect |
|---|---|
| `--policy {default,strict,permissive}` | a built-in policy (default: `default`) |
| `--policy-file FILE` | a JSON policy; overrides `--policy` |
| `--accept-through TIER` | the loosest tier counted as grounded |
| `--marker-pattern REGEX` | parser layout markers, replaced by a space before comparison |
| `--ellipsis {reject,fragments,ignore}` | how a quotation with an ellipsis is treated |
| `--allow-unsound` | count unsound tiers as grounded |

`repair`, `calibrate` and `explain` also take `--repair-mode
{off,substitute,annotate}` and `--salvage {off,longest_grounded}`.

Each of these options gives another policy fingerprint than the built-in one.

## verify

```bash
gtrex verify claims.jsonl -o certified.jsonl --manifest run.json
gtrex verify claims.jsonl -o certified.jsonl --manifest run.json --at-offsets
gtrex verify claims.jsonl -o certified.jsonl --manifest run.json --root texts
```

| Option | Effect |
|---|---|
| `-o`, `--output FILE` | JSONL of certified records (default: standard output) |
| `--manifest FILE` | write the run manifest |
| `--root DIR` | base folder for relative `source_path` |
| `--at-offsets` | check only the span `start`..`end` of each record |
| `--replace-existing` | overwrite a `gtrex` field already in a record |

The headline and the tier table go to standard error.

## repair

```bash
gtrex repair claims.jsonl -o repaired.jsonl --manifest repair.json --changes
gtrex repair claims.jsonl -o repaired.jsonl --calibration calibration.json --changes
gtrex repair claims.jsonl -o repaired.jsonl --repair-mode annotate
```

| Option | Effect |
|---|---|
| `--threshold X` | substitution threshold in [0, 1] |
| `--calibration FILE` | use the threshold of a `gtrex calibrate` report, after checking it was made for this policy |
| `--changes` | add the word-level change record to every rewritten record |
| `--drop-rejected` | leave rejected records out of the output |
| `-o`, `--manifest`, `--root`, `--replace-existing` | as for `verify` |

Without `--threshold` or `--calibration`, and with no threshold in the
policy, repair uses the uncalibrated default 0.65 and says so on standard
error. `--threshold` and `--calibration` cannot be combined.

## calibrate

```bash
gtrex calibrate labelled.jsonl -o calibration.json
gtrex calibrate labelled.jsonl -o calibration.json --alpha 0.05 --delta 0.05
```

| Option | Effect |
|---|---|
| `--method {both,risk,coverage}` | which calibrations to run (default `both`) |
| `--alpha A` | bound on P(accepted and unfaithful) (default 0.05) |
| `--delta D` | failure probability of the guarantee (default 0.05) |
| `--coverage-alpha A` | miss rate on genuine repairs for the coverage method (default 0.10) |
| `--compare X` | also report what a hand-picked threshold does on this data |
| `--allow-repeated-groups` | accept several examples per group; the result is recorded as uncertified |

The input format is in [repair-and-review.md](repair-and-review.md). Pass the
same policy options as the repair run, so the calibration binds to that
policy.

## sensitivity

```bash
gtrex sensitivity claims.jsonl
gtrex sensitivity claims.jsonl --marker-pattern "\|"
gtrex sensitivity claims.jsonl -o sensitivity.json
```

Runs the claims under the three built-in policies and prints, for each, the
share accepted and the share contained as one run. With `--marker-pattern`
all three run with that pattern, and the table prints the fingerprint each
has with it. Also takes `--root`.

## audit-export

```bash
gtrex audit-export answers.csv -o audit.json
gtrex audit-export answers.csv -o audit.json --answer-prefix ans_ --evidence-suffix _evidence
gtrex audit-export answers.csv -o audit.json --evidence-map evidence_map.json
```

By default an answer column starts with `Q` and a digit, and its evidence
column has the same name with `_evidence` added. The digit is required for
the prefix `Q`, also when you pass `--answer-prefix Q`: a column `Q_total`
is not an answer column. With any other `--answer-prefix`, every column that
starts with that prefix is an answer column. A column whose name ends with
the evidence suffix is never one. Answer columns are
found by name only. `--evidence-map` takes a JSON object from answer columns
to evidence columns: it changes which evidence column belongs to an answer
column found that way, and it adds no answer column. An export whose answer
columns share no prefix must be audited as a copy whose columns have one,
for example `ans_<field>` with `ans_<field>_evidence`. Exit status 1 also
means that the CSV could not be audited (`cannot audit CSV` on standard
error). Placeholders such as `[]`
and `N/A` do not count as evidence. The report says `"complete": false` and
the exit status is 1 when a populated answer has no evidence, or when an
evidence column is missing (`missing_evidence_columns`). The audit checks
presence; it does not verify the evidence.

## explain

```bash
gtrex explain
gtrex explain --policy strict
gtrex explain --marker-pattern "\|"
```

Prints the ladder, every decision in force and the fingerprint.

## Exit status

0 on success. 1 when the input is invalid (the message names the file and
line), when a requested calibration fails, or when `audit-export` finds
missing evidence. 2 for a usage error. Output files are UTF-8.
