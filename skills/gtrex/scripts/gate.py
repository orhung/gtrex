"""Fail a build when too few quotations verify (a gate for tests or CI).

    python gate.py MANIFEST --min-share 0.95 [--expect-policy FINGERPRINT]
                   [--certified FILE] [--expect-scope {document,span}]
                   [--list N]

MANIFEST is the run manifest that ``gtrex verify --manifest`` writes, or that
``gtrex.Manifest(...).to_json()`` writes from Python.  The share that is
gated is ``profile.accepted / profile.total``: the share of claims whose
certificate is grounded under the run's policy.  The manifest's
``rates.policy_accepted_rate`` must equal it, and the counts must be whole
numbers with ``0 <= accepted <= total``; a manifest that breaks this, or a
JSON value such as ``NaN``, cannot be gated.

``--expect-policy`` names the policy fingerprint the run must have, so the
gate cannot pass because somebody switched to a looser policy.  A policy
fingerprint is 16 lowercase hexadecimal characters; a manifest or a
certificate without one cannot be gated.
``--certified`` reads the records that ``gtrex verify -o`` wrote in the same
run.  The gate then counts them again, checks that they match the manifest
and lists the ids of records that did not verify.  A record without an
``id`` is listed by its number in the file, counted from 1 without blank
lines (``#3``).  The file is split into records at line feeds only, as gtrex
writes it, so a quotation that holds a line or paragraph separator stays one
record.
``--expect-scope`` names the scope every certificate must have: ``span`` for
a run of ``gtrex verify --at-offsets`` (each quotation checked at its stored
offsets), ``document`` for a run without it.  The scope is not part of the
policy fingerprint, so ``--expect-policy`` does not notice a run that dropped
``--at-offsets``.  The option needs ``--certified``.

Both files are read as UTF-8; a leading byte order mark is dropped.

The result is one JSON object on standard output, written in ASCII with
escapes, so any console encoding can print it.  Exit status 0 when the
share reaches ``--min-share``, 1 when it does not or when the files disagree,
2 when an input cannot be read, comes from ``gtrex repair``, or the options
are wrong.

Only the standard library is used.  Copy this file into the repository that
runs the pipeline; it does not need gtrex to be installed.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

SCOPES = ("document", "span")

_FINGERPRINT = re.compile(r"[0-9a-f]{16}")


class GateError(Exception):
    """An input that cannot be gated (exit status 2)."""


def _is_fingerprint(value) -> bool:
    return isinstance(value, str) and _FINGERPRINT.fullmatch(value) is not None


def _refuse_constant(name: str) -> float:
    raise ValueError("{} is not a number JSON allows".format(name))


def _load_json(text: str):
    """Strict JSON: NaN and Infinity are refused."""
    return json.loads(text, parse_constant=_refuse_constant)


def _share(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("{!r} is not a number".format(text)) from None
    if not (math.isfinite(value) and 0.0 <= value <= 1.0):
        raise argparse.ArgumentTypeError("{} is not in [0, 1]".format(text))
    return value


def _count(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("{!r} is not an integer".format(text)) from None
    if value < 0:
        raise argparse.ArgumentTypeError("{} is negative".format(text))
    return value


def read_manifest(path: Path) -> dict:
    try:
        document = _load_json(path.read_text(encoding="utf-8-sig"))
    except OSError as error:
        raise GateError("{}: cannot read: {}".format(path, error.strerror or error)) from None
    except (UnicodeDecodeError, ValueError) as error:
        raise GateError("{}: not a JSON manifest: {}".format(path, error)) from None
    if not isinstance(document, dict):
        raise GateError("{}: expected a JSON object".format(path))
    if "repairs" in document:
        raise GateError(
            "{}: this manifest is from `gtrex repair`; gate the manifest of the "
            "`gtrex verify` run instead".format(path)
        )
    try:
        rate = document["rates"]["policy_accepted_rate"]
        total = document["profile"]["total"]
        accepted = document["profile"]["accepted"]
        fingerprint = document["policy_fingerprint"]
    except (KeyError, TypeError):
        raise GateError(
            "{}: not a gtrex run manifest (rates.policy_accepted_rate, profile.total, "
            "profile.accepted and policy_fingerprint are required)".format(path)
        ) from None
    if not isinstance(rate, (int, float)) or isinstance(rate, bool) or not math.isfinite(rate):
        raise GateError("{}: rates.policy_accepted_rate is not a number".format(path))
    for name, value in (("profile.total", total), ("profile.accepted", accepted)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise GateError("{}: {} is not a count".format(path, name))
    if accepted > total:
        raise GateError("{}: profile.accepted ({}) is larger than profile.total ({})".format(
            path, accepted, total))
    if not _is_fingerprint(fingerprint):
        raise GateError(
            "{}: policy_fingerprint is not a policy fingerprint (16 lowercase "
            "hexadecimal characters)".format(path))
    share = accepted / total if total else 0.0
    if not math.isclose(rate, share, rel_tol=0.0, abs_tol=1e-9):
        raise GateError(
            "{}: rates.policy_accepted_rate ({!r}) is not profile.accepted / profile.total "
            "({} / {}); the manifest was changed after the run".format(
                path, rate, accepted, total))
    return {
        "rate": share,
        "total": total,
        "accepted": accepted,
        "fingerprint": fingerprint,
    }


def read_certified(path: Path) -> list[tuple[str, bool, str, object]]:
    """``(record id, grounded, policy fingerprint, scope)`` of each record."""
    try:
        # Line feeds only: str.splitlines would also split at U+2028, U+2029
        # and U+0085, which gtrex writes unescaped inside a JSON string.
        lines = path.read_text(encoding="utf-8-sig").split("\n")
    except OSError as error:
        raise GateError("{}: cannot read: {}".format(path, error.strerror or error)) from None
    except UnicodeDecodeError as error:
        raise GateError("{}: not valid UTF-8: {}".format(path, error)) from None
    records = []
    number = 0  # the record's number: blank lines are not counted
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        number += 1
        where = "{}:{}".format(path, line_number)
        try:
            record = _load_json(line)
        except ValueError as error:
            raise GateError("{}: invalid JSON: {}".format(where, error)) from None
        certificate = record.get("gtrex") if isinstance(record, dict) else None
        if not isinstance(certificate, dict) or "grounded" not in certificate:
            raise GateError("{}: record has no gtrex certificate".format(where))
        if not isinstance(certificate["grounded"], bool):
            raise GateError("{}: 'grounded' is not true or false".format(where))
        if "claim_original" in certificate:
            raise GateError(
                "{}: this is `gtrex repair` output; gate the `gtrex verify` run "
                "instead".format(where)
            )
        if not _is_fingerprint(certificate.get("policy_fingerprint")):
            raise GateError(
                "{}: the certificate has no policy fingerprint (16 lowercase "
                "hexadecimal characters)".format(where))
        identifier = record.get("id")
        records.append((
            str(identifier) if identifier is not None else "#{}".format(number),
            certificate["grounded"],
            certificate["policy_fingerprint"],
            certificate.get("scope"),
        ))
    return records


def gate(args: argparse.Namespace) -> tuple[int, dict]:
    if args.expect_scope and not args.certified:
        raise GateError("--expect-scope needs --certified: the scope is in the certificates")
    manifest = read_manifest(Path(args.manifest))
    problems = []
    if args.expect_policy and manifest["fingerprint"] != args.expect_policy:
        problems.append("the run used policy {}, not the expected {}".format(
            manifest["fingerprint"], args.expect_policy))
    if manifest["total"] == 0:
        problems.append("the run holds no claims")
    result = {
        "passed": False,
        "share": manifest["rate"],
        "min_share": args.min_share,
        "claims": manifest["total"],
        "grounded": manifest["accepted"],
        "policy_fingerprint": manifest["fingerprint"],
    }
    if args.certified:
        records = read_certified(Path(args.certified))
        grounded = sum(1 for _, ok, _, _ in records if ok)
        if len(records) != manifest["total"] or grounded != manifest["accepted"]:
            problems.append(
                "the certified file holds {} records, {} grounded; the manifest counts "
                "{}, {} grounded".format(
                    len(records), grounded, manifest["total"], manifest["accepted"])
            )
        others = sorted({fp for _, _, fp, _ in records if fp != manifest["fingerprint"]})
        if others:
            problems.append("records carry other policy fingerprints: {}".format(
                ", ".join(others)))
        failing = [identifier for identifier, ok, _, _ in records if not ok]
        result["not_grounded"] = len(failing)
        result["not_grounded_ids"] = failing[:args.list]
        if args.expect_scope:
            elsewhere = [identifier for identifier, _, _, scope in records
                         if scope != args.expect_scope]
            result["expected_scope"] = args.expect_scope
            result["other_scope"] = len(elsewhere)
            result["other_scope_ids"] = elsewhere[:args.list]
            if elsewhere:
                problems.append(
                    "{} of {} certificates do not have the scope {}; {}".format(
                        len(elsewhere), len(records), args.expect_scope,
                        "run `gtrex verify` with --at-offsets"
                        if args.expect_scope == "span"
                        else "run `gtrex verify` without --at-offsets"))
    if manifest["rate"] < args.min_share:
        problems.append("share {:.4f} is below the minimum {:.4f}".format(
            manifest["rate"], args.min_share))
    result["problems"] = problems
    result["passed"] = not problems
    return (0 if result["passed"] else 1), result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gate.py",
        description="Fail when the share of quotations that verify, as a gtrex run "
        "manifest records it, is below a minimum.",
    )
    parser.add_argument("manifest", help="run manifest written by `gtrex verify --manifest`")
    parser.add_argument(
        "--min-share", type=_share, required=True,
        help="lowest share of grounded claims that passes, in [0, 1]",
    )
    parser.add_argument(
        "--expect-policy", metavar="FINGERPRINT",
        help="the policy fingerprint the run must have",
    )
    parser.add_argument(
        "--certified", metavar="FILE",
        help="the JSONL that `gtrex verify -o` wrote in the same run; recounted and "
        "checked against the manifest",
    )
    parser.add_argument(
        "--expect-scope", choices=SCOPES,
        help="the scope every certificate must have: span for a run with "
        "`gtrex verify --at-offsets`, document for a run without; needs --certified",
    )
    parser.add_argument(
        "--list", type=_count, default=20, metavar="N",
        help="list at most N ids of records that did not verify, or that have "
        "another scope (default 20)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            # A message may hold a path or an id the console encoding lacks.
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.expect_scope and not args.certified:
        parser.error("--expect-scope needs --certified: the scope is in the certificates")
    try:
        status, result = gate(args)
    except GateError as error:
        print("gate.py: {}".format(error), file=sys.stderr)
        return 2
    sys.stdout.write(json.dumps(result, ensure_ascii=True, indent=2) + "\n")
    if not result["passed"]:
        for problem in result["problems"]:
            print("gate.py: {}".format(problem), file=sys.stderr)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
