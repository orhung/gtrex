# Documentation

These documents describe the verification policy. They are in the repository
only. The wheel on PyPI carries the package, with the README and the license
in its metadata. The source archive on PyPI also carries the changelog and
`examples/quickstart.py`.

- **[guide.md](guide.md)** — the user guide: policies, location checks,
  repair, the command line, calibration, the agent skill and the known
  limits. The README at the top of the repository is the short version.
- **[DECISIONS.md](DECISIONS.md)** — every parameter that can change a verdict:
  what it assumes, what it costs, and when to change it. Read this before
  reporting a grounding rate.
- **[EVIDENCE_MAP.example.json](EVIDENCE_MAP.example.json)** — an example
  mapping from flattened answer columns to grouped evidence fields, for
  `gtrex audit-export --evidence-map`.
- **[../examples/quickstart.py](../examples/quickstart.py)** — a self-contained
  tour on one short document. No corpus or model needed.
- **[../paper/README.md](../paper/README.md)** — the PROV export script, an
  example run on invented text and the notes behind the accompanying paper.
- **assets/** — the pictures that the README and the guide show, loaded by
  absolute address, so they also show on PyPI. All text in them is invented.

## Reporting a grounding rate

State six things, or the number is not comparable to anyone else's:

1. the rate (the share of claims the policy accepts),
2. the `Policy.fingerprint` it was computed under,
3. the tier it was cut at,
4. the `exact` floor,
5. the gtrex version,
6. the version of Python's Unicode database.

`Manifest.headline()` returns the first four as one line, plus the contiguous
rate through the accepted tier, which differs from the accepted rate only
when stitched quotations are accepted. The run manifest records all six. On
the eight claims of `examples/quickstart.py`, gtrex 1.4.9 prints this
headline on one line (wrapped here):

```
37.50% of 8 claims accepted as grounded under policy 6a312811a7507994
(contiguous, grounded through tier 'case': 37.50%; strict/exact floor: 12.50%)
```

The fingerprint is that of the quickstart's policy: `DEFAULT` with the repair
threshold set to 0.65.

The fingerprint is a digest of the configuration and not of the code, which
is why the two versions belong next to it. For a run without claims the
headline reads `0.00% of 0 claims`. That is an empty run, not a measured
rate.
