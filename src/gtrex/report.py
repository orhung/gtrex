"""Corpus-level reporting and the run manifest.

A single grounding rate is not a reportable quantity.  What is reportable is
the *ladder profile*: how many claims are verbatim, how many need whitespace
normalization, how many need typography folding, how many appear only under a
tier that is known to collide, and how many are not there at all.  The profile
makes the cost of each assumption visible, and makes two reports comparable
even when they chose different policies.

Two statistics come out of it, and they are labelled apart:

* the **policy acceptance rate** -- the share of claims whose certificate is
  ``grounded`` under the policy.  This is the headline, and it equals the mean
  of the individual verdicts, stitched acceptances included;
* the **contiguous ladder rates** -- the share contained as one run at or
  below each tier (:meth:`LadderProfile.rate_at`).  A stitched claim has no
  tier, so these never count it, even when the policy accepts it.

:class:`Manifest` is the object that should be written next to any released
extraction: the policy, its identities, the ladder with each tier's soundness
rationale, the calibration and its guarantee, and the profile.  Every part of
a manifest must have been produced under the manifest's own policy; mixing is
refused rather than silently reported under one fingerprint.
"""

from __future__ import annotations

import json
import platform
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from . import __version__
from .conformal import Calibration
from .policy import VERIFIER_REVISION, Policy
from .repair import Repair
from .verify import Certificate

MANIFEST_SCHEMA = "gtrex/manifest/1"


def _claim_identity(current: str | None, incoming: str, what: str) -> str:
    if current is not None and incoming != current:
        raise ValueError(
            "{} mixes policies: it holds results under policy {} and was given one "
            "under {}. Profile each policy separately.".format(what, current, incoming)
        )
    return incoming


@dataclass
class LadderProfile:
    """Counts of claims by the tightest tier that contains them.

    The profile records the policy fingerprint of the first certificate it is
    given and refuses certificates from any other policy.
    """

    tiers: list[str]
    counts: dict[str, int] = field(default_factory=dict)
    total: int = 0
    accepted: int = 0
    policy_fingerprint: str | None = None

    def add(self, certificate: Certificate) -> None:
        self.policy_fingerprint = _claim_identity(
            self.policy_fingerprint, certificate.policy_fingerprint, "this profile"
        )
        key = certificate.tier if certificate.tier else certificate.verdict
        self.counts[key] = self.counts.get(key, 0) + 1
        self.total += 1
        if certificate.grounded:
            self.accepted += 1

    def merge(self, other: "LadderProfile") -> None:
        """Add another profile's counts, if it was made under the same policy."""
        if other.total == 0:
            return
        if list(other.tiers) != list(self.tiers):
            raise ValueError("cannot merge profiles over different ladders")
        if other.policy_fingerprint is None:
            raise ValueError("cannot merge a non-empty profile that records no policy")
        self.policy_fingerprint = _claim_identity(
            self.policy_fingerprint, other.policy_fingerprint, "this profile"
        )
        for key, count in other.counts.items():
            self.counts[key] = self.counts.get(key, 0) + count
        self.total += other.total
        self.accepted += other.accepted

    @property
    def accepted_rate(self) -> float:
        """Policy acceptance rate: the mean of the certificates' ``grounded``."""
        return self.accepted / self.total if self.total else 0.0

    def cumulative(self) -> list[tuple[str, int, int, float]]:
        """``(tier, at_tier, cumulative, cumulative_share)`` per rung."""
        rows: list[tuple[str, int, int, float]] = []
        running = 0
        for tier in self.tiers:
            at_tier = self.counts.get(tier, 0)
            running += at_tier
            share = running / self.total if self.total else 0.0
            rows.append((tier, at_tier, running, share))
        return rows

    def rate_at(self, tier: str) -> float:
        """Contiguous ladder rate: the share contained as one run through ``tier``.

        Not the policy acceptance rate when stitched claims are accepted
        (``require_contiguous=False``); see :attr:`accepted_rate`.
        """
        running = 0
        for name in self.tiers:
            running += self.counts.get(name, 0)
            if name == tier:
                break
        return running / self.total if self.total else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy_fingerprint": self.policy_fingerprint,
            "total": self.total,
            "accepted": self.accepted,
            "accepted_rate": self.accepted_rate,
            "by_tier": dict(self.counts),
            "cumulative": [
                {"tier": tier, "at_tier": at, "cumulative": cum, "share": share}
                for tier, at, cum, share in self.cumulative()
            ],
            "unlocated": self.counts.get("unlocated", 0),
            "stitched": self.counts.get("stitched", 0),
            "degenerate": self.counts.get("degenerate", 0),
        }

    def table(self) -> str:
        """The profile as a plain-text table."""
        width = max((len(t) for t in self.tiers), default=8)
        width = max(width, len("degenerate"))
        lines = [
            "{:<{w}}  {:>9}  {:>11}  {:>8}".format(
                "tier", "at tier", "cumulative", "share", w=width
            ),
            "-" * (width + 34),
        ]
        for tier, at_tier, cumulative, share in self.cumulative():
            lines.append(
                "{:<{w}}  {:>9,}  {:>11,}  {:>7.2%}".format(
                    tier, at_tier, cumulative, share, w=width
                )
            )
        for key in ("stitched", "unlocated", "degenerate"):
            if self.counts.get(key):
                lines.append(
                    "{:<{w}}  {:>9,}  {:>11}  {:>7.2%}".format(
                        key,
                        self.counts[key],
                        "-",
                        self.counts[key] / self.total if self.total else 0.0,
                        w=width,
                    )
                )
        lines.append(
            "accepted by the policy: {:,} of {:,} ({:.2%})".format(
                self.accepted, self.total, self.accepted_rate
            )
        )
        return "\n".join(lines)


