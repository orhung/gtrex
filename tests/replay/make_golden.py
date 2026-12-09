"""Write ``tests/fixtures/replay_1_1_0.json`` from the published gtrex 1.1.0 wheel.

The fixture is the expected side of the replay lock.  It is generated once,
from the unmodified 1.1.0 release, and never from the tree being tested::

    pip install --target BASELINE --no-deps gtrex-1.1.0-py3-none-any.whl
    python tests/replay/make_golden.py --baseline BASELINE

``BASELINE`` must lie outside this repository.  The script refuses to write
unless the imported package says ``__version__ == "1.1.0"`` and was imported
from outside the repository.  It then compares every file of the imported
package with the digests of the published wheel's files, which are written
in this script (:data:`WHEEL_FILES`), and calls the baseline ``wheel`` only
when all of them match.  The ``RECORD`` beside an installed package is not
consulted: a package rebuilt from a changed tree carries a ``RECORD`` that
agrees with itself.

:func:`snapshot` is the part the test suite shares: it runs the synthetic
corpus through whichever gtrex is importable and returns the outcomes in the
layout of the fixture, ``section -> group -> key -> record``.  Values that
legitimately differ between releases and interpreters are masked before they
are stored: the package version, the Python, platform and Unicode versions,
and the manifest timestamp.  A ``p_value`` is compared to ten significant
digits, and three failing ``gtrex calibrate`` runs may gain lines on stderr.
:data:`MASKS` lists all of these, and the fixture header repeats the list;
nothing else is masked or tolerated.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import getpass
import hashlib
import io
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import unicodedata
import warnings
from pathlib import Path
from typing import Any, Collection, Sequence

REPLAY_DIR = Path(__file__).resolve().parent
TESTS_DIR = REPLAY_DIR.parent
REPOSITORY = TESTS_DIR.parent
FIXTURE = TESTS_DIR / "fixtures" / "replay_1_1_0.json"
BASELINE_VERSION = "1.1.0"
FORMAT = 1

#: SHA-256 of every file under ``gtrex/`` in the published wheel
#: ``gtrex-1.1.0-py3-none-any.whl``, as its ``RECORD`` lists them (there in
#: base64).  A baseline is called ``wheel`` only when its package holds
#: exactly these files with exactly these bytes.
WHEEL_FILES = {
    "__init__.py": "98f9be82c5b7acbe579ba5247aa72f900a3f1f74df482900434b76d5d4d3f102",
    "align.py": "16e6ab9619580bbb131d818fa70702cddf26c97a54db069f71fcd8a5f337824a",
    "cli.py": "95f36fcae6d434b6ab23e7849ae239af5dfe9c0dce9ffc09c3e81f5bfb77cf6e",
    "conformal.py": "9deed5fd9e0ea6737c22bd9c853f16972fb5ef470c5019db6a4af900a5b16866",
    "export_audit.py": "a9955bc30912bde1e976bb6c310cc3d4b55cb087c5b977e166ef3363a5b4271f",
    "normalize.py": "168333a862f331c20dfcd59accc97230a9b0c390ab7244b72a7ea50bc5011fdd",
    "policy.py": "785f236abd83e4800d57ff1d2a7f1d1583803837a079ea9bb0c0702d27ba897f",
    "py.typed": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "repair.py": "924b9558f15c62ffe7d46adb44a5798602cbf7d7802a87ee2f00eb4e30c27685",
    "report.py": "c8d582c4dd714402b28491ef7f8cd5bc73bb6df64a8d2669ff994ed349facec3",
    "verify.py": "dd4906cdce66f9a568f2840b934273973c19dd8597ccd7ae0f0aa89e2868bda9",
}

#: Sections of a snapshot, in the order they are written.
SECTIONS = (
    "constants", "policies", "repair_runs", "certificates", "verify_at", "repairs",
    "api", "migrations", "calibration", "cli",
)

#: The historical policy files in ``tests/fixtures`` (verifier revisions 1 to 6).
HISTORICAL_POLICIES = (
    "gtrex-0.1.0a1-policy.json",
    "gtrex-0.1.0a2-policy.json",
    "gtrex-0.1.0a3-policy.json",
    "gtrex-0.1.0a4-policy.json",
    "gtrex-0.1.0a5-policy.json",
    "gtrex-0.1.0b4-policy.json",
)

MASKS = (
    "the package version, as <version>: `gtrex --version`, the first line of "
    "`gtrex explain`, tool.version in manifests, gtrex_version in calibrations",
    "the Unicode database version, as <unicode>: `gtrex explain`, "
    "tool.unicode_version in manifests",
    "tool.python and tool.platform in manifests, as <python> and <platform>",
    "generated_utc in manifests, as <generated_utc>",
    "p_value in calibration reports is rounded to ten significant digits (it is "
    "computed with the platform's math library)",
    "stderr of the three failing `gtrex calibrate` runs whose stderr_rule is "
    "lines_kept_in_order: every line the baseline printed must still be there, in "
    "order, and other lines may stand between them; their exit status, stdout and "
    "report are exact",
)

_TEXT_MASKS = (
    (re.compile(r"^gtrex \S+  policy fingerprint", re.M), "gtrex <version>  policy fingerprint"),
    (re.compile(r"Unicode \S+$", re.M), "Unicode <unicode>"),
    (re.compile(r'("gtrex_version": )"[^"]*"'), r'\1"<version>"'),
    (re.compile(r'("version": )"[^"]*"'), r'\1"<version>"'),
    (re.compile(r'("python": )"[^"]*"'), r'\1"<python>"'),
    (re.compile(r'("platform": )"[^"]*"'), r'\1"<platform>"'),
    (re.compile(r'("unicode_version": )"[^"]*"'), r'\1"<unicode>"'),
    (re.compile(r'("generated_utc": )"[^"]*"'), r'\1"<generated_utc>"'),
)
_P_VALUE_RE = re.compile(r'("p_value": )([-+0-9.eE]+)')
#: On a CLI record: a later release may add lines to this run's stderr, but
#: every line 1.1.0 printed must still be there, in order.  Set only on
#: failing `gtrex calibrate` runs, whose diagnostics 1.4.9 extends; their exit
#: status, stdout and report stay exact.  ``compare_versions`` applies it.
STDERR_MAY_GAIN_LINES = "lines_kept_in_order"


def _ensure_importable() -> None:
    """Make ``replay.corpus`` importable when this file runs as a script."""
    tests = str(TESTS_DIR)
    if tests not in sys.path:
        sys.path.insert(0, tests)


def round_p_value(value: float) -> str:
    return "{:.9e}".format(value)


def mask_text(text: str) -> str:
    """Mask the release- and interpreter-dependent parts of CLI text."""
    text = text.replace("\r\n", "\n")
    for pattern, replacement in _TEXT_MASKS:
        text = pattern.sub(replacement, text)
    return _P_VALUE_RE.sub(lambda m: m.group(1) + round_p_value(float(m.group(2))), text)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _jsonl_record(text: str) -> dict[str, Any]:
    """A JSON Lines output as one digest per line, keyed by the record's id.

    The SHA-256 digest of the whole output (line terminators normalized)
    stands for byte equality.  The first sixteen hex digits of each line's
    digest say which record moved; the fields behind each line are stored in
    full in the ``certificates``, ``verify_at`` and ``repairs`` sections.
    """
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    trailing_newline = lines[-1] == ""
    if trailing_newline:
        lines.pop()
    digests: dict[str, str] = {}
    for number, line in enumerate(lines, 1):
        key = "#{}".format(number)
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if isinstance(record, dict) and isinstance(record.get("id"), str):
            key = record["id"]
        if key in digests:
            key = "{}#{}".format(key, number)
        digests[key] = _sha256(line)[:16]
    return {
        "kind": "jsonl",
        "lines": len(lines),
        "trailing_newline": trailing_newline,
        "sha256": _sha256(text),
        "line_sha256": digests,
    }


def _run_cli(
    main: Any,
    argv: Sequence[str],
    files: dict[str, bytes],
    outputs: Sequence[str] = (),
    *,
    version: str | None = None,
    stderr_rule: str = "exact",
) -> dict[str, Any]:
    """Run one CLI command in-process, in an empty folder, with relative paths."""
    out, err = io.StringIO(), io.StringIO()
    produced: dict[str, bytes | None] = {}
    previous = os.getcwd()
    folder = tempfile.mkdtemp(prefix="gtrex-replay-")
    try:
        os.chdir(folder)
        for name, data in files.items():
            Path(name).write_bytes(data)
        message: str | None = None
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    status = main(list(argv))
                except SystemExit as stop:
                    if stop.code is None:
                        status = 0
                    elif isinstance(stop.code, int):
                        status = stop.code
                    else:
                        status, message = 1, str(stop.code)
        for name in outputs:
            path = Path(name)
            produced[name] = path.read_bytes() if path.exists() else None
    finally:
        os.chdir(previous)
        shutil.rmtree(folder, ignore_errors=True)

    stdout = mask_text(out.getvalue())
    if version is not None:
        stdout = stdout.replace(version, "<version>")
    record: dict[str, Any] = {
        "argv": list(argv),
        "status": status,
        "exit_message": message,
        "stdout": stdout,
        "stderr": mask_text(err.getvalue()),
        "stderr_rule": stderr_rule,
        "warnings": [[item.category.__name__, str(item.message)] for item in caught],
    }
    for name, data in produced.items():
        key = "output:" + name
        if data is None:
            record[key] = None
        elif name.endswith(".jsonl"):
            record[key] = _jsonl_record(data.decode("utf-8"))
        else:
            record[key] = mask_text(data.decode("utf-8"))
    record["_raw"] = {
        name: data.decode("utf-8") for name, data in produced.items() if data is not None
    }
    return record


def _jsonl(records: Sequence[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(record) + "\n" for record in records).encode("utf-8")


def _csv(rows: Sequence[Sequence[str]]) -> bytes:
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def _error(error: BaseException) -> dict[str, str]:
    return {"error": "{}: {}".format(type(error).__name__, error)}


def _cli_section(
    corpus: Any, baseline_files: dict[str, str] | None
) -> tuple[dict[str, Any], dict[str, str]]:
    import gtrex
    from gtrex.cli import main

    claims = _jsonl([
        {"id": case["id"], "claim": case["claim"], "source": corpus.SOURCES[case["source"]]}
        for case in corpus.CASES
    ])
    few_ids = (
        "a-exact-1", "a-whitespace-nbsp", "a-typography-curly-quotes", "a-case-1",
        "a-skeleton-1", "b-stitched-in-order", "b-degenerate-empty", "c-inner-gap-filled",
        "h-digit-changed", "h-negation-dropped", "p-drift-batch-no", "p-drift-control",
    )
    by_id = {case["id"]: case for case in corpus.CASES}
    few = _jsonl([
        {
            "id": case_id,
            "claim": by_id[case_id]["claim"],
            "source": corpus.SOURCES[by_id[case_id]["source"]],
        }
        for case_id in few_ids
    ])
    span_records = []
    for case in corpus.SPAN_CASES:
        source = corpus.SOURCES[case["source"]]
        offsets = (case["start"], case["end"])
        if all(type(offset) is int for offset in offsets) and (
            0 <= case["start"] < case["end"] <= len(source)
        ):
            span_records.append({
                "id": case["id"], "claim": case["claim"], "source": source,
                "start": case["start"], "end": case["end"],
            })
    spans = _jsonl(span_records)
    bad_span = _jsonl([{
        "id": "bad", "claim": corpus.BELL, "source": corpus.SOURCES["repeats"],
        "start": 5, "end": 5,
    }])

    def labelled(kind: str) -> bytes:
        return _jsonl(corpus.calibration_examples(kind))

    complete_csv = (
        "id,Q1_value,Q1_value_evidence,Q2_value,Q2_value_evidence\n"
        "r1,nine,The harbour ledger lists nine moorings,two,for two nights\n"
        'r2,three,"sounded three times",,\n'
    ).encode("utf-8")
    missing_csv = (
        "id,Q1_value,Q1_value_evidence,Q2_value,Q2_value_evidence\n"
        "r1,nine,The harbour ledger lists nine moorings,two,N/A\n"
        "r2,three,[],four,\n"
        'r3,,,five,"[""a spare rope""]"\n'
        "r4,six,[the quay] was closed,seven,[null]\n"
        'r5,eight,"{""quote"": """"}",nine,[0]\n'
        "r6,ten,n.a.,eleven,not found\n"
        "r7,,a note without an answer,twelve,-\n"
    ).encode("utf-8")
    no_column_csv = (
        "id,Q1_value,Q2_value,Q2_value_evidence\n"
        "r1,nine,two,for two nights\n"
    ).encode("utf-8")
    grouped_csv = (
        "id,Q1_value,Q1_unit,Q1_quote\n"
        "r1,240,litres,The water butt holds 240 litres\n"
        "r2,15,cm,\n"
    ).encode("utf-8")
    evidence_map = json.dumps({"Q1_value": "Q1_quote", "Q1_unit": "Q1_quote"}).encode("utf-8")
    # One populated answer per row: first every placeholder, then every cell
    # that is evidence although it resembles one.
    placeholders_csv = _csv([
        ["id", "Q1_value", "Q1_value_evidence"],
        *(
            ["r{}".format(number), "nine", cell]
            for number, cell in enumerate(
                (*corpus.EVIDENCE_PLACEHOLDERS, *corpus.EVIDENCE_NOT_PLACEHOLDERS), 1
            )
        ),
    ])
    historical = (TESTS_DIR / "fixtures" / "gtrex-0.1.0a5-policy.json").read_bytes()
    edited_policy = json.loads(gtrex.DEFAULT.to_json())
    edited_policy["fingerprint"] = "0" * 16
    already_certified = _jsonl([
        {"id": "kept", "claim": "nine moorings", "source": corpus.SOURCES["plain"]},
        {
            "id": "again", "claim": "nine moorings", "source": corpus.SOURCES["plain"],
            "gtrex": {"verdict": "grounded"},
        },
    ])

    section: dict[str, Any] = {}

    def run(name: str, argv: Sequence[str], files: dict[str, bytes],
            outputs: Sequence[str] = (), **kwargs: Any) -> dict[str, Any]:
        section[name] = _run_cli(main, argv, files, outputs, **kwargs)
        return section[name]

    io_flags = ["-o", "out.jsonl", "--manifest", "manifest.json"]
    io_files = ("out.jsonl", "manifest.json")

    run("version", ["--version"], {}, version=gtrex.__version__)
    run("explain", ["explain"], {})
    run("explain-strict", ["explain", "--policy", "strict"], {})
    run("explain-permissive", ["explain", "--policy", "permissive"], {})
    run("explain-marked", ["explain", "--marker-pattern", corpus.MARKER_PATTERN], {})
    run(
        "explain-annotate-salvage",
        ["explain", "--repair-mode", "annotate", "--salvage", "longest_grounded"], {},
    )
    run(
        "explain-historical-policy-file", ["explain", "--policy-file", "policy.json"],
        {"policy.json": historical},
    )
    # A policy file of the current revision whose stored fingerprint was edited.
    run(
        "explain-edited-policy-file", ["explain", "--policy-file", "policy.json"],
        {"policy.json": json.dumps(edited_policy).encode("utf-8")},
    )

    run("verify", ["verify", "claims.jsonl", *io_flags], {"claims.jsonl": claims}, io_files)
    run(
        "verify-strict", ["verify", "claims.jsonl", "--policy", "strict", *io_flags],
        {"claims.jsonl": claims}, io_files,
    )
    run(
        "verify-permissive", ["verify", "claims.jsonl", "--policy", "permissive", *io_flags],
        {"claims.jsonl": claims}, io_files,
    )
    run(
        "verify-marked",
        ["verify", "claims.jsonl", "--marker-pattern", corpus.MARKER_PATTERN, *io_flags],
        {"claims.jsonl": claims}, io_files,
    )
    run("verify-to-stdout", ["verify", "few.jsonl"], {"few.jsonl": few})
    run(
        "verify-source-path", ["verify", "paths.jsonl", "--root", "."],
        {
            "paths.jsonl": _jsonl([
                {"id": "one", "claim": "nine moorings on the east quay", "source_path": "plain.txt"},
                {"id": "two", "claim": "NINE MOORINGS", "source_path": "plain.txt"},
            ]),
            "plain.txt": corpus.SOURCES["plain"].encode("utf-8"),
        },
    )
    run(
        "verify-at-offsets", ["verify", "spans.jsonl", "--at-offsets", *io_flags],
        {"spans.jsonl": spans}, io_files,
    )
    run(
        "verify-at-offsets-refused-span", ["verify", "spans.jsonl", "--at-offsets"],
        {"spans.jsonl": bad_span},
    )
    run(
        "verify-at-offsets-record-without-offsets", ["verify", "spans.jsonl", "--at-offsets"],
        {"spans.jsonl": _jsonl([{
            "id": "no-offsets", "claim": corpus.BELL, "source": corpus.SOURCES["repeats"],
        }])},
    )
    run(
        "verify-record-without-claim", ["verify", "claims.jsonl"],
        {"claims.jsonl": _jsonl([{"id": "x", "source": "Nine moorings."}])},
    )
    # A byte order mark before the first record and blank lines between records.
    run(
        "verify-bom-and-blank-lines", ["verify", "few.jsonl", *io_flags],
        {"few.jsonl": b"\xef\xbb\xbf" + few.replace(b"\n", b"\n\n", 3)}, io_files,
    )
    # A record that already carries the output key is refused unless asked.
    run(
        "verify-existing-output-key", ["verify", "claims.jsonl"],
        {"claims.jsonl": already_certified},
    )
    run(
        "verify-replace-existing", ["verify", "claims.jsonl", "--replace-existing"],
        {"claims.jsonl": already_certified},
    )
    run(
        "repair-existing-output-key", ["repair", "claims.jsonl"],
        {"claims.jsonl": already_certified},
    )

    run("repair", ["repair", "claims.jsonl", *io_flags], {"claims.jsonl": claims}, io_files)
    run(
        "repair-threshold-0.9", ["repair", "claims.jsonl", "--threshold", "0.9", *io_flags],
        {"claims.jsonl": claims}, io_files,
    )
    run(
        "repair-annotate", ["repair", "claims.jsonl", "--repair-mode", "annotate", *io_flags],
        {"claims.jsonl": claims}, io_files,
    )
    run(
        "repair-salvage-drop-rejected",
        ["repair", "claims.jsonl", "--salvage", "longest_grounded", "--drop-rejected",
         *io_flags],
        {"claims.jsonl": claims}, io_files,
    )
    run("repair-to-stdout", ["repair", "few.jsonl"], {"few.jsonl": few})

    run("sensitivity", ["sensitivity", "claims.jsonl"], {"claims.jsonl": claims})
    run(
        "sensitivity-json", ["sensitivity", "claims.jsonl", "-o", "sensitivity.json"],
        {"claims.jsonl": claims}, ("sensitivity.json",),
    )

    report = ("report.json",)
    certified = run(
        "calibrate", ["calibrate", "labelled.jsonl", "-o", "report.json"],
        {"labelled.jsonl": labelled("independent_59")}, report,
    )
    run(
        "calibrate-allow-repeated-groups",
        ["calibrate", "labelled.jsonl", "--allow-repeated-groups", "-o", "report.json"],
        {"labelled.jsonl": labelled("paired_groups_60")}, report,
    )
    run(
        "calibrate-repeated-groups-refused",
        ["calibrate", "labelled.jsonl", "-o", "report.json"],
        {"labelled.jsonl": labelled("paired_groups_60")}, report,
        stderr_rule=STDERR_MAY_GAIN_LINES,
    )
    risk_failed = run(
        "calibrate-one-group-of-twelve",
        ["calibrate", "labelled.jsonl", "--method", "both", "-o", "report.json"],
        {"labelled.jsonl": labelled("one_group_12")}, report,
        stderr_rule=STDERR_MAY_GAIN_LINES,
    )
    run(
        "calibrate-58-examples", ["calibrate", "labelled.jsonl", "-o", "report.json"],
        {"labelled.jsonl": labelled("independent_58")}, report,
        stderr_rule=STDERR_MAY_GAIN_LINES,
    )
    run(
        "calibrate-mixed-labels-compare",
        ["calibrate", "labelled.jsonl", "--compare", "0.65", "-o", "report.json"],
        {"labelled.jsonl": labelled("mixed_120")}, report,
    )
    run(
        "calibrate-coverage-only", ["calibrate", "labelled.jsonl", "--method", "coverage"],
        {"labelled.jsonl": labelled("independent_59")},
    )
    # Scores with five decimals: the threshold and its rounded-up form differ.
    run(
        "calibrate-five-decimals", ["calibrate", "labelled.jsonl", "-o", "report.json"],
        {"labelled.jsonl": labelled("independent_59_five_decimals")}, report,
    )

    # `gtrex repair --calibration` always reads the reports 1.1.0 wrote: fresh
    # when this runs under 1.1.0, from the fixture when a candidate is tested.
    if baseline_files is None:
        baseline_files = {
            "calibration_report.json": certified["_raw"]["report.json"],
            "calibration_report_risk_failed.json": risk_failed["_raw"]["report.json"],
        }
        baseline_files = {
            name: text.replace("\r\n", "\n") for name, text in baseline_files.items()
        }
    report_text = baseline_files["calibration_report.json"]
    calibration = report_text.encode("utf-8")
    run(
        "repair-calibration",
        ["repair", "claims.jsonl", "--calibration", "calibration.json", *io_flags],
        {"claims.jsonl": claims, "calibration.json": calibration}, io_files,
    )
    run(
        "repair-threshold-and-calibration",
        ["repair", "claims.jsonl", "--threshold", "0.9", "--calibration", "calibration.json"],
        {"claims.jsonl": claims, "calibration.json": calibration},
    )
    # Three reports `repair --calibration` refuses: bound to another policy,
    # without a risk calibration, and a coverage calibration on its own.
    run(
        "repair-calibration-for-another-policy",
        ["repair", "few.jsonl", "--calibration", "calibration.json", "--marker-pattern",
         corpus.MARKER_PATTERN],
        {"few.jsonl": few, "calibration.json": calibration},
    )
    run(
        "repair-calibration-without-risk",
        ["repair", "few.jsonl", "--calibration", "calibration.json"],
        {
            "few.jsonl": few,
            "calibration.json":
                baseline_files["calibration_report_risk_failed.json"].encode("utf-8"),
        },
    )
    run(
        "repair-calibration-coverage-only",
        ["repair", "few.jsonl", "--calibration", "calibration.json"],
        {
            "few.jsonl": few,
            "calibration.json": json.dumps(json.loads(report_text)["coverage"]).encode("utf-8"),
        },
    )

    run("audit-export", ["audit-export", "answers.csv"], {"answers.csv": complete_csv})
    run(
        "audit-export-missing-cells", ["audit-export", "answers.csv", "-o", "audit.json"],
        {"answers.csv": missing_csv}, ("audit.json",),
    )
    run(
        "audit-export-no-evidence-column", ["audit-export", "answers.csv"],
        {"answers.csv": no_column_csv},
    )
    run(
        "audit-export-evidence-map",
        ["audit-export", "answers.csv", "--evidence-map", "map.json"],
        {"answers.csv": grouped_csv, "map.json": evidence_map},
    )
    run(
        "audit-export-placeholders", ["audit-export", "answers.csv", "-o", "audit.json"],
        {"answers.csv": placeholders_csv}, ("audit.json",),
    )

    for record in section.values():
        del record["_raw"]
    return section, baseline_files


