<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://github.com/orhung/gtrex/raw/main/docs/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://github.com/orhung/gtrex/raw/main/docs/assets/banner-light.svg">
    <img alt="gTrex. Short arms, holds only what belongs. A T. rex skeleton stands on a source sentence. One quotation is grounded at offsets 27 to 76. One with a changed number is unlocated." src="https://github.com/orhung/gtrex/raw/main/docs/assets/banner.svg" width="100%">
  </picture>
</p>

# gTrex

*Grounded Text Reconciliation for Extraction. Quotation provenance you can check.*

<p>
  <a href="https://pypi.org/project/gtrex/"><img alt="PyPI version" src="https://img.shields.io/pypi/v/gtrex?label=PyPI&amp;color=ffb53f&amp;labelColor=0d3b47&amp;style=flat-square"></a>
  <a href="https://pypi.org/project/gtrex/"><img alt="Python 3.10 to 3.14" src="https://img.shields.io/pypi/pyversions/gtrex?color=126b5c&amp;labelColor=0d3b47&amp;style=flat-square"></a>
  <a href="https://github.com/orhung/gtrex/blob/main/LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-ff6f59?labelColor=0d3b47&amp;style=flat-square"></a>
</p>

`gtrex` checks whether a quotation that a language model gives as evidence is
in its source text. Each check returns a certificate: the verdict, how much
normalization the match needed, and where the quotation stands in the source.

Start at **[groundedextraction.com](https://groundedextraction.com)**. It explains gTrex step by step
and lets you check a quotation in your browser.

> **Note for humans:** This is 2026+, so odds are your attention span rivals how long a traffic light stays green when you're in a rush. Have your coding agent read this repo for the full details. In short: when you use an LLM to extract information from text, gTrex checks that every cited quotation actually exists in the source and tells you exactly where.

```bash
pip install gtrex    # Python 3.10 to 3.14, no runtime dependencies
```

For coding agents, a skill adds gTrex to an extraction pipeline. Give your
agent this line:

```text
Install the gTrex skill: copy the folder https://github.com/orhung/gtrex/tree/main/skills/gtrex into your skills folder and run `pip install gtrex`. Then use the skill to add gTrex to this project's extraction pipeline.
```

Or install the skill with `npx skills add orhung/gtrex` (needs Node.js). The
[guide](https://github.com/orhung/gtrex/blob/main/docs/guide.md#use-with-coding-agents)
lists other installers.

<!-- example: changed-number -->
```python
from gtrex import Verifier

verifier = Verifier(
    "Risk factors and business.\n"
    "A meteor 12 miles wide would close every location."
)
found = verifier.verify("a meteor 12 miles wide would close every location")
changed = verifier.verify("A meteor 21 miles wide would close every location.")

assert (found.verdict, found.tier) == ("grounded", "case")   # found, ignoring case
assert (found.start, found.end) == (27, 76)                  # where in the source
assert changed.verdict == "unlocated"                        # one figure differs
```

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://github.com/orhung/gtrex/raw/main/docs/assets/levels-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://github.com/orhung/gtrex/raw/main/docs/assets/levels-light.svg">
    <img alt="The five grounding levels. gtrex checks G0, G1 and G2. G3 and G4 are outside the tool." src="https://github.com/orhung/gtrex/raw/main/docs/assets/levels.svg" width="100%">
  </picture>
</p>

The [paper](https://arxiv.org/abs/2612.09958) defines five levels of grounding. Three of them can be checked
deterministically with gTrex. The other two need a reader or a model.

## What is included

- **Containment and location (`verify`, `verify_at`)**: checks quotations across a cumulative normalization ladder (`exact`, `whitespace`, `typography`, `case`, `skeleton`), reports exact source character offsets, and detects ellipsis-stitched fragments.
- **Fingerprinted policies and run manifests**: every run records the 16-character `Policy.fingerprint`, the `gtrex` version, and Python's Unicode version so grounding rates stay comparable.
- **Guarded repair and calibration (`gtrex repair`, `gtrex calibrate`)**: opt-in near-miss alignment behind four guards (including numeric and polarity checks), with risk-controlled threshold calibration.
- **Export audit (`gtrex audit-export`)**: checks exported answer tables for populated fields that are missing evidence.
- **Zero runtime dependencies**: pure Python standard library (3.10 to 3.14), plus a command-line interface (`gtrex`), a coding-agent skill (`skills/gtrex`), and optional W3C PROV-JSON export (`paper/prov_export.py`).

In the paper's Corpus B benchmark (33,372 quotations across ten models), `gtrex` verifies all 33,372 quotations in 5.45 s on one CPU core (~0.16 ms each): 32,251 (96.6%) verify as given, guarded repair substitutes source text for 805 of the remaining 1,121, and 316 (under 1%) are left to go back to a model.

**[groundedextraction.com](https://groundedextraction.com)** ·
**[Guide](https://github.com/orhung/gtrex/blob/main/docs/guide.md)** ·
**[Decisions](https://github.com/orhung/gtrex/blob/main/docs/DECISIONS.md)** ·
**[Changelog](https://github.com/orhung/gtrex/blob/main/CHANGELOG.md)**

## Paper

A. Orhun Gun and P. J. Liang, “gTrex: Making LLM extractions auditable. Compliance-grade provenance with five levels of grounding and guarded repair,” in Proc. IEEE Int. Conf. Big Data (BigData), 2026, to appear.
[arXiv:2612.09958](https://arxiv.org/abs/2612.09958).

To refer to gTrex, please cite the paper.

<details>
<summary>BibTeX</summary>

```bibtex
@inproceedings{gun2026gtrex,
  author        = {Gun, A. Orhun and Liang, Pierre Jinghong},
  title         = {{gTrex}: Making {LLM} Extractions Auditable. Compliance-Grade Provenance with Five Levels of Grounding and Guarded Repair},
  booktitle     = {2026 IEEE International Conference on Big Data (BigData)},
  address       = {Phoenix, AZ, USA},
  year          = {2026},
  eprint        = {2612.09958},
  archivePrefix = {arXiv},
  url           = {https://arxiv.org/abs/2612.09958}
}
```

</details>

## License

MIT; see [LICENSE](https://github.com/orhung/gtrex/blob/main/LICENSE).

<p align="center">
  <img alt="A print of hibiscus flowers, leaves and small T. rex skeletons." src="https://github.com/orhung/gtrex/raw/main/docs/assets/footer.svg" width="100%">
</p>
