"""Distribution-free calibration of the substitution threshold.

The cascade's one free parameter is the similarity above which a near-miss is
repaired by substituting the located source span.  A hand-picked value such
as 0.65 is not wrong, but it does not answer the only question that matters:
*what does choosing it buy you?*

This module answers that question two ways, because there are two different
guarantees and conflating them is the usual mistake.  Both use one acceptance
rule, the one the cascade applies: a repair is accepted when
``score >= threshold``.

**Coverage** (:func:`calibrate_coverage`) -- split conformal prediction.  Given
similarity scores for repairs known to be faithful, pick the threshold that
accepts at least a ``1 - alpha`` fraction of *genuine* repairs.  This protects
recall: it bounds how much real evidence the threshold throws away.

**Risk** (:func:`calibrate_risk`) -- Learn-then-Test.  Given labelled repairs,
pick the least conservative candidate threshold for which the *joint* risk

    R(tau) = P(score >= tau AND the repair is unfaithful)

is at most ``alpha``, with failure probability at most ``delta`` over the
calibration draw.  It is not ``P(unfaithful | accepted)``: that conditional
rate is reported as a point estimate, without a guarantee.

Scope.  Both guarantees are about one stage -- the alignment-score filter --
and one population: claims like the calibration claims that reach that stage.
They say nothing about claims accepted at verification (normalization tiers)
or by fragment salvage.  The guards only ever reject, so they cannot raise the
joint risk on that population, but they can lower the acceptance rate that a
coverage guarantee describes.

Assumptions.  Coverage needs the faithful scores to be exchangeable with
deployment; the risk bound needs the calibration examples to be *independent*
draws from the deployment distribution.  Several perturbations of one
quotation, or many quotations from one document, are not independent -- pass
a ``group`` (document id) and use at most one example per group.  Unique group
ids do not prove independence; they only rule out one known violation.  A
synthetic perturbation benchmark supports claims about that benchmark, not
about the repairs a model actually needs.  Both procedures fail loudly when
the calibration set cannot support the requested guarantee, rather than
returning a threshold that looks calibrated and is not.

Why a data-dependent candidate set is valid for the risk bound.  The loss is
monotone: raising the threshold can only remove accepted examples, so the
violation count ``V(tau)`` and hence the binomial p-value ``p(tau)`` are
non-increasing in ``tau``, and ``R(tau)`` is non-increasing too.  Let ``t*``
be any fixed threshold with ``R(t*) > alpha``.  If the procedure returns some
``tau <= t*`` it has observed ``p(tau) <= delta``, and monotonicity gives
``p(t*) <= p(tau) <= delta``.  Every threshold with risk above ``alpha`` lies
at or below the largest such threshold (or a limit of them), so the event
"the returned threshold has risk above alpha" is contained in the event
``p(t*) <= delta`` for a single fixed ``t*`` -- which has probability at most
``delta`` because the exact binomial tail is a valid p-value for a fixed
threshold.  The argument does not care how the candidates were chosen, so
testing the observed scores themselves (plus the endpoint 1.0) is valid, and
ties are handled by the same ``>=`` rule used in deployment.
"""

from __future__ import annotations

import hashlib
import json
import math
import numbers
from dataclasses import dataclass, field, fields
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

if TYPE_CHECKING:  # pragma: no cover
    from .policy import Policy

CALIBRATION_SCHEMA = "gtrex/calibration/1"
#: How a calibration converted from a gtrex 0.1.0a1 record is labelled, so
#: that it can be saved and reloaded without ever passing for a current one.
LEGACY_CALIBRATION_SCHEMA = "gtrex/calibration/legacy-0.1.0a1"
RISK_METHOD = "learn_then_test_binomial"
#: Revision 2 (gtrex 0.1.0a2): candidates are the observed scores at full
#: precision plus 1.0, tested with the deployment rule ``score >= threshold``.
#: Revision 1 rounded observed scores to six decimals and added 1e-9, so it
#: never accepted a tied score.
RISK_METHOD_REVISION = 2
COVERAGE_METHOD = "split_conformal_coverage"
COVERAGE_METHOD_REVISION = 1
#: The stage whose acceptance decision a calibrated threshold controls.
CALIBRATED_STAGE = "alignment_score_filter"
_STATUSES = ("conditional", "uncertified")