def _api_section(corpus: Any, policies: dict[str, Any]) -> dict[str, Any]:
    """Public functions around the two classes: profiles, summaries, wrappers."""
    import gtrex
    from gtrex import Manifest, Repairer, Verifier

    by_source: dict[str, list[dict[str, str]]] = {}
    for case in corpus.CASES:
        by_source.setdefault(case["source"], []).append(case)

    api: dict[str, Any] = {"ladder_profile": {}, "profile": {}, "repair_summary": {}}
    plain = [case["claim"] for case in by_source["plain"]]
    for name, policy in policies.items():
        api["ladder_profile"][name] = gtrex.ladder_profile(
            plain, corpus.SOURCES["plain"], policy
        )
        certificates = []
        for key, cases in by_source.items():
            verifier = Verifier(corpus.SOURCES[key], policy)
            certificates.extend(verifier.verify(case["claim"]) for case in cases)
        profile = gtrex.profile_certificates(certificates, policy)
        api["profile"][name] = {
            "as_dict": profile.as_dict(),
            "table": profile.table(),
            "headline": Manifest(policy=policy, profile=profile).headline(),
        }
    for name, policy, cases in corpus.repair_runs():
        results = []
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for key in sorted({case["source"] for case in cases}):
                repairer = Repairer(corpus.SOURCES[key], policy)
                results.extend(
                    repairer.repair(case["claim"]) for case in cases if case["source"] == key
                )
        api["repair_summary"][name] = gtrex.summarize_repairs(results, policy).as_dict()

    # The one-shot wrappers give what the classes give.
    one_shot: dict[str, Any] = {}
    default = policies["default"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for case in by_source["collision"]:
            source = corpus.SOURCES["collision"]
            one_shot["verify:" + case["id"]] = gtrex.verify(
                case["claim"], source, default
            ).as_dict()
            one_shot["repair:" + case["id"]] = gtrex.repair(
                case["claim"], source, default
            ).as_dict()
        one_shot["repair_all:collision"] = [
            [result.action, result.stage, result.text]
            for result in gtrex.repair_all(
                [case["claim"] for case in by_source["collision"]],
                corpus.SOURCES["collision"], default,
            )
        ]
    for case in corpus.SPAN_CASES[:3]:
        one_shot["verify_at:" + case["id"]] = gtrex.verify_at(
            case["claim"], corpus.SOURCES[case["source"]], case["start"], case["end"], default
        ).as_dict()
    api["one_shot"] = one_shot

    api["text_helpers"] = {
        key: {
            "numeric_keys": sorted(gtrex.numeric_keys(text)),
            "polarity_profile": dict(sorted(gtrex.polarity_profile(text).items())),
            "tokens": [token.text for token in gtrex.tokenize(text)],
        }
        for key, text in corpus.SOURCES.items()
    }
    api["policy_omitted"] = _policy_omitted(corpus, by_source)
    api.update(_rule_sweeps(corpus, default))
    return api


def _policy_omitted(corpus: Any, by_source: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    """The public calls with the policy argument left out.

    The default in each signature is part of the contract: ``verify(claim,
    source)`` must go on meaning ``verify(claim, source, DEFAULT)``.
    """
    import gtrex
    from gtrex import Policy, Repairer, Verifier

    by_id = {case["id"]: case for case in corpus.CASES}
    spans = {case["id"]: case for case in corpus.SPAN_CASES}
    omitted: dict[str, Any] = {
        "Policy()": {
            "fingerprint": Policy().fingerprint,
            "identities": Policy().identities(),
            "equals_DEFAULT": Policy() == gtrex.DEFAULT,
        },
    }

    def stored(result: Any) -> dict[str, Any]:
        return {"stored_text": result.text, **result.as_dict()}

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for case_id in (
            "a-case-1", "a-skeleton-1", "h-cosmetic-dropped-word", "h-normalized-case",
            "h-digit-changed",
        ):
            claim = by_id[case_id]["claim"]
            source = corpus.SOURCES[by_id[case_id]["source"]]
            omitted["verify:" + case_id] = gtrex.verify(claim, source).as_dict()
            omitted["Verifier:" + case_id] = Verifier(source).verify(claim).as_dict()
            omitted["repair:" + case_id] = stored(gtrex.repair(claim, source))
            omitted["Repairer:" + case_id] = stored(Repairer(source).repair(claim))
        omitted["repair_all:repair"] = [
            [result.action, result.stage, result.text]
            for result in gtrex.repair_all(
                [case["claim"] for case in by_source["repair"]], corpus.SOURCES["repair"]
            )
        ]
        repairer = Repairer(corpus.SOURCES["repair"])
        omitted["Repairer:threshold"] = [repairer.threshold, repairer.threshold_source]
    omitted["ladder_profile:plain"] = gtrex.ladder_profile(
        [case["claim"] for case in by_source["plain"]], corpus.SOURCES["plain"]
    )
    for case_id in ("e-at-second-case", "e-at-second-loose-span", "e-at-astral"):
        case = spans[case_id]
        source = corpus.SOURCES[case["source"]]
        omitted["verify_at:" + case_id] = gtrex.verify_at(
            case["claim"], source, case["start"], case["end"]
        ).as_dict()
        omitted["Verifier.verify_at:" + case_id] = Verifier(source).verify_at(
            case["claim"], case["start"], case["end"]
        ).as_dict()
    return omitted


def _rule_sweeps(corpus: Any, default: Any) -> dict[str, Any]:
    """One character or one word at a time through fixed sentences.

    Each record says what the baseline does with that character or word, so
    a rule table that gains, loses or moves an entry changes a record.  Only
    public calls are used: the ladder of DEFAULT, ``Verifier`` and ``Repairer``.
    """
    from gtrex import Repairer, Verifier

    templates = corpus.SWEEP_TEMPLATES
    ladder = default.resolved_ladder()

    def located(claim: str, source: str) -> list[Any]:
        certificate = Verifier(source, default).verify(claim)
        return [certificate.verdict, certificate.tier, certificate.start, certificate.end]

    def repaired(claim: str, source: str) -> list[Any]:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = Repairer(source, default).repair(claim)
        return [result.action, result.stage, result.text]

    def code(character: str) -> str:
        return "U+{:04X}".format(ord(character))

    groups: dict[str, Any] = {}
    for name in ("between_letters", "between_figures"):
        template = templates[name]
        group: dict[str, Any] = {}
        for character in corpus.SWEEP_CHARACTERS:
            source = template["source"].replace("{c}", character)
            group[code(character)] = {
                "tiers": [projection.text for projection in ladder.project(source)],
                "head": located(template["head"], source),
                "tail": located(template["tail"], source),
            }
        groups["sweep_" + name] = group
    template = templates["before_figure"]
    groups["sweep_before_figure"] = {
        code(character): located(
            template["claim"], template["source"].replace("{c}", character)
        )
        for character in corpus.SWEEP_CHARACTERS
    }
    for name, words in (
        ("word_before_clipped_span", corpus.SWEEP_WORDS),
        ("word_left_out", corpus.SWEEP_WORDS),
        ("word_added", corpus.SWEEP_WORDS),
        ("abbreviation_before_capital", corpus.SWEEP_ABBREVIATIONS),
        ("clause_opener_after_comma", corpus.SWEEP_CLAUSE_OPENERS),
    ):
        template = templates[name]
        groups["sweep_" + name] = {
            word: repaired(
                template["claim"].replace("{w}", word),
                template["source"].replace("{w}", word),
            )
            for word in words
        }
    return groups


def snapshot(
    baseline_files: dict[str, str] | None = None,
    only: Collection[str] | None = None,
) -> dict[str, Any]:
    """Run the corpus through the importable gtrex.

    :param baseline_files: the calibration reports gtrex 1.1.0 wrote (the
        fixture's ``baseline_files``), which the ``repair --calibration`` runs
        read; ``None`` uses the ones this run writes (correct only under
        1.1.0 itself, or when two releases are compared with each other).
    :param only: section names to compute; all of :data:`SECTIONS` by default.
    """
    _ensure_importable()
    import gtrex
    from gtrex import (
        DEFAULT,
        SCHEMA_VERSION,
        SCORER_REVISION,
        VERIFIER_REVISION,
        Calibration,
        CalibrationError,
        LabelledRepair,
        Policy,
        Repairer,
        Verifier,
        calibrate_coverage,
        calibrate_risk,
    )
    from gtrex.cli import CALIBRATION_REPORT_SCHEMA
    from gtrex.conformal import CALIBRATION_SCHEMA
    from gtrex.report import MANIFEST_SCHEMA
    from replay import corpus

    wanted = set(SECTIONS if only is None else only)
    unknown = wanted - set(SECTIONS)
    if unknown:
        raise ValueError("unknown sections: {}".format(sorted(unknown)))
    sections: dict[str, Any] = {}
    policies = corpus.policies()

    if "constants" in wanted:
        sections["constants"] = {"values": {
            "VERIFIER_REVISION": VERIFIER_REVISION,
            "SCORER_REVISION": SCORER_REVISION,
            "DEFAULT_REPAIR_THRESHOLD": gtrex.DEFAULT_REPAIR_THRESHOLD,
            "LEGACY_REPAIR_THRESHOLD": gtrex.LEGACY_REPAIR_THRESHOLD,
            "schema.policy": SCHEMA_VERSION,
            "schema.manifest": MANIFEST_SCHEMA,
            "schema.calibration": CALIBRATION_SCHEMA,
            "schema.calibration_report": CALIBRATION_REPORT_SCHEMA,
            "DEFAULT_POLARITY_TOKENS": sorted(gtrex.DEFAULT_POLARITY_TOKENS),
        }}

    if "policies" in wanted:
        def reloaded(document: dict[str, Any]) -> Any:
            try:
                return {"loaded": Policy.from_dict(document).fingerprint}
            except (TypeError, ValueError) as error:
                return _error(error)

        sections["policies"] = {
            name: {
                "fingerprint": policy.fingerprint,
                "identities": policy.identities(),
                "as_dict": policy.as_dict(),
                "to_json": policy.to_json(),
                # Its own document loads back; one with an edited digest does not.
                "from_dict": reloaded(json.loads(policy.to_json())),
                "edited_fingerprint": reloaded(
                    dict(json.loads(policy.to_json()), fingerprint="0" * 16)
                ),
            }
            for name, policy in policies.items()
        }

    if "certificates" in wanted:
        sections["certificates"] = {}
        for name, policy in policies.items():
            verifiers = {key: Verifier(text, policy) for key, text in corpus.SOURCES.items()}
            sections["certificates"][name] = {
                case["id"]: verifiers[case["source"]].verify(case["claim"]).as_dict()
                for case in corpus.CASES
            }

    if "verify_at" in wanted:
        sections["verify_at"] = {}
        for name, policy in policies.items():
            verifiers = {key: Verifier(text, policy) for key, text in corpus.SOURCES.items()}
            group: dict[str, Any] = {}
            for case in corpus.SPAN_CASES:
                try:
                    group[case["id"]] = verifiers[case["source"]].verify_at(
                        case["claim"], case["start"], case["end"]
                    ).as_dict()
                except (TypeError, ValueError) as error:
                    group[case["id"]] = _error(error)
            sections["verify_at"][name] = group

    if "repairs" in wanted or "repair_runs" in wanted:
        described: dict[str, Any] = {}
        repairs: dict[str, Any] = {}
        for name, policy, cases in corpus.repair_runs():
            repairers: dict[str, Any] = {}
            categories: set[str] = set()
            for key in sorted({case["source"] for case in cases}):
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    repairers[key] = Repairer(corpus.SOURCES[key], policy)
                categories.update(item.category.__name__ for item in caught)
            first = next(iter(repairers.values()))
            described[name] = {
                "identities": policy.identities(),
                "threshold": first.threshold,
                "threshold_source": first.threshold_source,
                "warnings": sorted(categories),
                "cases": len(cases),
            }
            if "repairs" in wanted:
                repairs[name] = {}
                for case in cases:
                    result = repairers[case["source"]].repair(case["claim"])
                    # `Repair.as_dict()` does not name the stored text itself.
                    repairs[name][case["id"]] = {"stored_text": result.text, **result.as_dict()}
        if "repair_runs" in wanted:
            sections["repair_runs"] = described
        if "repairs" in wanted:
            sections["repairs"] = repairs

    if "api" in wanted:
        sections["api"] = _api_section(corpus, policies)

    if "migrations" in wanted:
        sections["migrations"] = {}
        for name in HISTORICAL_POLICIES:
            document = json.loads((TESTS_DIR / "fixtures" / name).read_text(encoding="utf-8"))
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                policy = Policy.from_dict(document)
            tampered = dict(document, fingerprint="0" * 16)
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    outcome: Any = {"loaded": Policy.from_dict(tampered).fingerprint}
            except (TypeError, ValueError) as error:
                outcome = _error(error)
            sections["migrations"][name] = {
                "written_as": {
                    "schema": document.get("schema"),
                    "verifier_revision": document.get("verifier_revision"),
                    "fingerprint": document.get("fingerprint"),
                },
                "fingerprint": policy.fingerprint,
                "identities": policy.identities(),
                "warnings": [[item.category.__name__, str(item.message)] for item in caught],
                "as_dict": policy.as_dict(),
                "tampered_fingerprint": outcome,
            }

    if "calibration" in wanted:
        def examples(kind: str) -> list[Any]:
            return [LabelledRepair(**row) for row in corpus.calibration_examples(kind)]

        def masked(calibration: Any) -> dict[str, Any]:
            document = calibration.as_dict()
            if document.get("binding") is not None:
                document["binding"]["gtrex_version"] = "<version>"
            return document

        def outcome_of(call: Any) -> Any:
            try:
                call()
            except (CalibrationError, ValueError) as error:
                return _error(error)
            return "ok"

        risk = calibrate_risk(examples("independent_59"), policy=DEFAULT)
        reloaded = Calibration.from_dict(risk.as_dict())
        mixed = calibrate_risk(examples("mixed_120"), policy=DEFAULT)
        fine = calibrate_risk(examples("independent_59_five_decimals"), policy=DEFAULT)
        coverage = calibrate_coverage(
            [row["score"] for row in corpus.calibration_examples("independent_59")],
            policy=DEFAULT,
        )

        def with_binding(field: str, value: Any) -> Any:
            # The calibration with one field of its binding changed.  The
            # pre-threshold fingerprint still matches, so the check of that
            # one field decides.
            document = risk.as_dict()
            document["binding"][field] = value
            return Calibration.from_dict(document)

        binding = risk.as_dict()["binding"]
        below = risk.threshold - 0.01
        above = coverage.threshold + 0.01
        sections["calibration"] = {
            "binding_one_field_changed": {
                field: outcome_of(lambda field=field, value=value: with_binding(
                    field, value
                ).check_binding(DEFAULT))
                for field, value in (
                    ("scorer_revision", binding["scorer_revision"] - 1),
                    ("verifier_revision", binding["verifier_revision"] - 1),
                    ("scorer_fingerprint", "0" * 16),
                    ("pre_threshold_fingerprint", "0" * 16),
                    ("calibrated_under_policy", "0" * 16),
                    ("gtrex_version", "0.0.0"),
                )
            },
            # What a manifest accepts as the calibration of a policy.
            "check_calibration": {
                "risk.no_threshold": outcome_of(
                    lambda: gtrex.check_calibration(reloaded, DEFAULT)
                ),
                "risk.at_threshold": outcome_of(lambda: gtrex.check_calibration(
                    reloaded, DEFAULT.with_threshold(risk.threshold)
                )),
                "risk.above_threshold": outcome_of(lambda: gtrex.check_calibration(
                    reloaded, DEFAULT.with_threshold(risk.threshold + 0.01)
                )),
                "risk.below_threshold": outcome_of(lambda: gtrex.check_calibration(
                    reloaded, DEFAULT.with_threshold(below)
                )),
                "coverage.at_threshold": outcome_of(lambda: gtrex.check_calibration(
                    coverage, DEFAULT.with_threshold(coverage.threshold)
                )),
                "coverage.above_threshold": outcome_of(lambda: gtrex.check_calibration(
                    coverage, DEFAULT.with_threshold(above)
                )),
            },
            "risk_59_five_decimals": {"calibration": masked(fine)},
            "risk_59_bound_to_default": {
                "calibration": masked(risk),
                "check_binding.default": outcome_of(lambda: reloaded.check_binding(DEFAULT)),
                "check_binding.default_at_threshold": outcome_of(
                    lambda: reloaded.check_binding(DEFAULT.with_threshold(risk.threshold))
                ),
                "check_binding.default_marked": outcome_of(
                    lambda: reloaded.check_binding(policies["default_marked"])
                ),
                "check_binding.strict": outcome_of(
                    lambda: reloaded.check_binding(policies["strict"])
                ),
            },
            "risk_58": {
                "calibration": outcome_of(
                    lambda: calibrate_risk(examples("independent_58"), policy=DEFAULT)
                ),
            },
            "risk_one_group_12": {
                "calibration": outcome_of(
                    lambda: calibrate_risk(examples("one_group_12"), policy=DEFAULT)
                ),
            },
            "risk_mixed_120": {"calibration": masked(mixed)},
            "coverage_59": {
                "calibration": masked(calibrate_coverage(
                    [row["score"] for row in corpus.calibration_examples("independent_59")],
                    policy=DEFAULT,
                )),
            },
        }

    if "cli" in wanted:
        sections["cli"], baseline_files = _cli_section(corpus, baseline_files)

    return {
        "sections": {name: sections[name] for name in SECTIONS if name in sections},
        "baseline_files": baseline_files or {},
    }


# --------------------------------------------------------------------------
# writing the fixture: only ever under the published 1.1.0
# --------------------------------------------------------------------------


def refusal(version: str, package_file: str, repository: Path = REPOSITORY) -> str | None:
    """Why this gtrex must not write the fixture, or ``None`` when it may."""
    if version != BASELINE_VERSION:
        return (
            "the importable gtrex is {}, not {}: the fixture is generated from the "
            "published {} wheel and never from a candidate".format(
                version, BASELINE_VERSION, BASELINE_VERSION
            )
        )
    location = Path(package_file).resolve()
    if location == repository.resolve() or repository.resolve() in location.parents:
        return (
            "gtrex was imported from inside this repository; install the published "
            "{} wheel into a folder outside it and pass --baseline".format(BASELINE_VERSION)
        )
    return None


def wheel_differences(package_file: str) -> list[str]:
    """How the imported package differs from the published wheel's files.

    Every file under the package folder is compared with :data:`WHEEL_FILES`
    (byte caches aside).  An empty list means the package is the published
    wheel's, file for file and byte for byte.
    """
    package = Path(package_file).resolve().parent
    found = {
        path.relative_to(package).as_posix(): path
        for path in sorted(package.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }
    differences = ["{} is missing".format(name) for name in WHEEL_FILES if name not in found]
    for name, path in found.items():
        if name not in WHEEL_FILES:
            differences.append("{} is not a file of the wheel".format(name))
        elif hashlib.sha256(path.read_bytes()).hexdigest() != WHEEL_FILES[name]:
            differences.append("{} differs from the wheel's file".format(name))
    return differences


def wheel_origin(package_file: str) -> str:
    """``wheel`` when the package is the published wheel's, else ``source copy``."""
    return "source copy" if wheel_differences(package_file) else "wheel"


def _strings(value: Any) -> Any:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def leaked_names(document: Any, extra: Sequence[str] = ()) -> list[str]:
    """Paths, user and machine names that must never enter the fixture."""
    home = Path.home()
    names = {
        "Users", str(home), home.as_posix(), getpass.getuser(), platform.node(),
        str(REPOSITORY), REPOSITORY.as_posix(), tempfile.gettempdir(), *extra,
    }
    needles = sorted(name.casefold() for name in names if len(name) >= 3)
    found: set[str] = set()
    for text in _strings(document):
        folded = text.casefold()
        found.update(needle for needle in needles if needle in folded)
    return sorted(found)


def render(document: dict[str, Any]) -> str:
    """The fixture as ASCII JSON, one record per line so that diffs are readable."""

    def compact(value: Any) -> str:
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"))

    lines = ["{", ' "header": {']
    header = list(document["header"].items())
    for index, (key, value) in enumerate(header):
        lines.append("  {}: {}{}".format(
            compact(key), compact(value), "," if index + 1 < len(header) else ""
        ))
    lines.append(" },")
    lines.append(' "baseline_files": {')
    files = list(document["baseline_files"].items())
    for index, (key, value) in enumerate(files):
        lines.append("  {}: {}{}".format(
            compact(key), compact(value), "," if index + 1 < len(files) else ""
        ))
    lines.append(" },")
    lines.append(' "sections": {')
    sections = list(document["sections"].items())
    for s_index, (section, groups) in enumerate(sections):
        lines.append("  {}: {{".format(compact(section)))
        groups = list(groups.items())
        for g_index, (group, records) in enumerate(groups):
            lines.append("   {}: {{".format(compact(group)))
            records = list(records.items())
            for r_index, (key, record) in enumerate(records):
                lines.append("    {}: {}{}".format(
                    compact(key), compact(record), "," if r_index + 1 < len(records) else ""
                ))
            lines.append("   }" + ("," if g_index + 1 < len(groups) else ""))
        lines.append("  }" + ("," if s_index + 1 < len(sections) else ""))
    lines.append(" }")
    lines.append("}")
    text = "\n".join(lines) + "\n"
    if json.loads(text) != document:
        raise AssertionError("the rendered fixture does not load back to the snapshot")
    return text


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--baseline",
        help="folder holding the installed gtrex {} wheel (pip install --target); "
        "it is put first on sys.path".format(BASELINE_VERSION),
    )
    parser.add_argument("--output", default=str(FIXTURE), help="where to write the fixture")
    args = parser.parse_args(argv)

    if args.baseline:
        sys.path.insert(0, str(Path(args.baseline).resolve()))
    _ensure_importable()
    import gtrex

    print("gtrex {} imported from {}".format(gtrex.__version__, gtrex.__file__), file=sys.stderr)
    reason = refusal(gtrex.__version__, gtrex.__file__)
    if reason:
        raise SystemExit("make_golden: refusing to write the fixture: " + reason)
    differences = wheel_differences(gtrex.__file__)
    origin = "source copy" if differences else "wheel"
    if differences:
        print(
            "make_golden: this baseline is NOT the published {} wheel ({}); the fixture "
            "will say origin 'source copy', which tests/test_replay_1_1_0.py does not "
            "accept".format(BASELINE_VERSION, "; ".join(differences)),
            file=sys.stderr,
        )

    from replay import corpus

    document = snapshot()
    sections = document["sections"]
    advice = (
        "tests/replay/corpus.py pins this outcome of the published {} wheel. ".format(
            BASELINE_VERSION
        )
        + (
            "This baseline is that wheel: correct the pinned outcome."
            if origin == "wheel"
            else "This baseline is not that wheel: generate from the published wheel."
        )
    )
    for case_id, (action, stage) in corpus.PINNED_REPAIRS.items():
        record = sections["repairs"]["substitute_default_threshold"][case_id]
        if (record["action"], record["stage"]) != (action, stage):
            raise SystemExit(
                "make_golden: {} gives {} at {}, not {} at {}; {}".format(
                    case_id, record["action"], record["stage"], action, stage, advice
                )
            )
    for case_id, pinned in corpus.PINNED_CERTIFICATES.items():
        record = sections["certificates"]["default"][case_id]
        given = (record["verdict"], record["tier"], record["start"], record["end"])
        if given != pinned:
            raise SystemExit(
                "make_golden: {} gives {}, not {}; {}".format(case_id, given, pinned, advice)
            )
    edge = sections["repairs"]["substitute_default_threshold"]["h-score-equals-threshold"]
    if edge["alignment"]["score"] != edge["threshold"]:
        raise SystemExit(
            "make_golden: h-score-equals-threshold scores {!r}, not the threshold {!r}; "
            "{}".format(edge["alignment"]["score"], edge["threshold"], advice)
        )
    document = {
        "header": {
            "fixture": "gtrex replay lock: outcomes of tests/replay/corpus.py under the baseline",
            "format": FORMAT,
            "generator": "tests/replay/make_golden.py",
            "baseline": {
                "package": "gtrex",
                "version": gtrex.__version__,
                "origin": origin,
                "python": platform.python_version(),
                "unicode": unicodedata.unidata_version,
            },
            "corpus_sha256": corpus.corpus_digest(),
            "counts": {
                "sources": len(corpus.SOURCES),
                "cases": len(corpus.CASES),
                "span_cases": len(corpus.SPAN_CASES),
                "by_family": corpus.family_counts(),
                "records": {
                    name: sum(len(group) for group in groups.values())
                    for name, groups in sections.items()
                },
            },
            "masks": list(MASKS),
        },
        "baseline_files": document["baseline_files"],
        "sections": sections,
    }
    leaks = leaked_names(document, extra=[str(Path(gtrex.__file__).resolve().parents[1])])
    if leaks:
        raise SystemExit("make_golden: a path or name entered the fixture: {}".format(leaks))
    text = render(document)
    Path(args.output).write_text(text, encoding="ascii", newline="\n")
    print(
        "wrote {} ({:,} bytes) from gtrex {} ({}), Python {}, Unicode {}".format(
            Path(args.output).name, len(text), gtrex.__version__, origin,
            platform.python_version(), unicodedata.unidata_version,
        ),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
