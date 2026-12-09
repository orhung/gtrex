## What this changes

<!-- One or two sentences. -->

## Checks

- [ ] A change that can alter a verdict is reachable from `Policy` and lands in the fingerprint (CONTRIBUTING.md, "The one rule").
- [ ] If a verdict or a repair decision changes for an unchanged configuration, `VERIFIER_REVISION` (and `SCORER_REVISION` if scores move) is bumped, and `CHANGELOG.md` gives the fingerprints before and after.
- [ ] New tests use invented text.
- [ ] `python -m pytest` passes, and so does the `ruff check` line of CONTRIBUTING.md.