def _as_float(value: object, what: str) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except OverflowError:
        raise ValueError("{} is too large to be a probability".format(what)) from None


def _check_unit(value: object, what: str) -> float:
    """A finite real number in [0, 1], as a float.  Booleans are refused."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise TypeError("{} must be a number in [0, 1], not {!r}".format(what, value))
    result = _as_float(value, what)
    if not (math.isfinite(result) and 0.0 <= result <= 1.0):
        raise ValueError("{} must be a finite number in [0, 1], not {!r}".format(what, value))
    return result


def _check_level(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise TypeError("{} must be a number in (0, 1), not {!r}".format(what, value))
    result = _as_float(value, what)
    if not (math.isfinite(result) and 0.0 < result < 1.0):
        raise ValueError("{} must be in (0, 1), not {!r}".format(what, value))
    return result


def _data_digest(rows: Iterable[Any]) -> str:
    """SHA-256 of the calibration data, independent of its order."""
    lines = sorted(json.dumps(row, sort_keys=True, allow_nan=False) for row in rows)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _binding(policy: "Policy | None") -> dict[str, Any] | None:
    if policy is None:
        return None
    from . import __version__

    identities = policy.identities()
    return {
        "pre_threshold_fingerprint": identities["pre_threshold_fingerprint"],
        "scorer_fingerprint": identities["scorer_fingerprint"],
        "verifier_revision": identities["verifier_revision"],
        "scorer_revision": identities["scorer_revision"],
        "calibrated_under_policy": identities["fingerprint"],
        "gtrex_version": __version__,
    }


@dataclass(frozen=True)
class LabelledRepair:
    """One calibration example.

    :param score: the blended similarity the aligner assigned, a finite
        number in [0, 1] at full precision.  Booleans and strings are refused.
    :param faithful: whether substituting the located span preserves the
        claim -- i.e. whether the repair was legitimate.  This is the label a
        human (or an adjudicated oracle) supplies; it is *not* the same as
        "the quote matched", which is what the aligner already measured.
    :param group: the unit of independent sampling, usually the source
        document's id.  Examples sharing a group are not independent.
    """

    score: float
    faithful: bool
    group: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.faithful, bool):
            raise TypeError("faithful must be a bool, not {!r}".format(self.faithful))
        object.__setattr__(self, "score", _check_unit(self.score, "score"))
        if self.group is not None and not isinstance(self.group, str):
            raise TypeError("group must be a string or None, not {!r}".format(self.group))


@dataclass(frozen=True)
class Calibration:
    """A calibrated threshold together with the guarantee it carries.

    :param threshold: accept when ``score >= threshold``; full precision.
    :param target: what is controlled -- ``joint_false_acceptance`` for risk,
        ``genuine_repair_coverage`` for coverage.
    :param stage: the stage and population the guarantee is about.
    :param guarantee_status: ``conditional`` -- the test passed and holds if
        the stated assumptions hold, which the tool cannot check -- or
        ``uncertified``, when an assumption was knowingly bypassed or the
        record predates this schema.
    :param assumptions: what was assumed and what was checked.
    :param binding: the policy identities the scores came from, or ``None``
        for an unbound calibration.  Only a bound calibration can be used by
        ``gtrex repair --calibration`` or placed in a :class:`~gtrex.Manifest`.
    :param data_sha256: digest of the calibration data (order-independent).
    """

    threshold: float
    method: str
    alpha: float
    delta: float | None
    n: int
    guarantee: str
    empirical: Mapping[str, float]
    target: str = ""
    stage: str = CALIBRATED_STAGE
    guarantee_status: str = "conditional"
    assumptions: Mapping[str, Any] = field(default_factory=dict)
    binding: Mapping[str, Any] | None = None
    data_sha256: str | None = None
    method_revision: int | None = None
    notes: tuple[str, ...] = ()
    schema: str = CALIBRATION_SCHEMA

    def __post_init__(self) -> None:
        object.__setattr__(self, "threshold", _check_unit(self.threshold, "threshold"))
        object.__setattr__(self, "alpha", _check_level(self.alpha, "alpha"))
        if self.delta is not None:
            object.__setattr__(self, "delta", _check_level(self.delta, "delta"))
        if isinstance(self.n, bool) or not isinstance(self.n, int) or self.n < 1:
            raise ValueError("n must be a positive integer, not {!r}".format(self.n))
        for name in ("method", "guarantee", "target", "stage"):
            if not isinstance(getattr(self, name), str):
                raise TypeError("{} must be a string".format(name))
        if self.schema not in (CALIBRATION_SCHEMA, LEGACY_CALIBRATION_SCHEMA):
            raise ValueError("unsupported calibration schema {!r}".format(self.schema))
        if self.guarantee_status not in _STATUSES:
            raise ValueError("guarantee_status must be one of {}".format(_STATUSES))
        if self.schema == LEGACY_CALIBRATION_SCHEMA and (
            self.binding is not None or self.guarantee_status != "uncertified"
        ):
            raise ValueError("a legacy calibration is always unbound and uncertified")
        if self.schema == CALIBRATION_SCHEMA:
            if self.stage != CALIBRATED_STAGE:
                raise ValueError("calibration stage must be {!r}".format(CALIBRATED_STAGE))
            if self.method == RISK_METHOD:
                if (
                    type(self.method_revision) is not int
                    or self.method_revision != RISK_METHOD_REVISION
                ):
                    raise ValueError(
                        "unsupported risk method revision {!r}".format(self.method_revision)
                    )
                if self.target != "joint_false_acceptance":
                    raise ValueError("risk target must be 'joint_false_acceptance'")
                if self.delta is None:
                    raise ValueError("risk calibration requires delta")
            elif self.method == COVERAGE_METHOD:
                if (
                    type(self.method_revision) is not int
                    or self.method_revision != COVERAGE_METHOD_REVISION
                ):
                    raise ValueError(
                        "unsupported coverage method revision {!r}".format(self.method_revision)
                    )
                if self.target != "genuine_repair_coverage":
                    raise ValueError("coverage target must be 'genuine_repair_coverage'")
                if self.delta is not None:
                    raise ValueError("coverage calibration must not specify delta")
            else:
                raise ValueError("unsupported calibration method {!r}".format(self.method))
        for name in ("empirical", "assumptions"):
            if not isinstance(getattr(self, name), Mapping):
                raise TypeError("{} must be a mapping".format(name))
        if self.binding is not None and not isinstance(self.binding, Mapping):
            raise TypeError("binding must be a mapping or None")
        if isinstance(self.notes, str) or not all(isinstance(n, str) for n in self.notes):
            raise TypeError("notes must be a sequence of strings")
        object.__setattr__(self, "empirical", MappingProxyType(dict(self.empirical)))
        object.__setattr__(self, "assumptions", MappingProxyType(dict(self.assumptions)))
        if self.binding is not None:
            object.__setattr__(self, "binding", MappingProxyType(dict(self.binding)))
        object.__setattr__(self, "notes", tuple(self.notes))

    def __reduce__(self) -> tuple[Any, ...]:
        # Read-only mappings cannot be pickled as they stand; rebuild them.
        values = {f.name: getattr(self, f.name) for f in fields(self)}
        for name in ("empirical", "assumptions", "binding"):
            if values[name] is not None:
                values[name] = dict(values[name])
        return (_restore_calibration, (values,))

    @property
    def bound(self) -> bool:
        return self.binding is not None

    def as_dict(self) -> dict[str, Any]:
        # Full precision throughout: rounding a certified threshold down
        # admits scores the certificate excluded, and a rounded p-value or
        # rate is a different number from the one the decision used.
        return {
            "schema": self.schema,
            "threshold": self.threshold,
            "acceptance_rule": "score >= threshold",
            "method": self.method,
            "method_revision": self.method_revision,
            "target": self.target,
            "stage": self.stage,
            "alpha": self.alpha,
            "delta": self.delta,
            "n": self.n,
            "guarantee": self.guarantee,
            "guarantee_status": self.guarantee_status,
            "assumptions": dict(self.assumptions),
            "binding": dict(self.binding) if self.binding is not None else None,
            "data_sha256": self.data_sha256,
            "empirical": dict(self.empirical),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> "Calibration":
        """Load a calibration written by :meth:`as_dict`.

        A record from gtrex 0.1.0a1 (no ``schema``) still loads, as an
        unbound, ``uncertified`` calibration: its threshold was chosen by a
        rule that could not accept tied scores, and it names no scorer, so it
        cannot be used for deployment.
        """
        if not isinstance(document, Mapping):
            raise TypeError("a calibration document must be a JSON object")
        schema = document.get("schema")
        try:
            if schema is None:
                return cls(
                    threshold=document["threshold"],
                    method=document["method"],
                    alpha=document["alpha"],
                    delta=document.get("delta"),
                    n=document["n"],
                    guarantee=document.get("guarantee", ""),
                    empirical=document.get("empirical", {}),
                    guarantee_status="uncertified",
                    notes=(
                        "legacy calibration (gtrex 0.1.0a1): unbound to any policy, and "
                        "chosen by a rule that rounded scores and could not accept ties",
                    ),
                    schema=LEGACY_CALIBRATION_SCHEMA,
                )
            if schema not in (CALIBRATION_SCHEMA, LEGACY_CALIBRATION_SCHEMA):
                raise ValueError(
                    "unsupported calibration schema {!r}; this version reads {!r}".format(
                        schema, CALIBRATION_SCHEMA
                    )
                )
            if schema == CALIBRATION_SCHEMA:
                allowed = {
                    "schema", "threshold", "acceptance_rule", "method", "method_revision",
                    "target", "stage", "alpha", "delta", "n", "guarantee",
                    "guarantee_status", "assumptions", "binding", "data_sha256",
                    "empirical", "notes",
                }
                unknown = set(document) - allowed
                if unknown:
                    raise ValueError("unknown calibration fields: {}".format(sorted(unknown)))
                if document.get("acceptance_rule") != "score >= threshold":
                    raise ValueError("unsupported calibration acceptance_rule")
                if "stage" not in document:
                    raise ValueError("calibration is missing the field 'stage'")
            notes = document.get("notes", ())
            if isinstance(notes, str) or not isinstance(notes, (list, tuple)):
                raise TypeError("notes must be a list of strings")
            return cls(
                threshold=document["threshold"],
                method=document["method"],
                alpha=document["alpha"],
                delta=document.get("delta"),
                n=document["n"],
                guarantee=document["guarantee"],
                empirical=document.get("empirical", {}),
                target=document.get("target", ""),
                stage=document.get("stage", CALIBRATED_STAGE),
                guarantee_status=document.get("guarantee_status", "uncertified"),
                assumptions=document.get("assumptions", {}),
                binding=document.get("binding"),
                data_sha256=document.get("data_sha256"),
                method_revision=document.get("method_revision"),
                notes=tuple(notes),
                schema=schema,
            )
        except KeyError as error:
            raise ValueError("calibration is missing the field {}".format(error)) from None

    def check_binding(self, policy: "Policy") -> None:
        """Refuse a calibration made for a different scorer or pipeline.

        :raises ValueError: when the calibration is unbound, or bound to a
            pre-threshold configuration other than ``policy``'s.
        """
        if self.binding is None:
            raise ValueError(
                "this calibration is not bound to a policy (it was made without one, "
                "or by gtrex 0.1.0a1), so nothing says its scores came from this "
                "scorer; recalibrate with a policy (gtrex calibrate --policy ...)"
            )
        expected = policy.pre_threshold_fingerprint
        found = self.binding.get("pre_threshold_fingerprint")
        if found != expected:
            raise ValueError(
                "calibration was made for pre-threshold configuration {} (scorer {}); "
                "this policy's is {} (scorer {}). A threshold calibrated on one "
                "scorer, ladder, guard or salvage setting, or upstream run carries "
                "no guarantee for another".format(
                    found,
                    self.binding.get("scorer_fingerprint"),
                    expected,
                    policy.scorer_fingerprint,
                )
            )
        identities = policy.identities()
        for key in ("scorer_fingerprint", "verifier_revision", "scorer_revision"):
            if self.binding.get(key) != identities[key]:
                raise ValueError(
                    "calibration binding has incompatible {} {!r}; "
                    "this policy uses {!r}".format(
                        key, self.binding.get(key), identities[key]
                    )
                )


def _restore_calibration(values: dict[str, Any]) -> Calibration:
    return Calibration(**values)


class CalibrationError(RuntimeError):
    """Raised when the calibration set cannot support the requested guarantee."""


# --------------------------------------------------------------------------
# coverage: split conformal
# --------------------------------------------------------------------------


def calibrate_coverage(
    faithful_scores: Sequence[float],
    alpha: float = 0.1,
    policy: "Policy | None" = None,
) -> Calibration:
    """Threshold accepting >= ``1 - alpha`` of genuine repairs.

    Standard split conformal on the nonconformity score ``1 - similarity``.
    With ``n`` exchangeable calibration scores the threshold is the
    ``ceil((n + 1)(1 - alpha))``-th smallest score, which gives the finite
    sample guarantee ``P(genuine repair accepted) >= 1 - alpha`` for a new
    exchangeable claim reaching the alignment stage.

    :param policy: the policy whose scorer produced the scores; binds the
        calibration to it.
    :raises TypeError, ValueError: for a score that is not a finite number in
        [0, 1] (booleans and strings included), or a bad ``alpha``.
    :raises CalibrationError: when ``n`` is too small for the requested level,
        i.e. when ``ceil((n + 1)(1 - alpha))`` > n.  The smallest usable ``n``
        is ``ceil(1 / alpha) - 1``.
    """
    alpha = _check_level(alpha, "alpha")
    scores = sorted(_check_unit(s, "score") for s in faithful_scores)
    n = len(scores)
    if n == 0:
        raise CalibrationError("no calibration scores supplied")
    rank = math.ceil((n + 1) * (1.0 - alpha))
    if rank > n:
        raise CalibrationError(
            "n={} is too small for alpha={}: need at least {} faithful "
            "calibration examples".format(n, alpha, math.ceil(1.0 / alpha) - 1)
        )
    # Nonconformity is 1 - score, so the (1-alpha) quantile of nonconformity
    # is the alpha quantile of score, at index n - rank.
    threshold = scores[n - rank]
    accepted = sum(1 for s in scores if s >= threshold)
    return Calibration(
        threshold=threshold,
        method=COVERAGE_METHOD,
        method_revision=COVERAGE_METHOD_REVISION,
        target="genuine_repair_coverage",
        alpha=alpha,
        delta=None,
        n=n,
        guarantee=(
            "P(score >= threshold) >= {:.3f} for a faithful repair exchangeable with "
            "the calibration repairs, at the alignment-score filter. Says nothing about "
            "unfaithful repairs -- pair it with calibrate_risk if precision matters -- "
            "and nothing about repairs the guards block afterwards.".format(1.0 - alpha)
        ),
        guarantee_status="conditional",
        assumptions={"exchangeable_faithful_scores": "assumed, not checked"},
        binding=_binding(policy),
        data_sha256=_data_digest(scores),
        empirical={"acceptance_rate_on_faithful": accepted / n, "accepted": accepted},
    )


# --------------------------------------------------------------------------
# risk: Learn-then-Test
# --------------------------------------------------------------------------


def _log_binom_tail_le(k: int, n: int, p: float) -> float:
    """log P(Bin(n, p) <= k), computed stably in log space."""
    if k < 0:
        return float("-inf")
    if k >= n:
        return 0.0
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return float("-inf")
    log_p, log_q = math.log(p), math.log1p(-p)
    terms: list[float] = []
    for i in range(k + 1):
        terms.append(
            math.lgamma(n + 1)
            - math.lgamma(i + 1)
            - math.lgamma(n - i + 1)
            + i * log_p
            + (n - i) * log_q
        )
    peak = max(terms)
    return peak + math.log(sum(math.exp(t - peak) for t in terms))


def _binomial_p_value(violations: int, n: int, alpha: float) -> float:
    """p-value for H0: risk >= alpha, against the observed violation count.

    Under the null the violation count stochastically dominates
    ``Bin(n, alpha)``, so the left tail is a valid p-value.
    """
    return math.exp(_log_binom_tail_le(violations, n, alpha))


def _required_examples(alpha: float, delta: float) -> int:
    """Smallest ``n`` at which zero violations pass the risk test.

    With no unfaithful example accepted, :func:`calibrate_risk` certifies a
    threshold when ``_binomial_p_value(0, n, alpha) <= delta``, that is when
    ``(1 - alpha) ** n <= delta``.  The closed form
    ``ceil(log(delta) / log(1 - alpha))`` only says where to look.  It is one
    off when the ratio is a whole number and rounding puts it on the wrong
    side, and several off at levels where neighbouring sizes round to the
    same p-value.  So the answer is searched for with the p-value the test
    itself computes, which does not grow with ``n``: step away from the closed
    form, doubling the step, until one size fails and one passes, then halve
    the gap.  Fewer examples can never be enough; more are needed when some
    accepted examples are unfaithful.

    :raises OverflowError: for a level so small that the count is beyond what
        the test can compute.
    """

    def passes(n: int) -> bool:
        return _binomial_p_value(0, n, alpha) <= delta

    high = max(1, math.ceil(math.log(delta) / math.log1p(-alpha)))
    step = 1
    if passes(high):
        low = high - step
        while low >= 1 and passes(low):
            high, step = low, step * 2
            low = high - step
        low = max(low, 0)  # no examples: nothing to certify
    else:
        low, high = high, high + step
        while not passes(high):
            low, step = high, step * 2
            high = low + step
    # `low` fails and `high` passes.
    while high - low > 1:
        middle = (low + high) // 2
        if passes(middle):
            high = middle
        else:
            low = middle
    return high


def _group_assumptions(
    examples: Sequence[LabelledRepair], allow_repeated_groups: bool
) -> tuple[dict[str, Any], dict[str, int]]:
    counts: dict[str, int] = {}
    ungrouped = 0
    for example in examples:
        if example.group is None:
            ungrouped += 1
        else:
            counts[example.group] = counts.get(example.group, 0) + 1
    repeated = {group: count for group, count in counts.items() if count > 1}
    if repeated and allow_repeated_groups:
        check = "bypassed"
    elif not counts:
        check = "not_possible"
    elif ungrouped:
        check = "partial"
    else:
        check = "passed"
    assumptions = {
        "independent_examples": "assumed, not checked",
        "group_check": check,
        "allow_repeated_groups": allow_repeated_groups,
        "repeated_groups_present": bool(repeated),
        "repeated_groups": len(repeated),
        "distinct_groups": len(counts),
        "examples_without_group": ungrouped,
    }
    return assumptions, repeated


def calibrate_risk(
    labelled: Sequence[LabelledRepair],
    alpha: float = 0.05,
    delta: float = 0.05,
    grid: Sequence[float] | None = None,
    allow_repeated_groups: bool = False,
    policy: "Policy | None" = None,
) -> Calibration:
    """Least conservative candidate threshold whose joint risk is <= ``alpha``.

    Implements Learn-then-Test with fixed-sequence testing.  Candidate
    thresholds are tested from most conservative (accept least) to least;
    each is a hypothesis ``H0: R(tau) > alpha`` where

        R(tau) = P(score >= tau AND the repair is unfaithful)

    over claims like the calibration claims that reach the alignment-score
    filter.  Each example contributes one Bernoulli loss.  When the examples
    are independent draws from the deployment distribution, the exact
    binomial tail is a valid p-value; testing stops at the first
    non-rejection, and because the loss is monotone in ``tau`` the returned
    threshold satisfies ``P(R(tau) <= alpha) >= 1 - delta`` over the
    calibration draw (see the module docstring for the argument).

    Candidates.  With ``grid=None`` they are the observed scores, at full
    precision, plus 1.0; with a grid, exactly the grid's values.  The result
    is the least conservative certifiable threshold *among the candidates*.
    It is always a finite number in [0, 1].  It may accept none of the
    calibration examples -- the endpoint 1.0 is certifiable whenever enough
    examples score below it -- and :attr:`Calibration.notes` says so when it
    does.

    Independence is the assumption to check.  Examples that share a source
    document, or that are perturbations of one quotation, are correlated and
    make the binomial p-value too optimistic.  Pass ``group`` on every example
    and this function refuses repeated groups unless
    ``allow_repeated_groups=True`` -- in which case the result is recorded as
    ``uncertified``.

    :param policy: the policy whose scorer produced the scores; binds the
        calibration to its pre-threshold identity so it can be deployed.
    :raises TypeError, ValueError: for malformed levels, examples or grid
        values (non-finite, outside [0, 1], booleans, strings).
    :raises CalibrationError: when no candidate threshold can be certified,
        which means the calibration set is too small or the aligner does not
        separate faithful from unfaithful repairs at this level; or when
        groups repeat and ``allow_repeated_groups`` is false.
    """
    alpha = _check_level(alpha, "alpha")
    delta = _check_level(delta, "delta")
    if not isinstance(allow_repeated_groups, bool):
        raise TypeError("allow_repeated_groups must be a bool")
    examples = list(labelled)
    for example in examples:
        if not isinstance(example, LabelledRepair):
            raise TypeError(
                "calibration examples must be LabelledRepair, not {!r}".format(example)
            )
    n = len(examples)
    if n == 0:
        raise CalibrationError("no labelled calibration examples supplied")
    assumptions, repeated = _group_assumptions(examples, allow_repeated_groups)
    if repeated and not allow_repeated_groups:
        sample = sorted(repeated.items(), key=lambda kv: -kv[1])[:3]
        raise CalibrationError(
            "{} groups contribute more than one example (e.g. {}); the "
            "binomial guarantee needs independent examples. Keep one "
            "example per group, or pass allow_repeated_groups=True and do "
            "not report the guarantee.".format(len(repeated), sample)
        )

    notes: list[str] = []
    if grid is None:
        observed = sorted({e.score for e in examples}, reverse=True)
        candidates = ([1.0] if observed[0] < 1.0 else []) + observed
        notes.append(
            "candidates: the observed scores at full precision, plus 1.0; the "
            "threshold is the least conservative certifiable one among them"
        )
    else:
        values = [_check_unit(g, "grid value") for g in grid]
        if not values:
            raise ValueError("grid must contain at least one threshold")
        candidates = sorted(set(values), reverse=True)
        notes.append(
            "candidates: the {} supplied grid values; the threshold is the least "
            "conservative certifiable one among them".format(len(candidates))
        )

    certified: float | None = None
    certified_stats: dict[str, float] = {}
    for tau in candidates:
        accepted = [e for e in examples if e.score >= tau]
        violations = sum(1 for e in accepted if not e.faithful)
        p_value = _binomial_p_value(violations, n, alpha)
        if p_value > delta:
            break  # fixed-sequence testing: stop at the first failure
        certified = tau
        certified_stats = {
            "accepted": len(accepted),
            "violations": violations,
            "marginal_false_acceptance": violations / n,
            "acceptance_rate": len(accepted) / n,
            "conditional_false_acceptance": (
                violations / len(accepted) if accepted else 0.0
            ),
            "p_value": p_value,
        }

    if certified is None:
        raise CalibrationError(
            "no threshold could be certified at alpha={}, delta={} with n={}. "
            "Either the calibration set is too small (the tightest possible "
            "threshold still cannot reject the null) or the aligner does not "
            "separate faithful from unfaithful repairs at this level.".format(
                alpha, delta, n
            )
        )
    if certified_stats["accepted"] == 0:
        notes.append(
            "the threshold accepts none of the {} calibration examples: it is "
            "certifiable only because accepting nothing carries no risk here, "
            "and it says nothing about how many repairs it will accept".format(n)
        )

    status = "uncertified" if repeated else "conditional"
    if status == "uncertified":
        notes.append(
            "repeated groups were allowed, so the examples are not independent "
            "and the binomial guarantee does not apply"
        )
        guarantee = (
            "NOT CERTIFIED: repeated groups were allowed, so the calibration "
            "examples are not independent and no guarantee is claimed. The "
            "threshold passed the test that would bound P(score >= threshold "
            "AND unfaithful) by {:.3f} with probability >= {:.3f} if they were."
        ).format(alpha, 1.0 - delta)
    else:
        guarantee = (
            "With probability >= {:.3f} over the calibration draw, P(score >= "
            "threshold AND the repair is unfaithful) <= {:.3f} for a claim drawn "
            "like the calibration claims that reaches the alignment-score filter "
            "-- provided the calibration examples are independent draws from the "
            "claims the threshold will be used on. A joint rate, not "
            "P(unfaithful | accepted); claims accepted at verification or by "
            "fragment salvage are not covered."
        ).format(1.0 - delta, alpha)

    return Calibration(
        threshold=certified,
        method=RISK_METHOD,
        method_revision=RISK_METHOD_REVISION,
        target="joint_false_acceptance",
        alpha=alpha,
        delta=delta,
        n=n,
        guarantee=guarantee,
        guarantee_status=status,
        assumptions=assumptions,
        binding=_binding(policy),
        data_sha256=_data_digest([e.score, e.faithful, e.group] for e in examples),
        empirical=certified_stats,
        notes=tuple(notes),
    )


def evaluate_threshold(
    labelled: Sequence[LabelledRepair], threshold: float
) -> dict[str, float]:
    """Empirical behaviour of a threshold, with no guarantee attached.

    Use this to report what a hand-picked threshold -- 0.65, say -- actually
    did on held-out data, next to what a calibrated one would have done.
    """
    threshold = _check_unit(threshold, "threshold")
    examples = list(labelled)
    for example in examples:
        if not isinstance(example, LabelledRepair):
            raise TypeError("examples must be LabelledRepair, not {!r}".format(example))
    n = len(examples)
    if n == 0:
        return {}
    accepted = [e for e in examples if e.score >= threshold]
    rejected = [e for e in examples if e.score < threshold]
    violations = sum(1 for e in accepted if not e.faithful)
    lost = sum(1 for e in rejected if e.faithful)
    faithful_total = sum(1 for e in examples if e.faithful)
    return {
        "threshold": threshold,
        "n": float(n),
        "acceptance_rate": len(accepted) / n,
        "marginal_false_acceptance": violations / n,
        "conditional_false_acceptance": violations / len(accepted) if accepted else 0.0,
        "faithful_recall": (
            (faithful_total - lost) / faithful_total if faithful_total else 0.0
        ),
    }
