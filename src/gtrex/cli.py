"""Command line interface.

    gtrex explain                     # print the policy and every assumption
    gtrex verify claims.jsonl         # certify claims, emit certificates
    gtrex audit-export answers.csv     # fail when populated answers lost evidence
    gtrex repair claims.jsonl         # run the cascade, emit repaired text
    gtrex sensitivity claims.jsonl    # same claims, several policies
    gtrex calibrate labelled.jsonl    # pick the threshold, state the guarantee

Input is JSON Lines, read as UTF-8.  Each record carries a string ``claim``
and either an inline ``source`` or a ``source_path``; records sharing a source
are grouped so each document is normalized and indexed once.  Any other
fields are passed through to the output untouched and in input order, so the
tool can sit in the middle of an existing pipeline without owning the record
format.  Results are added under one key, ``gtrex``; a record that already has
one is refused unless ``--replace-existing`` is given.

Exit status: 0 on success; 1 when the input is invalid (the message names the
file and line) or when a requested calibration fails; 2 for a usage error.
Machine output goes to stdout only when it is the requested output stream;
diagnostics always go to stderr.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
import unicodedata
import warnings
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from typing import IO, Any, Iterator, Sequence

from . import __version__
from .conformal import (
    RISK_METHOD,
    Calibration,
    CalibrationError,
    LabelledRepair,
    _group_assumptions,
    _required_examples,
    calibrate_coverage,
    calibrate_risk,
    evaluate_threshold,
)
from .export_audit import audit_evidence_csv
from .policy import DEFAULT, DEFAULT_REPAIR_THRESHOLD, PERMISSIVE, STRICT, Policy
from .repair import DefaultThresholdWarning, Repairer, word_changes
from .report import LadderProfile, Manifest, RepairSummary, sensitivity
from .verify import Verifier

BUILTIN_POLICIES = {"default": DEFAULT, "strict": STRICT, "permissive": PERMISSIVE}
#: The one field the tool adds to every output record.
OUTPUT_KEY = "gtrex"
#: Schema of the report ``gtrex calibrate -o`` writes.
CALIBRATION_REPORT_SCHEMA = "gtrex/calibration-report/1"

Record = tuple[int, dict[str, Any]]


def _fail(message: str) -> SystemExit:
    """An expected user error: a message on stderr and exit status 1."""
    return SystemExit(message)


def _lines(path: Path) -> Iterator[tuple[int, str]]:
    """Yield ``(line_number, text)`` of a UTF-8 file, or of stdin for ``-``."""
    if str(path) == "-":
        stream: IO[bytes] = sys.stdin.buffer
    else:
        try:
            stream = path.open("rb")
        except OSError as error:
            raise _fail("{}: cannot read: {}".format(path, error.strerror or error)) from None
    try:
        for number, raw in enumerate(stream, 1):
            try:
                text = raw.decode("utf-8-sig" if number == 1 else "utf-8")
            except UnicodeDecodeError as error:
                raise _fail(
                    "{}:{}: not valid UTF-8 ({}); convert the file first".format(
                        path, number, error.reason
                    )
                ) from None
            yield number, text
    finally:
        if stream is not sys.stdin.buffer:
            stream.close()


def _read_jsonl(path: Path) -> list[Record]:
    records: list[Record] = []
    for number, line in _lines(path):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            raise _fail("{}:{}: invalid JSON: {}".format(path, number, error)) from None
        if not isinstance(record, dict):
            raise _fail("{}:{}: expected a JSON object".format(path, number))
        try:
            json.dumps(record, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            raise _fail(
                "{}:{}: contains an unpaired surrogate escape (such as \\ud800), "
                "which is not text".format(path, number)
            ) from None
        records.append((number, record))
    return records


def _check_claims(path: Path, records: Sequence[Record]) -> None:
    """Every record needs a string claim and exactly one kind of source."""
    for number, record in records:
        where = "{}:{}".format(path, number)
        if "claim" not in record:
            raise _fail("{}: record has no 'claim' field".format(where))
        if not isinstance(record["claim"], str):
            raise _fail(
                "{}: 'claim' must be a string, not {}".format(
                    where, type(record["claim"]).__name__
                )
            )
        if "source" in record and not isinstance(record["source"], str):
            raise _fail("{}: 'source' must be a string".format(where))
        if "source_path" in record and not isinstance(record["source_path"], str):
            raise _fail("{}: 'source_path' must be a string".format(where))
        if "source" in record and "source_path" in record:
            raise _fail(
                "{}: record has both 'source' and 'source_path'; provide exactly one".format(
                    where
                )
            )
        if "source" not in record and "source_path" not in record:
            raise _fail("{}: record has neither 'source' nor 'source_path'".format(where))


def _source_key(record: dict[str, Any], root: Path | None) -> str:
    if "source" in record:
        return "inline:" + hashlib.sha256(record["source"].encode("utf-8")).hexdigest()
    path = Path(record["source_path"])
    if root is not None and not path.is_absolute():
        path = root / path
    return str(path)


def _read_source(record: dict[str, Any], key: str, where: str) -> str:
    """The text of a record's source document.

    Files are decoded as UTF-8 without newline translation, so offsets and the
    source hash describe the file's own characters, CRLF included.
    """
    if "source" in record:
        return record["source"]
    try:
        data = Path(key).read_bytes()
    except OSError as error:
        raise _fail(
            "{}: source_path {}: cannot read: {}".format(where, key, error.strerror or error)
        ) from None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise _fail(
            "{}: source_path {}: not valid UTF-8 ({}); convert the file first".format(
                where, key, error.reason
            )
        ) from None


def _group(path: Path, records: Sequence[Record], root: Path | None):
    """Group record positions by source, so each source is read and indexed once."""
    grouped: "OrderedDict[str, tuple[str, list[int]]]" = OrderedDict()
    for position, (number, record) in enumerate(records):
        key = _source_key(record, root)
        if key not in grouped:
            where = "{}:{}".format(path, number)
            grouped[key] = (_read_source(record, key, where), [])
        grouped[key][1].append(position)
    return grouped


def _check_output_key(
    path: Path, records: Sequence[Record], replace_existing: bool
) -> None:
    if replace_existing:
        return
    for number, record in records:
        if OUTPUT_KEY in record:
            raise _fail(
                "{}:{}: record {} already has a '{}' field; pass --replace-existing to "
                "overwrite it".format(
                    path, number, record.get("id", "#{}".format(number)), OUTPUT_KEY
                )
            )


def _load_policy(args: argparse.Namespace) -> Policy:
    try:
        if getattr(args, "policy_file", None):
            try:
                text = Path(args.policy_file).read_text(encoding="utf-8")
            except OSError as error:
                raise _fail(
                    "{}: cannot read: {}".format(args.policy_file, error.strerror or error)
                ) from None
            except UnicodeDecodeError as error:
                raise _fail(
                    "{}: not valid UTF-8 ({})".format(args.policy_file, error.reason)
                ) from None
            try:
                document = json.loads(text)
            except json.JSONDecodeError as error:
                raise _fail("{}: invalid JSON: {}".format(args.policy_file, error)) from None
            policy = Policy.from_dict(document)
        else:
            policy = BUILTIN_POLICIES[args.policy]
        overrides: dict[str, Any] = {}
        if getattr(args, "accept_through", None):
            overrides["accept_through"] = args.accept_through
        if getattr(args, "threshold", None) is not None:
            overrides["repair_threshold"] = args.threshold
        if getattr(args, "marker_pattern", None):
            overrides["marker_pattern"] = args.marker_pattern
        if getattr(args, "ellipsis", None):
            overrides["ellipsis_policy"] = args.ellipsis
        if getattr(args, "allow_unsound", False):
            overrides["allow_unsound"] = True
        if getattr(args, "repair_mode", None):
            overrides["repair_mode"] = args.repair_mode
        if getattr(args, "salvage", None):
            overrides["salvage_policy"] = args.salvage
        if overrides:
            policy = replace(policy, **overrides)
    except (ValueError, TypeError) as error:
        source = getattr(args, "policy_file", None) or "--policy {}".format(args.policy)
        raise _fail("invalid policy ({}): {}".format(source, error)) from None
    return policy


def _write(path: str | None, text: str) -> None:
    """Write machine output, always as UTF-8.

    On stdout the bytes bypass the console encoding: on Windows a redirected
    stdout would otherwise be written in the ANSI code page, which turns a
    curly quote into a byte no UTF-8 reader accepts and cannot encode most
    other characters at all.
    """
    if path in (None, "-"):
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer is None:
            sys.stdout.write(text + "\n")
            return
        sys.stdout.flush()
        buffer.write((text + "\n").encode("utf-8"))
        buffer.flush()
    else:
        try:
            Path(path).write_text(text + "\n", encoding="utf-8")
        except OSError as error:
            raise _fail("{}: cannot write: {}".format(path, error.strerror or error)) from None


def _write_manifest(path: str | None, manifest: Manifest) -> None:
    if path:
        try:
            Path(path).write_text(manifest.to_json(), encoding="utf-8")
        except OSError as error:
            raise _fail("{}: cannot write: {}".format(path, error.strerror or error)) from None


def _report_stream(output: str | None) -> IO[str]:
    """Human-readable text goes to stdout unless stdout carries the JSON."""
    return sys.stderr if output == "-" else sys.stdout


def _round_up(value: float, digits: int) -> float:
    factor = 10**digits
    return math.ceil(value * factor) / factor


def _unit_interval(text: str) -> float:
    """argparse type: a finite number in [0, 1]."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("{!r} is not a number".format(text)) from None
    if not (math.isfinite(value) and 0.0 <= value <= 1.0):
        raise argparse.ArgumentTypeError("{} is not in [0, 1]".format(text))
    return value


