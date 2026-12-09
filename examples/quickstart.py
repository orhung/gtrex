"""A self-contained tour of gtrex. No corpus or model required.

    python examples/quickstart.py

Shows, on one short document:

1. why a grounding rate needs its policy attached;
2. what a certificate carries that a boolean does not;
3. what the repair cascade does to each kind of near-miss;
4. what the numeric and the polarity guard refuse, and why the threshold did
   not refuse it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gtrex import (
    DEFAULT,
    DEFAULT_REPAIR_THRESHOLD,
    PERMISSIVE,
    STRICT,
    Manifest,
    Repairer,
    Verifier,
    profile_certificates,
    sensitivity,
    summarize_repairs,
)

FILING = """Item 1A. Risk Factors

We depend on a limited number of suppliers for key components, and the loss of
any of these suppliers could materially and adversely affect our results of
operations. We believe that we will not be able to compete effectively against
larger competitors without significant additional investment.

Operating loss was ($10.0 million) for the year ended December 31, 2023,
compared with operating income of $4.2 million in the prior year. Our
“Advanced Materials” segment — acquired in 2021 — generated revenue of
&#36;88.5 million, an increase of 12% over the prior year.
"""

CLAIMS = [
    # verbatim
    "We depend on a limited number of suppliers for key components",
    # the model retyped the curly quotes and the dash as ASCII
    'Our "Advanced Materials" segment - acquired in 2021 - generated revenue',
    # the model lowercased everything
    "operating loss was ($10.0 million) for the year ended december 31, 2023",
    # stitched from two genuine clauses
    "We depend on a limited number of suppliers ... an increase of 12% over the prior year",
    # paraphrase, close enough to locate
    "loss of these suppliers could materially affect our results of operations",
    # the figure changed
    "Operating loss was $100 million for the year ended December 31, 2023",
    # a negation went missing
    "We believe that we will be able to compete effectively against larger competitors",
    # nothing like it in the document
    "The Company plans to open twelve new distribution centres in fiscal 2024",
]


def rule(title: str) -> None:
    print("\n" + title)
    print("-" * max(60, len(title)))


def main() -> int:
    rule("1. The same claims, three policies")
    results = sensitivity(
        [(FILING, CLAIMS)],
        {"strict": STRICT, "default": DEFAULT, "permissive": PERMISSIVE},
    )
    print("{:<12} {:<18} {:<12} {:>9}".format("policy", "fingerprint", "accepts", "grounded"))
    for name, payload in results.items():
        print(
            "{:<12} {:<18} {:<12} {:>8.1%}".format(
                name, payload["fingerprint"], payload["accept_through"],
                payload["grounded_rate"],
            )
        )
    rates = [p["grounded_rate"] for p in results.values()]
    print(
        "\n-> {} identical claims; the reported rate moves {:.0f} points on the "
        "verifier alone.".format(len(CLAIMS), 100 * (max(rates) - min(rates)))
    )

    rule("2. What a certificate says that a boolean cannot")
    verifier = Verifier(FILING, DEFAULT)
    for claim in CLAIMS:
        cert = verifier.verify(claim)
        where = (
            "chars {}-{}".format(cert.start, cert.end)
            if cert.start is not None
            else "-"
        )
        print(
            "  {:<11} {:<12} {:<14} {}".format(
                "GROUNDED" if cert.grounded else "no",
                cert.tier or cert.verdict,
                where,
                claim[:44] + ("..." if len(claim) > 44 else ""),
            )
        )

    rule("3. What the cascade does about it")
    # Repairing needs a threshold. This tour uses the uncalibrated default 0.65
    # so the guards have something to catch; calibrate one before real use.
    # The repairs, the profile and the manifest below all use this one policy:
    # a manifest refuses parts produced under any other.
    policy = DEFAULT.with_threshold(DEFAULT_REPAIR_THRESHOLD)
    repairer = Repairer(FILING, policy)
    outcomes = [repairer.repair(claim) for claim in CLAIMS]
    for claim, outcome in zip(CLAIMS, outcomes, strict=True):
        print("\n  claim   {}".format(claim))
        print("  action  {} (at stage '{}')".format(outcome.action, outcome.stage))
        if outcome.accepted:
            changed = " [rewritten to source text]" if outcome.text != claim else ""
            print("  stored  {}{}".format(outcome.text, changed))
        else:
            score = outcome.alignment.score if outcome.alignment else None
            print(
                "  stored  <nothing -- this policy will not vouch for it>"
                + ("  (best span scored {:.2f})".format(score) if score else "")
            )

    rule("4. Why the guards are checks and not thresholds")
    for claim, outcome in zip(CLAIMS[5:7], outcomes[5:7], strict=True):
        span = outcome.alignment.text if outcome.alignment else "-"
        print("\n  claim   {}".format(claim))
        print("  span    {}".format(span))
        print(
            "  score   {:.3f}  -> blocked by {}".format(
                outcome.alignment.score if outcome.alignment else 0.0, outcome.stage
            )
        )
    print(
        "\n-> Both score above the threshold used here. Substituting would store\n"
        "   verbatim source text that contradicts what the model extracted,\n"
        "   and a later check of the quotation would pass, because it verifies."
    )

    rule("5. The manifest that should travel with the data")
    # Profile the claims as the model gave them (each repair's `before`), not
    # the repaired text, which would always look verbatim.
    profile = profile_certificates([outcome.before for outcome in outcomes], policy)
    manifest = Manifest(
        policy=policy,
        profile=profile,
        repairs=summarize_repairs(outcomes, policy),
        inputs={"documents": 1, "claims": len(CLAIMS)},
    )
    print(manifest.headline())
    print()
    print(profile.table())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
