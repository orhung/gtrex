# Contributing

## The one rule

**Any change that can alter a verdict must be reachable from `Policy` and must
land in the fingerprint.** A hidden constant in a helper function is exactly
the problem this package exists to fix. If you add a knob:

1. add the field to `Policy` (append it, so positional construction keeps its
   meaning) and validate its type in `__post_init__`,
2. add it to `Policy.as_dict()`, so it enters the fingerprint.
   `Policy.from_dict()` reads every dataclass field; a field that is not a
   plain JSON value also needs its conversion in `Policy._kwargs()`. The
   schema-1 migration (`_from_legacy`) lists its fields explicitly, and a
   file of revisions 2 to 6 that lacks the field takes its default,
3. document it in `docs/DECISIONS.md` — what it assumes, what it costs, when
   to change it,
4. add a test asserting the fingerprint changes when it changes, and a
   round trip through `to_json()` / `from_dict()`.

If the code changes a verdict or a repair decision for an unchanged
configuration, bump `VERIFIER_REVISION` (and `SCORER_REVISION` if scores
move), and say so in `CHANGELOG.md` with the fingerprints before and after.

## Adding a normalization tier

Tiers are cumulative and must satisfy these properties:

- **Monotone.** A claim contained at tier *i* must be contained at every later
  tier. `Ladder.__post_init__` cannot check this, so cover it with a test.
- **Sound-prefix** (enforced). Unsound tiers come last. Mark a tier *sound*
  only if everything it forgives is presentation rather than content in the
  domain it is meant for, and state that domain assumption in `rationale`. If
  you are not certain, it is unsound — say so in `rationale`, which is printed
  by `gtrex explain` and copied into every manifest.
- **Registered steps** (enforced). Every step is a `Transform` registered with
  `register_transform`, with a stable id and a version you bump whenever its
  output can change. A policy refuses anything else, because it could not be
  serialized or fingerprinted.
- **Whole characters.** A step that expands one character into several must
  emit them as one rewrite piece, so the verifier can refuse matches that
  split the expansion. Test the offsets: `source[start:end]` must equal the
  reported span.

Write the `rationale` for a reader deciding whether to trust your tier, not
for a reader who already agrees with you.

## No runtime dependencies

The package imports only the standard library, and CI asserts it. A
verification tool whose results move when a transitive dependency updates is
not a verification tool. Test and lint dependencies are fine.

## Invisible characters

Never write a zero-width space, soft hyphen, BOM or non-breaking space
literally into source. Use `\uXXXX`. Editors, formatters and git filters
rewrite invisible characters without asking, and in this codebase that would
silently change what counts as verbatim. `ruff` catches a zero-width space
(rule `PLE2515`) and, outside `tests/` and `examples/`, a non-breaking space
(`RUF001`). It does not catch a soft hyphen or a BOM.
`tests/test_hygiene.py` fails on all of these, and on a narrow no-break
space or a word joiner, in any tracked text file.

## Tests

```bash
pip install -e ".[dev]"
python -m pytest
ruff check src tests examples tools paper/prov_export.py skills/gtrex/scripts
```

Run the suite as `python -m pytest` from the repository root. `pyproject.toml`
puts `src/` on the import path, so the tests import the working tree even
when another gtrex is installed. To see which copy an interpreter imports:

```bash
python -c "import gtrex; print(gtrex.__version__, gtrex.__file__)"
```

The `test` extra adds the `prov` library. `pip install -e ".[dev,test]"`
installs `pytest`, `ruff` and `prov` together. The tests that read an export
of `paper/prov_export.py` with that library are skipped without it.

New behaviour needs a test that would fail without it. For anything touching
offsets, assert that the reported span round-trips: `source[start:end]` must
equal the text you claim is there.

New command line tests call `gtrex.cli.main` in-process, with `capsys` for the
output and a temporary folder for the files. All test and example text is
invented.

`tests/test_replay_1_1_0.py` compares default behaviour with the outcomes of
the published 1.1.0 wheel, stored in `tests/fixtures/replay_1_1_0.json`. Never
regenerate that fixture from a working tree. A change that makes this test
fail changes default behaviour: a verdict, a repair decision, a fingerprint,
a migration, a calibration binding or the output of a command. For a verdict
or a repair decision the rule at the top of this file applies.

`tests/test_docs.py` keeps the documents in line with the code. Every fenced
Python block in `README.md`, in this file and in the Markdown files of
`docs/` and `paper/` must follow a line `<!-- example: name -->`. The test
finds these blocks itself and runs each one exactly as printed, with warnings
as errors, so a block must be complete and its assertions must hold.

`tests/test_skill.py` does the same for the agent skill in `skills/gtrex/`:
it runs the marked Python blocks, checks every command and option the skill
names against `--help`, and runs the two scripts.

## Statistical claims

Statistical claims need an empirical test. `tests/test_conformal.py` checks
the coverage and risk guarantees by simulation rather than asserting that the
formula was typed correctly; hold new guarantees to the same standard.
