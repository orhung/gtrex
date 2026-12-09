"""gtrex -- grounded text extraction: verifiable quotation grounding for LLM pipelines.

For fixed extractions, a measured grounding rate depends on the verification
policy.  This package makes the policy explicit: a declarative normalization
ladder whose tiers each declare whether they are sound, a repair-and-reject
cascade that substitutes the source's own characters rather than trusting the
model's wording, an acceptance threshold you calibrate rather than guess, and
a manifest that records the policy, its fingerprint (a digest of the
configuration and verifier revision) and the package version.

Quick start::

    from gtrex import Policy, Verifier

    verifier = Verifier(source_text, Policy())
    certificate = verifier.verify(model_quote)
    if certificate.grounded:
        print(certificate.tier, certificate.start, certificate.end)

Run ``gtrex explain`` to print every assumption a policy encodes.
"""

__version__ = "1.4.9"

from .align import (
    DEFAULT_POLARITY_TOKENS,
    SCORER_REVISION,
    Alignment,
    AlignmentParams,
    SourceIndex,
    numeric_keys,
    polarity_profile,
    tokenize,
    trim_span,
)
from .conformal import (
    Calibration,
    CalibrationError,
    LabelledRepair,
    calibrate_coverage,
    calibrate_risk,
    evaluate_threshold,
)
from .export_audit import audit_evidence_csv
from .normalize import (
    Ladder,
    NormalizedText,
    Tier,
    Transform,
    default_ladder,
    register_transform,
    strict_ladder,
)
from .policy import (
    DEFAULT,
    DEFAULT_REPAIR_THRESHOLD,
    LEGACY_REPAIR_THRESHOLD,
    PERMISSIVE,
    SCHEMA_VERSION,
    STRICT,
    VERIFIER_REVISION,
    Policy,
)
from .repair import (
    DefaultThresholdWarning,
    Repair,
    Repairer,
    Salvage,
    repair,
    repair_all,
    word_changes,
)
from .report import (
    LadderProfile,
    Manifest,
    RepairSummary,
    check_calibration,
    profile_certificates,
    sensitivity,
    summarize_repairs,
)
from .verify import Certificate, Verifier, ladder_profile, verify, verify_at

__all__ = [
    "__version__",
    # policy
    "Policy", "DEFAULT", "STRICT", "PERMISSIVE",
    "DEFAULT_REPAIR_THRESHOLD", "LEGACY_REPAIR_THRESHOLD",
    "SCHEMA_VERSION", "VERIFIER_REVISION",
    # normalization
    "Ladder", "Tier", "NormalizedText", "Transform", "register_transform",
    "default_ladder", "strict_ladder",
    # verification
    "Verifier", "Certificate", "verify", "verify_at", "ladder_profile",
    "audit_evidence_csv",
    # alignment
    "SourceIndex", "Alignment", "AlignmentParams", "tokenize",
    "numeric_keys", "polarity_profile", "trim_span", "DEFAULT_POLARITY_TOKENS",
    "SCORER_REVISION",
    # repair
    "Repairer", "Repair", "Salvage", "repair", "repair_all", "DefaultThresholdWarning",
    "word_changes",
    # calibration
    "LabelledRepair", "Calibration", "CalibrationError",
    "calibrate_coverage", "calibrate_risk", "evaluate_threshold",
    # reporting
    "LadderProfile", "RepairSummary", "Manifest", "check_calibration",
    "profile_certificates", "summarize_repairs", "sensitivity",
]