def _open_unit_interval(text: str) -> float:
    """argparse type: a finite number strictly between 0 and 1."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("{!r} is not a number".format(text)) from None
    if not (math.isfinite(value) and 0.0 < value < 1.0):
        raise argparse.ArgumentTypeError("{} is not strictly between 0 and 1".format(text))
    return value


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


def _describe_step(spec: dict[str, Any]) -> str:
    params = ", ".join("{}={!r}".format(k, v) for k, v in sorted(spec["params"].items()))
    name = "{}/v{}".format(spec["op"], spec["version"])
    return "{}({})".format(name, params) if params else name


def cmd_explain(args: argparse.Namespace) -> int:
    policy = _load_policy(args)
    ladder = policy.resolved_ladder()
    accepted = ladder.tiers[policy.acceptance_index()].name
    print("gtrex {}  policy fingerprint {}".format(__version__, policy.fingerprint))
    print(
        "pre-threshold identity {}  scorer {}  Unicode {}".format(
            policy.pre_threshold_fingerprint,
            policy.scorer_fingerprint,
            unicodedata.unidata_version,
        )
    )
    print()
    print("Normalization ladder (cumulative, tightest first):")
    for spec, tier in zip(ladder.spec(), ladder.tiers, strict=True):
        mark = "sound  " if tier.sound else "UNSOUND"
        flag = " <- accept through here" if tier.name == accepted else ""
        print("  [{}] {}{}".format(mark, tier.name, flag))
        steps = ", ".join(_describe_step(step) for step in spec["steps"]) or "(no transform)"
        print("            steps: {}".format(steps))
        for line in _wrap(tier.rationale, 68):
            print("            {}".format(line))
    print()
    print("Decisions in force:")
    for key, value in sorted(policy.as_dict().items()):
        if key in {"ladder", "schema", "upstream", "migrated_from"}:
            continue
        if key == "polarity_tokens":
            value = "{} watched words{}".format(
                len(value), " (English default)" if policy.polarity_tokens is None else ""
            )
        print("  {:<22} {}".format(key, value))
    if policy.upstream:
        print()
        print("Sealed upstream provenance:")
        for key, value in sorted(policy.as_dict()["upstream"].items()):
            print("  {:<22} {}".format(key, json.dumps(value, ensure_ascii=False)))
    if policy.migrated_from is not None:
        print()
        print("Migrated from: {}".format(json.dumps(policy.as_dict()["migrated_from"])))
    return 0


def _wrap(text: str, width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = "{} {}".format(current, word).strip()
    if current:
        lines.append(current)
    return lines


def _read_claims(args: argparse.Namespace) -> tuple[Path, list[Record]]:
    path = Path(args.input)
    records = _read_jsonl(path)
    _check_claims(path, records)
    return path, records


def cmd_verify(args: argparse.Namespace) -> int:
    policy = _load_policy(args)
    path, records = _read_claims(args)
    _check_output_key(path, records, args.replace_existing)
    grouped = _group(path, records, Path(args.root) if args.root else None)

    profile = LadderProfile(
        tiers=list(policy.resolved_ladder().names()), policy_fingerprint=policy.fingerprint
    )
    outputs: list[str | None] = [None] * len(records)
    for source_text, positions in grouped.values():
        verifier = Verifier(source_text, policy)
        for position in positions:
            number, record = records[position]
            if args.at_offsets:
                if "start" not in record or "end" not in record:
                    raise _fail(
                        "{}:{}: --at-offsets requires start and end".format(path, number)
                    )
                try:
                    certificate = verifier.verify_at(
                        record["claim"], record["start"], record["end"]
                    )
                except (TypeError, ValueError) as error:
                    raise _fail(
                        "{}:{}: invalid source span: {}".format(path, number, error)
                    ) from None
            else:
                certificate = verifier.verify(record["claim"])
            profile.add(certificate)
            payload = dict(record)
            payload.pop("source", None)
            payload[OUTPUT_KEY] = certificate.as_dict()
            outputs[position] = json.dumps(payload, ensure_ascii=False)

    _write(args.output, "\n".join(line for line in outputs if line is not None))
    manifest = Manifest(
        policy=policy,
        profile=profile,
        inputs={"input": str(args.input), "documents": len(grouped), "claims": len(records)},
    )
    _write_manifest(args.manifest, manifest)
    print(manifest.headline(), file=sys.stderr)
    print(file=sys.stderr)
    print(profile.table(), file=sys.stderr)
    return 0


def cmd_audit_export(args: argparse.Namespace) -> int:
    """Fail an export gate when populated answers lack matching evidence."""
    try:
        evidence_map = None
        if args.evidence_map:
            evidence_map = json.loads(Path(args.evidence_map).read_text(encoding="utf-8"))
            if not isinstance(evidence_map, dict):
                raise ValueError("evidence map must be a JSON object")
        report = audit_evidence_csv(
            args.input, answer_prefix=args.answer_prefix,
            evidence_suffix=args.evidence_suffix,
            evidence_map=evidence_map,
        )
    except (OSError, UnicodeError, csv.Error, json.JSONDecodeError, ValueError) as error:
        raise _fail("{}: cannot audit CSV: {}".format(args.input, error)) from None
    _write(args.output, json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["complete"] else 1


def _load_calibration(path_text: str) -> Calibration:
    path = Path(path_text)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise _fail("{}: cannot read: {}".format(path, error.strerror or error)) from None
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _fail("{}: not a JSON calibration: {}".format(path, error)) from None
    if not isinstance(document, dict):
        raise _fail("{}: expected a JSON object".format(path))
    section: Any = document
    if "risk" in document or document.get("schema") == CALIBRATION_REPORT_SCHEMA:
        section = document.get("risk")
        if section is None:
            raise _fail(
                "{}: the report has no risk calibration (it failed or was not "
                "requested); nothing to deploy".format(path)
            )
    try:
        calibration = Calibration.from_dict(section)
    except (KeyError, TypeError, ValueError) as error:
        raise _fail("{}: not a usable calibration: {}".format(path, error)) from None
    if calibration.method != RISK_METHOD:
        raise _fail(
            "{}: a {} calibration bounds recall, not false acceptance; repair needs "
            "a risk calibration ({})".format(path, calibration.method, RISK_METHOD)
        )
    return calibration


def cmd_repair(args: argparse.Namespace) -> int:
    if args.calibration and args.threshold is not None:
        raise _fail("pass --threshold or --calibration, not both")
    policy = _load_policy(args)
    calibration: Calibration | None = None
    # Where the threshold came from, for the manifest: a policy file, the
    # --threshold flag, a calibration, or the uncalibrated default.
    threshold_source = "threshold_flag" if args.threshold is not None else "policy"
    if args.calibration:
        threshold_source = "calibration"
        calibration = _load_calibration(args.calibration)
        replaced = policy.repair_threshold
        try:
            calibration.check_binding(policy)
            policy = policy.with_threshold(calibration.threshold)
        except ValueError as error:
            raise _fail("{}: {}".format(args.calibration, error)) from None
        if replaced is not None and replaced != calibration.threshold:
            print(
                "note: the policy's repair_threshold {!r} is replaced by the "
                "calibrated {!r}".format(replaced, calibration.threshold),
                file=sys.stderr,
            )
        if calibration.guarantee_status != "conditional":
            print(
                "WARNING: calibration {} is {}; its threshold carries no "
                "guarantee.".format(args.calibration, calibration.guarantee_status),
                file=sys.stderr,
            )
    threshold = policy.repair_threshold
    if policy.repair_mode == "off":
        threshold_source = None
    elif threshold is None:
        threshold, threshold_source = DEFAULT_REPAIR_THRESHOLD, "default"
        print(
            "note: no threshold given; repairing at the default {}, which was never "
            "calibrated. Pass --calibration with a `gtrex calibrate` report, or "
            "--threshold.".format(DEFAULT_REPAIR_THRESHOLD),
            file=sys.stderr,
        )
    path, records = _read_claims(args)
    _check_output_key(path, records, args.replace_existing)
    grouped = _group(path, records, Path(args.root) if args.root else None)

    # The profile describes the claims as the model gave them, not as repaired:
    # a substituted claim is the document's own text and would always count as
    # an exact match.
    profile = LadderProfile(
        tiers=list(policy.resolved_ladder().names()), policy_fingerprint=policy.fingerprint
    )
    summary = RepairSummary(policy_fingerprint=policy.fingerprint)
    outputs: list[str | None] = [None] * len(records)
    for source_text, positions in grouped.values():
        with warnings.catch_warnings():
            # Reported once above, not once per document.
            warnings.simplefilter("ignore", DefaultThresholdWarning)
            repairer = Repairer(source_text, policy)
        for position in positions:
            record = records[position][1]
            result = repairer.repair(record["claim"])
            profile.add(result.before)
            summary.add(result)
            if not result.accepted and args.drop_rejected:
                continue
            payload = dict(record)
            payload.pop("source", None)
            payload["claim"] = result.text if result.accepted else record["claim"]
            document = result.as_dict()
            if getattr(args, "changes", False) and result.text is not None and result.changed:
                # Asked for with --changes and computed after the decision: a
                # word-level record of what the stored text gained or lost,
                # as the last key.  Removing it gives the record without the flag.
                document["changes"] = word_changes(result.original, result.text)
            payload[OUTPUT_KEY] = document
            outputs[position] = json.dumps(payload, ensure_ascii=False)

    _write(args.output, "\n".join(line for line in outputs if line is not None))
    try:
        manifest = Manifest(
            policy=policy,
            profile=profile,
            repairs=summary,
            calibration=calibration,
            inputs={
                "input": str(args.input),
                "documents": len(grouped),
                "claims": len(records),
                "calibration": args.calibration,
                "repair_threshold": threshold if policy.repair_mode != "off" else None,
                "repair_threshold_source": threshold_source,
            },
        )
    except ValueError as error:
        raise _fail("cannot write a consistent manifest: {}".format(error)) from None
    _write_manifest(args.manifest, manifest)
    print(manifest.headline(), file=sys.stderr)
    print(
        "cascade: {:,} retained ({:.2%}), {:,} with grounded text, {:,} rewritten "
        "to source text".format(
            summary.retained, summary.acceptance_rate, summary.grounded, summary.changed
        ),
        file=sys.stderr,
    )
    for action, count in sorted(summary.actions.items(), key=lambda kv: -kv[1]):
        print("  {:<14} {:>8,}".format(action, count), file=sys.stderr)
    return 0


def cmd_sensitivity(args: argparse.Namespace) -> int:
    # Without --marker-pattern the three built-in policies are compared as they
    # are.  With it, each is compared with the parser's markers declared, under
    # the identity that policy has with that pattern; the built-ins themselves
    # are never changed.
    policies = BUILTIN_POLICIES
    if getattr(args, "marker_pattern", None):
        try:
            policies = {
                name: replace(policy, marker_pattern=args.marker_pattern)
                for name, policy in BUILTIN_POLICIES.items()
            }
        except (ValueError, TypeError) as error:
            raise _fail("invalid policy (--marker-pattern): {}".format(error)) from None
    path, records = _read_claims(args)
    grouped = _group(path, records, Path(args.root) if args.root else None)
    corpus = [
        (text, [records[position][1]["claim"] for position in positions])
        for text, positions in grouped.values()
    ]

    results = sensitivity(corpus, policies)
    out = _report_stream(args.output)
    print(
        "{:<12} {:<16} {:<14} {:>10} {:>11}".format(
            "policy", "fingerprint", "accept_through", "grounded", "contiguous"
        ),
        file=out,
    )
    print("-" * 68, file=out)
    for name, payload in results.items():
        print(
            "{:<12} {:<16} {:<14} {:>9.2%} {:>10.2%}".format(
                name,
                payload["fingerprint"],
                payload["accept_through"],
                payload["grounded_rate"],
                payload["contiguous_rate"],
            ),
            file=out,
        )
    rates = [payload["grounded_rate"] for payload in results.values()]
    print(file=out)
    print(
        "Same {:,} claims, same sources. The reported grounding rate varies by "
        "{:.1f} percentage points across these three verification policies.".format(
            len(records), 100 * (max(rates) - min(rates))
        ),
        file=out,
    )
    if args.output:
        _write(args.output, json.dumps(results, indent=2, sort_keys=True))
    return 0


def _read_labelled(path: Path) -> list[LabelledRepair]:
    examples: list[LabelledRepair] = []
    for number, record in _read_jsonl(path):
        where = "{}:{}".format(path, number)
        faithful = record.get("faithful")
        if not isinstance(faithful, bool):
            raise _fail(
                "{}: 'faithful' must be JSON true or false, not {!r}".format(where, faithful)
            )
        score = record.get("score")
        if (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not 0.0 <= score <= 1.0
        ):
            raise _fail(
                "{}: 'score' must be a number in [0, 1], not {!r}".format(where, score)
            )
        group = record.get("group")
        if group is not None and not isinstance(group, (str, int)):
            raise _fail("{}: 'group' must be a string or an integer".format(where))
        examples.append(
            LabelledRepair(
                score=float(score),
                faithful=faithful,
                group=None if group is None else str(group),
            )
        )
    return examples


def _risk_failure_notes(
    examples: Sequence[LabelledRepair],
    alpha: float,
    delta: float,
    allow_repeated_groups: bool,
) -> list[str]:
    """What a failed risk calibration lacked, as lines for stderr.

    Two cases.  When groups repeat and were not allowed, the test never ran,
    so only the counts and the number of examples the levels need are given.
    Otherwise the most conservative candidate threshold was tested and failed,
    and the unfaithful examples it accepted are reported as well.
    """
    try:
        needed = "at least {} independent examples".format(_required_examples(alpha, delta))
    except OverflowError:  # a level far below anything a calibration set can meet
        needed = "more independent examples than can be counted"
    requirement = (
        "with no unfaithful example accepted, alpha={} and delta={} need {}, and "
        "more when some accepted examples are unfaithful".format(alpha, delta, needed)
    )
    assumptions, repeated = _group_assumptions(examples, allow_repeated_groups)
    if repeated and not allow_repeated_groups:
        return [
            "  note       the risk test did not run. Examples: {}; distinct groups: {}; "
            "repeated groups: {}; examples without a group: {}.".format(
                len(examples),
                assumptions["distinct_groups"],
                assumptions["repeated_groups"],
                assumptions["examples_without_group"],
            ),
            "  note       {}.".format(requirement),
        ]
    # The first candidate `calibrate_risk` tests: 1.0, unless a score reaches it.
    top = max(example.score for example in examples)
    candidate = 1.0 if top < 1.0 else top
    violations = sum(
        1 for example in examples if example.score >= candidate and not example.faithful
    )
    return [
        "  note       {}. This run has n={}.".format(requirement, len(examples)),
        "  note       the most conservative candidate threshold is {!r}; unfaithful "
        "examples it accepted: {}.".format(candidate, violations),
    ]


def cmd_calibrate(args: argparse.Namespace) -> int:
    policy = _load_policy(args)
    examples = _read_labelled(Path(args.input))
    if not examples:
        raise _fail("{}: no calibration examples read".format(args.input))
    out = _report_stream(args.output)

    faithful = [e.score for e in examples if e.faithful]
    requested = ["risk"] if args.method in ("risk", "both") else []
    if args.method == "coverage" or (args.method == "both" and faithful):
        requested.append("coverage")
    report: dict[str, Any] = {
        "schema": CALIBRATION_REPORT_SCHEMA,
        "gtrex_version": __version__,
        "n": len(examples),
        "n_faithful": len(faithful),
        "requested": requested,
        "status": {},
        "errors": {},
        "bound_to": policy.identities(),
    }

    if "risk" in requested:
        try:
            risk = calibrate_risk(
                examples,
                alpha=args.alpha,
                delta=args.delta,
                allow_repeated_groups=args.allow_repeated_groups,
                policy=policy,
            )
        except CalibrationError as error:
            report["status"]["risk"] = "failed"
            report["errors"]["risk"] = str(error)
            print("Risk calibration failed: {}".format(error), file=sys.stderr)
            for line in _risk_failure_notes(
                examples, args.alpha, args.delta, args.allow_repeated_groups
            ):
                print(line, file=sys.stderr)
        else:
            report["status"]["risk"] = "ok"
            report["risk"] = risk.as_dict()
            print("Risk-controlled threshold (Learn-then-Test)", file=out)
            print("  threshold  {!r}".format(risk.threshold), file=out)
            print(
                "             use it at full precision; if you must round, round up "
                "({})".format(_round_up(risk.threshold, 4)),
                file=out,
            )
            print("  guarantee  {}".format(risk.guarantee), file=out)
            print("  status     {}".format(risk.guarantee_status), file=out)
            if args.allow_repeated_groups and risk.guarantee_status != "conditional":
                print(
                    "  WARNING    repeated groups were allowed, so the examples are not "
                    "independent and the guarantee above does not hold.",
                    file=sys.stderr,
                )
            for note in risk.notes:
                print("  note       {}".format(note), file=out)
            for key, value in sorted(risk.empirical.items()):
                print("    {:<32} {:.4f}".format(key, value), file=out)

    if "coverage" in requested:
        try:
            if not faithful:
                raise CalibrationError("no faithful examples to calibrate coverage on")
            coverage = calibrate_coverage(faithful, alpha=args.coverage_alpha, policy=policy)
        except CalibrationError as error:
            report["status"]["coverage"] = "failed"
            report["errors"]["coverage"] = str(error)
            print("Coverage calibration failed: {}".format(error), file=sys.stderr)
        else:
            report["status"]["coverage"] = "ok"
            report["coverage"] = coverage.as_dict()
            print(file=out)
            print("Coverage threshold (split conformal)", file=out)
            print("  threshold  {!r}".format(coverage.threshold), file=out)
            print("  guarantee  {}".format(coverage.guarantee), file=out)
            if "risk" in requested and report["status"].get("risk") != "ok":
                print(
                    "  WARNING    the coverage threshold bounds recall on genuine "
                    "repairs only. It is not a risk calibration, and `gtrex repair "
                    "--calibration` refuses this report.",
                    file=sys.stderr,
                )

    if args.compare is not None:
        report["compare"] = evaluate_threshold(examples, args.compare)
        print(file=out)
        print(
            "Hand-picked threshold {:.2f}, measured on the same data:".format(args.compare),
            file=out,
        )
        for key, value in sorted(report["compare"].items()):
            print("  {:<32} {:.4f}".format(key, value), file=out)

    if args.output:
        _write(args.output, json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    failed = [method for method in requested if report["status"].get(method) != "ok"]
    if failed:
        print(
            "gtrex calibrate: {} calibration failed; exit status 1".format(
                " and ".join(failed)
            ),
            file=sys.stderr,
        )
        return 1
    return 0


# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gtrex",
        description="Verifiable quotation grounding for LLM extraction pipelines.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_policy_flags(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--policy", choices=sorted(BUILTIN_POLICIES), default="default",
            help="built-in policy (default: default)",
        )
        sub.add_argument("--policy-file", help="JSON policy, overrides --policy")
        sub.add_argument("--accept-through", help="loosest tier counted as grounded")
        sub.add_argument("--marker-pattern", help="regex for parser layout markers")
        sub.add_argument(
            "--ellipsis", choices=["reject", "fragments", "ignore"],
            help="how verification treats quotations containing an ellipsis",
        )
        sub.add_argument(
            "--allow-unsound", action="store_true",
            help="count tiers that are known to collide as grounded",
        )

    def add_repair_flags(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--repair-mode", choices=["off", "substitute", "annotate"],
            help="off verifies only; substitute stores source text; annotate keeps "
            "the model's text and attaches the located span",
        )
        sub.add_argument(
            "--salvage", choices=["off", "longest_grounded"],
            help="keep the longest verified fragment of a spliced quotation "
            "(default off; not calibrated by the threshold)",
        )

    def add_io_flags(sub: argparse.ArgumentParser, output_help: str) -> None:
        sub.add_argument("input", help="JSONL of claims ('-' for stdin)")
        sub.add_argument("-o", "--output", help=output_help)
        sub.add_argument("--root", help="base directory for relative source_path")
        sub.add_argument("--manifest", help="write the run manifest here")
        sub.add_argument(
            "--replace-existing", action="store_true",
            help="overwrite a '{}' field already present in an input record".format(
                OUTPUT_KEY
            ),
        )

    explain = subparsers.add_parser("explain", help="print the policy and its assumptions")
    add_policy_flags(explain)
    add_repair_flags(explain)
    explain.set_defaults(func=cmd_explain)

    verify_parser = subparsers.add_parser("verify", help="certify claims against sources")
    add_io_flags(verify_parser, "JSONL of certified records (default: stdout)")
    verify_parser.add_argument(
        "--at-offsets", action="store_true",
        help="require start/end in every record and certify only that original-source span",
    )
    add_policy_flags(verify_parser)
    verify_parser.set_defaults(func=cmd_verify)

    export_audit = subparsers.add_parser(
        "audit-export", help="check that a CSV retained evidence for populated answers"
    )
    export_audit.add_argument("input", help="UTF-8 CSV export")
    export_audit.add_argument("-o", "--output", help="JSON report (default: stdout)")
    export_audit.add_argument(
        "--answer-prefix", default="Q", help="answer column prefix (default: Q)"
    )
    export_audit.add_argument(
        "--evidence-suffix", default="_evidence",
        help="paired evidence column suffix (default: _evidence)",
    )
    export_audit.add_argument(
        "--evidence-map", help="JSON map from answer columns to evidence columns; "
        "overrides the default suffix for grouped question-level evidence",
    )
    export_audit.set_defaults(func=cmd_audit_export)

    repair_parser = subparsers.add_parser("repair", help="run the repair-and-reject cascade")
    add_io_flags(repair_parser, "JSONL of repaired records (default: stdout)")
    repair_parser.add_argument(
        "--threshold", type=_unit_interval,
        help="substitution threshold, accepting score >= threshold (default: the "
        "policy's, else the uncalibrated {})".format(DEFAULT_REPAIR_THRESHOLD),
    )
    repair_parser.add_argument(
        "--calibration",
        help="a `gtrex calibrate` report (or its risk calibration); its threshold is "
        "used, after checking it was calibrated for this policy's scorer",
    )
    repair_parser.add_argument(
        "--drop-rejected", action="store_true", help="omit rejected claims from output"
    )
    repair_parser.add_argument(
        "--changes", action="store_true",
        help="add a 'changes' object to every rewritten record: the words the stored "
        "text gained, lost or replaced against the claim as given. It orders a review "
        "and certifies nothing",
    )
    # Before --changes existed, `--c` was the one-letter short form argparse
    # accepted for --calibration.  Two options now start with it, so it is kept
    # as an unlisted spelling and a command written for 1.1.0 still parses.
    repair_parser.add_argument("--c", dest="calibration", help=argparse.SUPPRESS)
    add_policy_flags(repair_parser)
    add_repair_flags(repair_parser)
    repair_parser.set_defaults(func=cmd_repair)

    sens = subparsers.add_parser(
        "sensitivity", help="same claims under several policies"
    )
    sens.add_argument("input", help="JSONL of claims ('-' for stdin)")
    sens.add_argument("-o", "--output", help="write the comparison as JSON ('-' for stdout)")
    sens.add_argument("--root", help="base directory for relative source_path")
    sens.add_argument(
        "--marker-pattern", metavar="REGEX",
        help="regex for parser layout markers, applied to all three built-in policies",
    )
    sens.set_defaults(func=cmd_sensitivity)

    cal = subparsers.add_parser(
        "calibrate",
        help="calibrate the substitution threshold",
        description="Calibrate the substitution threshold from labelled repairs. The "
        "result is bound to the policy selected with --policy/--policy-file, whose "
        "scorer must be the one that produced the scores.",
    )
    cal.add_argument(
        "input", help="JSONL of {score, faithful, group?} ('-' for stdin)"
    )
    cal.add_argument(
        "-o", "--output", help="write the calibration report as JSON ('-' for stdout)"
    )
    cal.add_argument(
        "--method", choices=["both", "risk", "coverage"], default="both",
        help="which calibrations to run; 'both' runs coverage only when faithful "
        "examples exist (default: both). Exit status 1 if a requested one fails.",
    )
    cal.add_argument(
        "--alpha", type=_open_unit_interval, default=0.05,
        help="risk level: bound on P(accepted and unfaithful) (default 0.05)",
    )
    cal.add_argument(
        "--delta", type=_open_unit_interval, default=0.05,
        help="failure probability of the guarantee over the calibration draw; the "
        "confidence is 1 - delta (default 0.05)",
    )
    cal.add_argument(
        "--coverage-alpha", type=_open_unit_interval, default=0.10,
        help="miss rate on genuine repairs (default 0.10)",
    )
    cal.add_argument(
        "--compare", type=_unit_interval, default=None,
        help="also report what a hand-picked threshold does on this data",
    )
    cal.add_argument(
        "--allow-repeated-groups", action="store_true",
        help="accept several examples per group (the result is then recorded as "
        "uncertified)",
    )
    add_policy_flags(cal)
    add_repair_flags(cal)
    cal.set_defaults(func=cmd_calibrate)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    # Human-readable text (rationales, provenance, file names) must not crash
    # on a console that cannot encode it; machine output is written as UTF-8
    # bytes by _write and is unaffected.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