@dataclass
class RepairSummary:
    """What the cascade did, by stage.

    ``retained`` counts records that keep a text (``Repair.accepted``);
    ``grounded`` counts those whose text is itself grounded.  An annotation is
    retained and not grounded.
    """

    actions: dict[str, int] = field(default_factory=dict)
    stages: dict[str, int] = field(default_factory=dict)
    total: int = 0
    changed: int = 0
    grounded: int = 0
    policy_fingerprint: str | None = None

    def add(self, item: Repair) -> None:
        self.policy_fingerprint = _claim_identity(
            self.policy_fingerprint, item.before.policy_fingerprint, "this repair summary"
        )
        self.actions[item.action] = self.actions.get(item.action, 0) + 1
        self.stages[item.stage] = self.stages.get(item.stage, 0) + 1
        self.total += 1
        if item.changed:
            self.changed += 1
        if item.grounded:
            self.grounded += 1

    @property
    def retained(self) -> int:
        return self.total - self.actions.get("rejected", 0)

    @property
    def acceptance_rate(self) -> float:
        """Share of records retained (with a text), grounded or not."""
        return self.retained / self.total if self.total else 0.0

    @property
    def grounded_rate(self) -> float:
        """Share of records whose stored text is grounded."""
        return self.grounded / self.total if self.total else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy_fingerprint": self.policy_fingerprint,
            "total": self.total,
            "by_action": dict(self.actions),
            "by_stage": dict(self.stages),
            "changed": self.changed,
            "retained": self.retained,
            "acceptance_rate": self.acceptance_rate,
            "grounded": self.grounded,
            "grounded_rate": self.grounded_rate,
        }


def check_calibration(calibration: Calibration, policy: Policy) -> None:
    """Refuse to report ``calibration`` as the calibration of ``policy``.

    The calibration must be bound to the policy's pre-threshold identity,
    and the policy's threshold must be at least as conservative as the
    calibrated one in the direction the guarantee needs: at or above it for a
    risk bound, at or below it for a coverage bound.
    """
    calibration.check_binding(policy)
    threshold = policy.repair_threshold
    if threshold is None:
        raise ValueError("the policy carries no repair_threshold, so it was not calibrated")
    if calibration.target == "genuine_repair_coverage":
        if threshold > calibration.threshold:
            raise ValueError(
                "policy threshold {!r} is above the coverage-calibrated {!r}; the "
                "coverage guarantee does not hold for it".format(
                    threshold, calibration.threshold
                )
            )
    elif threshold < calibration.threshold:
        raise ValueError(
            "policy threshold {!r} is below the calibrated {!r}; the risk "
            "guarantee does not hold for it".format(threshold, calibration.threshold)
        )


