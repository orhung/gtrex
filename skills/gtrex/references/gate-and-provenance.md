# A gate in tests or CI, and the PROV export

Contents: what to gate; the gate script; a CI job; a pytest form; the PROV
export.

## What to gate

Gate the manifest of a `gtrex verify` run. Two places fit most pipelines:

- **CI**: run on recorded model outputs, a fixed sample of documents with
  the answers stored from an earlier pipeline run. CI then does not call
  the model, and the gate gives the same result on every run.
- **Production batches**: run after each batch, before its outputs are
  used.

The developer sets the minimum share. Start from the share of the first run
and agree a level with them; do not pick it for them. Fix the policy with
the `--expect-policy` option of `gate.py`, so the gate cannot pass because
the policy was loosened.

## The gate script

`scripts/gate.py` in this skill uses only the standard library and does not
need gtrex. Copy it into the developer's repository, for example to
`tools/gate.py`.

```bash
python tools/gate.py run.json --min-share 0.95
python tools/gate.py run.json --min-share 0.95 --expect-policy e7f3cb264417247b --certified certified.jsonl --list 20
```

`gate.py` prints one JSON object: `passed`, `share`, `min_share`, `claims`,
`grounded`, `policy_fingerprint`, `problems`, and with `--certified` also
`not_grounded` and `not_grounded_ids`. The share is `profile.accepted /
profile.total` of the manifest; a manifest whose `rates.policy_accepted_rate`
disagrees with those counts is refused. Exit status 0 when the gate passes, 1
when the share is below the minimum or the files disagree, 2 when an input
cannot be read, is not a consistent manifest, or is the output of `gtrex
repair`. A manifest or a certificate without a policy fingerprint (16
lowercase hexadecimal characters) also ends with exit status 2, with or
without `--expect-policy`.

`gate.py` also takes `--expect-scope`, which needs `--certified`. With
`--expect-scope span`, every certificate in the file must have the scope
`span`, which a run with `--at-offsets` writes. With
`--expect-scope document`, every one must come from a run without it. The
result then also holds `expected_scope`, `other_scope` and
`other_scope_ids`, and a certificate with another scope fails the gate (exit
status 1).

## A CI job

A GitHub Actions step list; adapt it to the CI the developer uses. Ask
before changing CI.

```yaml
      - name: verify the quotations of the recorded run
        run: |
          python -m pip install gtrex==1.4.9
          gtrex verify ci/claims.jsonl -o ci/certified.jsonl --manifest ci/run.json --root ci
          python tools/gate.py ci/run.json --min-share 0.95 --expect-policy e7f3cb264417247b --certified ci/certified.jsonl
```

The job keeps the certificates on the runner. `certified.jsonl` holds every
quotation and the source span it matched, so a step that uploads it as a CI
artifact stores model outputs and document text with the CI service. Add
such a step only when the developer decides that those files may be stored
there.

When the pipeline writes `certified.jsonl` and `run.json` itself (the Python
wiring), run the pipeline's own step in place of `gtrex verify`.

When the records store offsets, check the location in both commands:

```bash
gtrex verify ci/located.jsonl -o ci/certified.jsonl --manifest ci/run.json --root ci --at-offsets
python tools/gate.py ci/run.json --min-share 0.95 --expect-policy e7f3cb264417247b --certified ci/certified.jsonl --expect-scope span
```

The policy fingerprint does not record the scope of the check, so `gate.py`
needs `--expect-scope span` to see it. Without that option, a run that lost
`--at-offsets` passes the gate as a document check: a quotation that is
elsewhere in the source then counts as verified.

## A pytest form

When the pipeline already writes `run.json` in a test, the check can live in
the test suite. This example runs as printed; in the developer's suite, the
test calls `check_run` on the manifest the test run wrote.

<!-- example: pytest-gate -->
```python
import json
import math
from pathlib import Path

from gtrex import DEFAULT, LadderProfile, Manifest, Verifier

MIN_SHARE = 0.95                       # set by the developer
EXPECTED_POLICY = "e7f3cb264417247b"   # DEFAULT in gtrex 1.4.9, written out


def check_run(manifest_path):
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    assert "repairs" not in manifest, "gate the manifest of the `gtrex verify` run"
    assert manifest["policy_fingerprint"] == EXPECTED_POLICY, manifest["policy_fingerprint"]
    total, accepted = manifest["profile"]["total"], manifest["profile"]["accepted"]
    assert type(total) is int and type(accepted) is int and 0 <= accepted <= total, (
        total, accepted)
    assert total > 0, "the run holds no claims"
    share = accepted / total             # the counts decide, not the stored rate
    assert math.isclose(manifest["rates"]["policy_accepted_rate"], share, abs_tol=1e-9)
    assert share >= MIN_SHARE, "{:.2%} of quotations verify; the minimum is {:.0%}".format(
        share, MIN_SHARE)


def write_run(path, source, quotes):
    profile = LadderProfile(tiers=list(DEFAULT.resolved_ladder().names()),
                            policy_fingerprint=DEFAULT.fingerprint)
    verifier = Verifier(source, DEFAULT)
    for quote in quotes:
        profile.add(verifier.verify(quote))
    manifest = Manifest(policy=DEFAULT, profile=profile, inputs={"claims": len(quotes)})
    Path(path).write_text(manifest.to_json(), encoding="utf-8")


source = "The lock opens at six. Barges wait at the lower basin."
write_run("passing.json", source, ["The lock opens at six.", "Barges wait at the lower basin."])
check_run("passing.json")
write_run("failing.json", source, ["The lock opens at six.", "Barges wait at the upper basin."])
try:
    check_run("failing.json")
except AssertionError as error:
    assert "50.00% of quotations verify" in str(error)
else:
    raise AssertionError("the gate let a run with one failed quotation of two pass")
```

`EXPECTED_POLICY` is written out on purpose. A value read from the installed
package (`DEFAULT.fingerprint`) moves with an upgrade, and the test then
accepts the new policy without anyone deciding so.

## The PROV export (optional)

`paper/prov_export.py` exports the certificates and the manifest of one
`gtrex verify` run as one W3C PROV-JSON document. It is a script in the
gTrex repository and is not part of the installed package. It needs only
the standard library; `--check` also needs the `prov` library.

To get it, with the developer's consent (it is a download):

```bash
git clone -b v1.4.9 https://github.com/orhung/gtrex gtrex-src
```

`v1.4.9` is the tag of the installed version, so the script matches the
package. Check that the first `## ` heading of `gtrex-src/CHANGELOG.md` names
the installed version, copy `gtrex-src/paper/prov_export.py` into the
developer's repository (for example to `tools/`), and delete the clone. Then:

```bash
python tools/prov_export.py certified.jsonl run.json -o run.prov.json
python tools/prov_export.py certified.jsonl run.json -o run.prov.json --check
```

Inputs are the JSONL of `gtrex verify -o` and the manifest of the same run,
or the files the Python wiring writes in the same shape: each record an
object with a string `claim` and an object `gtrex`, the manifest's
`inputs.claims` and `profile.total` equal to the number of records, and its
`profile.accepted` equal to the number of accepted ones. The script refuses `gtrex
repair` output. A grounded quotation becomes a certified span with its
location and a quotation derivation from the source; every other verdict
becomes a result without a location. The manifest file must travel with the
export, because the export carries selected manifest fields only.