@dataclass
class Manifest:
    """Everything needed to reproduce and audit a grounding claim.

    Construction validates that the profile, the repair summary and the
    calibration were all produced under :attr:`policy`.
    """

    policy: Policy
    profile: LadderProfile
    repairs: RepairSummary | None = None
    calibration: Calibration | None = None
    inputs: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        fingerprint = self.policy.fingerprint
        names = list(self.policy.resolved_ladder().names())
        if list(self.profile.tiers) != names:
            raise ValueError(
                "the profile's tiers {} are not this policy's ladder {}".format(
                    list(self.profile.tiers), names
                )
            )
        for what, recorded in (
            ("profile", self.profile.policy_fingerprint),
            ("repair summary", self.repairs.policy_fingerprint if self.repairs else None),
        ):
            if recorded is not None and recorded != fingerprint:
                raise ValueError(
                    "the {} was made under policy {}, not this manifest's policy {}; "
                    "a manifest reports one policy".format(what, recorded, fingerprint)
                )
        if self.calibration is not None:
            check_calibration(self.calibration, self.policy)

    def as_dict(self) -> dict[str, Any]:
        self.validate()
        ladder = self.policy.resolved_ladder()
        accept_through = ladder.tiers[self.policy.acceptance_index()].name
        document: dict[str, Any] = {
            "schema": MANIFEST_SCHEMA,
            "tool": {
                "name": "gtrex",
                "version": __version__,
                "verifier_revision": VERIFIER_REVISION,
                "python": sys.version.split()[0],
                # Normalization depends on the Unicode database. The same
                # fingerprint under another database is not a claim of
                # identical verdicts.
                "unicode_version": unicodedata.unidata_version,
                "platform": platform.platform(),
            },
            "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "policy": self.policy.as_dict(),
            "policy_fingerprint": self.policy.fingerprint,
            "policy_identities": self.policy.identities(),
            "rates": {
                "policy_accepted_rate": self.profile.accepted_rate,
                "accept_through": accept_through,
                "contiguous_rate_through_accept_tier": self.profile.rate_at(accept_through),
                "exact_floor": self.profile.rate_at(self.profile.tiers[0]),
            },
            "profile": self.profile.as_dict(),
            "inputs": self.inputs,
        }
        if self.repairs is not None:
            document["repairs"] = self.repairs.as_dict()
        if self.calibration is not None:
            document["calibration"] = self.calibration.as_dict()
        return document

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.as_dict(), indent=indent, sort_keys=True, allow_nan=False)

    def headline(self) -> str:
        """The one-line claim, stated so that it cannot be quoted out of context."""
        accepted = self.policy.resolved_ladder().tiers[
            self.policy.acceptance_index()
        ].name
        return (
            "{:.2%} of {:,} claims accepted as grounded under policy {} "
            "(contiguous, grounded through tier '{}': {:.2%}; strict/exact floor: "
            "{:.2%})".format(
                self.profile.accepted_rate,
                self.profile.total,
                self.policy.fingerprint,
                accepted,
                self.profile.rate_at(accepted),
                self.profile.rate_at(self.profile.tiers[0]),
            )
        )


def profile_certificates(
    certificates: Iterable[Certificate], policy: Policy
) -> LadderProfile:
    """Profile certificates that were all made under ``policy``.

    :raises ValueError: if any certificate carries another policy's
        fingerprint.
    """
    profile = LadderProfile(
        tiers=list(policy.resolved_ladder().names()), policy_fingerprint=policy.fingerprint
    )
    for certificate in certificates:
        profile.add(certificate)
    return profile


def summarize_repairs(
    repairs: Iterable[Repair], policy: Policy | None = None
) -> RepairSummary:
    """Summarize repairs made under one policy (``policy``, if given)."""
    summary = RepairSummary(policy_fingerprint=policy.fingerprint if policy else None)
    for item in repairs:
        summary.add(item)
    return summary


def sensitivity(
    claims_by_source: Sequence[tuple[str, Sequence[str]]],
    policies: dict[str, Policy],
) -> dict[str, dict[str, Any]]:
    """Run the same corpus under several policies and tabulate the spread.

    Hold the extractions fixed, vary only the verifier, and watch the
    reported grounding rate move.  ``grounded_rate`` is the policy acceptance rate --
    the mean of the individual verdicts -- and ``contiguous_rate`` the share
    contained as one run through the accepted tier.
    """
    from .verify import Verifier

    results: dict[str, dict[str, Any]] = {}
    for name, policy in policies.items():
        profile = LadderProfile(
            tiers=list(policy.resolved_ladder().names()), policy_fingerprint=policy.fingerprint
        )
        for source, claims in claims_by_source:
            verifier = Verifier(source, policy)
            for claim in claims:
                profile.add(verifier.verify(claim))
        accepted_tier = policy.resolved_ladder().tiers[policy.acceptance_index()].name
        results[name] = {
            "fingerprint": policy.fingerprint,
            "accept_through": accepted_tier,
            "grounded_rate": profile.accepted_rate,
            "contiguous_rate": profile.rate_at(accepted_tier),
            "exact_floor": profile.rate_at(profile.tiers[0]),
            "profile": profile.as_dict(),
        }
    return results
