"""Additions of gtrex 1.4.9.

Every addition is opt-in.  Each section below tests one of them, and each
section also shows that the command without the new option still gives what
gtrex 1.1.0 gave, by comparing with ``tests/fixtures/replay_1_1_0.json``.

The CLI tests call ``gtrex.cli.main`` in-process.  All text is invented.
"""

import dataclasses
import difflib
import importlib
import inspect
import json
import os
import sys
import types
from pathlib import Path

import pytest

import gtrex
from gtrex import (
    DEFAULT,
    PERMISSIVE,
    STRICT,
    CalibrationError,
    LabelledRepair,
    calibrate_coverage,
    calibrate_risk,
    repair_all,
    word_changes,
)
from gtrex.cli import BUILTIN_POLICIES, build_parser, main
from gtrex.conformal import _binomial_p_value, _required_examples

TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
corpus = importlib.import_module("replay.corpus")
make_golden = importlib.import_module("replay.make_golden")

#: What the published 1.1.0 wheel printed for each CLI run of the replay lock.
CLI_1_1_0 = json.loads(
    (TESTS / "fixtures" / "replay_1_1_0.json").read_text(encoding="ascii")
)["sections"]["cli"]

IDENTIFIERS_1_1_0 = {
    "strict": "5d19090f1289b5d1",
    "default": "e7f3cb264417247b",
    "permissive": "1c08d07c06721bdd",
}
POLICY_NAMES = ("default", "strict", "permissive")


def _write_jsonl(path, records):
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    return path


def _run(capsys, argv):
    """Run one command; return its exit status, stdout and stderr."""
    status = main([str(argument) for argument in argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def _read_text(path):
    """A file the CLI wrote, with the platform's line ends folded."""
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """An empty working folder, so that every path in a command is relative."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def replay_claims(folder):
    """The claims of the replay lock, as the lock writes them."""
    return _write_jsonl(folder / "claims.jsonl", [
        {"id": case["id"], "claim": case["claim"], "source": corpus.SOURCES[case["source"]]}
        for case in corpus.CASES
    ])


# --------------------------------------------------------------------------
# gtrex sensitivity --marker-pattern
# --------------------------------------------------------------------------

#: A parser that tags headings with {{h1}}, {{h2}}, ... and puts a bar
#: between the cells of a table row.
MARKERS = r"\{\{h[0-9]\}\}|\|"

LEDGER = (
    "{{h1}} Orchard stores\n"
    "pear cider|40 crates|bay D\n"
    "quince paste|12 tubs|bay F\n"
    "The press runs on the second cool evening of each week.\n"
)
NOTICE = (
    "{{h2}}Ferry notice\n"
    "The last ferry leaves the north pier at dusk, and no bicycles are carried "
    "after noon.\n"
)
#: A row read without its bars: contained only when the bars are declared.
ROW_WITHOUT_BARS = "pear cider 40 crates bay D"
#: Two cells run together.  The bar between them is a boundary, declared or not.
CELLS_JOINED = "pear cider40 crates"
ROW_WITH_BARS = "pear cider|40 crates"

MARKED_CLAIMS = [
    {"id": "body", "claim": "The press runs on the second cool evening of each week.",
     "source": LEDGER},
    {"id": "row-without-bars", "claim": ROW_WITHOUT_BARS, "source": LEDGER},
    {"id": "cells-joined", "claim": CELLS_JOINED, "source": LEDGER},
    {"id": "row-with-bars", "claim": ROW_WITH_BARS, "source": LEDGER},
    {"id": "heading-and-row", "claim": "Orchard stores pear cider", "source": LEDGER},
    {"id": "two-rows", "claim": "bay D quince paste 12 tubs", "source": LEDGER},
    {"id": "case", "claim": "the press runs on the second cool evening", "source": LEDGER},
    {"id": "changed-figure", "claim": "quince paste 21 tubs", "source": LEDGER},
    {"id": "heading-tag-claimed", "claim": "{{h2}}Ferry notice", "source": NOTICE},
    {"id": "heading-and-body", "claim": "Ferry notice The last ferry leaves the north pier",
     "source": NOTICE},
    {"id": "capitals", "claim": "NO BICYCLES ARE CARRIED AFTER NOON", "source": NOTICE},
    {"id": "absent", "claim": "The first ferry leaves the south pier at dawn.",
     "source": NOTICE},
]


def _sensitivity(capsys, folder, claims, *flags):
    """Run ``gtrex sensitivity`` with a JSON report; return stdout and the report."""
    report = folder / "sensitivity.json"
    status, out, err = _run(capsys, ["sensitivity", claims.name, "-o", report.name, *flags])
    assert status == 0
    assert err == ""
    return out, json.loads(_read_text(report))


def _table_rows(out):
    """The three policy rows of the printed table, as lists of cells."""
    return {line.split()[0]: line.split() for line in out.splitlines()[2:5]}


def test_sensitivity_has_a_marker_pattern_option():
    arguments = build_parser().parse_args(["sensitivity", "claims.jsonl"])
    assert arguments.marker_pattern is None
    arguments = build_parser().parse_args(
        ["sensitivity", "claims.jsonl", "--marker-pattern", MARKERS]
    )
    assert arguments.marker_pattern == MARKERS


def test_sensitivity_help_names_the_option(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["sensitivity", "--help"])
    assert stop.value.code == 0
    printed = " ".join(capsys.readouterr().out.split())
    assert "--marker-pattern REGEX" in printed
    assert "regex for parser layout markers, applied to all three built-in policies" in printed


def test_sensitivity_without_the_option_prints_what_1_1_0_printed(capsys, folder, replay_claims):
    stored = CLI_1_1_0["sensitivity"]
    assert stored["argv"] == ["sensitivity", "claims.jsonl"]
    assert _run(capsys, stored["argv"]) == (0, stored["stdout"], "")

    stored = CLI_1_1_0["sensitivity-json"]
    assert stored["argv"] == ["sensitivity", "claims.jsonl", "-o", "sensitivity.json"]
    assert _run(capsys, stored["argv"]) == (0, stored["stdout"], "")
    assert _read_text(folder / "sensitivity.json") == stored["output:sensitivity.json"]
    # The file itself, byte for byte: UTF-8 with the line ends of the platform.
    assert (folder / "sensitivity.json").read_bytes() == stored[
        "output:sensitivity.json"
    ].replace("\n", os.linesep).encode("utf-8")


def test_marker_pattern_rows_equal_separate_verify_runs(capsys, folder):
    claims = _write_jsonl(folder / "marked.jsonl", MARKED_CLAIMS)
    out, report = _sensitivity(capsys, folder, claims, "--marker-pattern", MARKERS)
    assert list(report) == sorted(POLICY_NAMES)
    rows = _table_rows(out)
    assert list(rows) == list(POLICY_NAMES)

    for name in POLICY_NAMES:
        manifest_path = folder / "manifest-{}.json".format(name)
        status, _, _ = _run(capsys, [
            "verify", claims.name, "--policy", name, "--marker-pattern", MARKERS,
            "-o", "verified-{}.jsonl".format(name), "--manifest", manifest_path.name,
        ])
        assert status == 0
        manifest = json.loads(_read_text(manifest_path))
        rates = manifest["rates"]
        row = report[name]
        # The identifier is the one this policy has with this pattern.
        marked = dataclasses.replace(BUILTIN_POLICIES[name], marker_pattern=MARKERS)
        assert row["fingerprint"] == manifest["policy_fingerprint"] == marked.fingerprint
        assert row["fingerprint"] != IDENTIFIERS_1_1_0[name]
        # The cut, the tier counts and both rates.
        assert row["accept_through"] == rates["accept_through"]
        assert row["profile"] == manifest["profile"]
        assert row["grounded_rate"] == rates["policy_accepted_rate"]
        assert row["contiguous_rate"] == rates["contiguous_rate_through_accept_tier"]
        assert row["exact_floor"] == rates["exact_floor"]
        assert sorted(row) == [
            "accept_through", "contiguous_rate", "exact_floor", "fingerprint",
            "grounded_rate", "profile",
        ]
        # The printed row says the same.
        assert rows[name] == [
            name, row["fingerprint"], row["accept_through"],
            "{:.2%}".format(row["grounded_rate"]), "{:.2%}".format(row["contiguous_rate"]),
        ]

    assert {report[name]["accept_through"] for name in POLICY_NAMES} == {
        "exact", "case", "skeleton"
    }
    assert "Same 12 claims, same sources." in out
    assert "across these three verification policies." in out


def test_a_declared_marker_moves_the_default_rate_and_keeps_the_cell_boundary(capsys, folder):
    claims = _write_jsonl(folder / "rows.jsonl", [
        {"id": "row-without-bars", "claim": ROW_WITHOUT_BARS, "source": LEDGER},
        {"id": "cells-joined", "claim": CELLS_JOINED, "source": LEDGER},
        {"id": "row-with-bars", "claim": ROW_WITH_BARS, "source": LEDGER},
    ])
    _, plain = _sensitivity(capsys, folder, claims)
    _, marked = _sensitivity(capsys, folder, claims, "--marker-pattern", MARKERS)

    # Undeclared, the bars are text: only the claim that quotes them is contained.
    assert plain["default"]["fingerprint"] == IDENTIFIERS_1_1_0["default"]
    assert plain["default"]["profile"]["accepted"] == 1
    assert plain["default"]["grounded_rate"] == pytest.approx(1 / 3)
    # Declared, the row read without its bars is contained too ...
    assert marked["default"]["profile"]["accepted"] == 2
    assert marked["default"]["grounded_rate"] == pytest.approx(2 / 3)
    assert marked["default"]["profile"]["by_tier"]["exact"] == 2
    assert marked["strict"]["profile"]["accepted"] == plain["strict"]["profile"]["accepted"] + 1
    # ... and the two cells run together are still not: a bar separates words.
    # Only the skeleton tier, which deletes every separator, joins them.
    for report in (plain, marked):
        assert report["default"]["profile"]["by_tier"]["skeleton"] >= 1
        assert report["strict"]["profile"]["unlocated"] >= 1
    assert marked["default"]["profile"]["by_tier"] == {"exact": 2, "skeleton": 1}

    # The certificates of a separate run say which claim is which.
    status, _, _ = _run(capsys, [
        "verify", claims.name, "--marker-pattern", MARKERS, "-o", "verified.jsonl",
    ])
    assert status == 0
    verdicts = {
        record["id"]: (record["gtrex"]["verdict"], record["gtrex"]["tier"])
        for record in map(json.loads, _read_text(folder / "verified.jsonl").splitlines())
    }
    assert verdicts == {
        "row-without-bars": ("grounded", "exact"),
        "cells-joined": ("grounded_loose", "skeleton"),
        "row-with-bars": ("grounded", "exact"),
    }


def test_an_invalid_marker_pattern_is_the_policy_error_verify_prints(capsys, folder):
    claims = _write_jsonl(folder / "rows.jsonl", MARKED_CLAIMS[:2])
    messages = {}
    for command in ("verify", "sensitivity"):
        with pytest.raises(SystemExit) as stop:
            main([command, claims.name, "--marker-pattern", "{{h(1}}", "-o", "refused.out"])
        # A message as the exit code: printed to stderr, exit status 1.
        assert isinstance(stop.value.code, str)
        messages[command] = stop.value.code
        assert capsys.readouterr().out == ""
    assert messages["verify"].startswith("invalid policy (--policy default): ")
    assert messages["sensitivity"].startswith("invalid policy (--marker-pattern): ")
    reason = messages["verify"].split("): ", 1)[1]
    assert reason.startswith("invalid marker pattern '{{h(1}}': ")
    assert messages["sensitivity"].split("): ", 1)[1] == reason
    # Neither command leaves the output it was asked for.
    assert sorted(entry.name for entry in folder.iterdir()) == ["rows.jsonl"]

    # The pattern is refused before the input is read, as `gtrex verify` does.
    with pytest.raises(SystemExit) as stop:
        main(["sensitivity", "no-such-file.jsonl", "--marker-pattern", "{{h(1}}"])
    assert stop.value.code == messages["sensitivity"]


def test_a_repetition_count_too_large_to_compile_is_refused_in_the_same_words(folder):
    # The regex compiler reports this one as an OverflowError, not as a
    # pattern error.  The policy refuses it like any other pattern that does
    # not compile, so `gtrex verify` and `gtrex sensitivity` print the same
    # line (1.1.0 ended in a traceback).
    claims = _write_jsonl(folder / "rows.jsonl", MARKED_CLAIMS[:2])
    pattern = "x{4294967296}"
    with pytest.raises(ValueError, match="invalid marker pattern") as refused:
        dataclasses.replace(DEFAULT, marker_pattern=pattern)
    reason = str(refused.value)
    assert reason.startswith("invalid marker pattern 'x{4294967296}': ")
    messages = {}
    for command in ("verify", "sensitivity"):
        with pytest.raises(SystemExit) as stop:
            main([command, claims.name, "--marker-pattern", pattern, "-o", "refused.out"])
        assert isinstance(stop.value.code, str)
        messages[command] = stop.value.code
    assert messages["verify"] == "invalid policy (--policy default): " + reason
    assert messages["sensitivity"] == "invalid policy (--marker-pattern): " + reason
    assert sorted(entry.name for entry in folder.iterdir()) == ["rows.jsonl"]


def test_groups_nested_too_deeply_to_compile_are_refused_in_the_same_words(folder):
    # The regex compiler gives up on such a pattern with a RecursionError
    # (1.1.0 ended in a traceback).  The pattern itself is harmless.
    claims = _write_jsonl(folder / "rows.jsonl", MARKED_CLAIMS[:2])
    depth = sys.getrecursionlimit()
    pattern = "(" * depth + "x" + ")" * depth
    with pytest.raises(ValueError, match="invalid marker pattern") as refused:
        dataclasses.replace(DEFAULT, marker_pattern=pattern)
    reason = str(refused.value)
    assert reason.startswith("invalid marker pattern '((((")
    assert reason.endswith("': the groups are nested too deeply to compile")
    messages = {}
    for command in ("verify", "sensitivity"):
        with pytest.raises(SystemExit) as stop:
            main([command, claims.name, "--marker-pattern", pattern, "-o", "refused.out"])
        assert isinstance(stop.value.code, str)
        messages[command] = stop.value.code
    assert messages["verify"] == "invalid policy (--policy default): " + reason
    assert messages["sensitivity"] == "invalid policy (--marker-pattern): " + reason
    assert sorted(entry.name for entry in folder.iterdir()) == ["rows.jsonl"]
    # A pattern the compiler can follow is not affected.
    shallow = "(" * 20 + "x" + ")" * 20
    assert dataclasses.replace(DEFAULT, marker_pattern=shallow).marker_pattern == shallow


def test_a_run_with_the_option_leaves_the_builtin_policies_alone(capsys, folder, replay_claims):
    stored = CLI_1_1_0["sensitivity-json"]
    out, marked = _sensitivity(capsys, folder, replay_claims, "--marker-pattern", MARKERS)
    assert out != stored["stdout"]
    assert all(marked[name]["fingerprint"] != IDENTIFIERS_1_1_0[name] for name in POLICY_NAMES)

    # The same process, now without the option: the table and JSON of 1.1.0.
    assert _run(capsys, stored["argv"]) == (0, stored["stdout"], "")
    assert _read_text(folder / "sensitivity.json") == stored["output:sensitivity.json"]
    # An empty pattern declares nothing.
    assert _run(capsys, [*stored["argv"], "--marker-pattern", ""]) == (0, stored["stdout"], "")
    assert _read_text(folder / "sensitivity.json") == stored["output:sensitivity.json"]

    assert BUILTIN_POLICIES == {"default": DEFAULT, "strict": STRICT, "permissive": PERMISSIVE}
    for name, policy in (("strict", STRICT), ("default", DEFAULT), ("permissive", PERMISSIVE)):
        assert BUILTIN_POLICIES[name] is policy
        assert policy.marker_pattern is None
        assert policy.fingerprint == IDENTIFIERS_1_1_0[name]


# --------------------------------------------------------------------------
# gtrex calibrate: how many examples are needed, and a coverage-only result
# --------------------------------------------------------------------------

FAILED_LINE = "gtrex calibrate: risk calibration failed; exit status 1"
REQUIREMENT = (
    "with no unfaithful example accepted, alpha=0.05 and delta=0.05 need at least 59 "
    "independent examples, and more when some accepted examples are unfaithful"
)
COVERAGE_WARNING = (
    "  WARNING    the coverage threshold bounds recall on genuine repairs only. It is "
    "not a risk calibration, and `gtrex repair --calibration` refuses this report."
)


def _faithful(n):
    """``n`` faithful examples, one per group, none scoring 1.0."""
    return [
        LabelledRepair(score=0.6 + 0.3 * i / n, faithful=True, group="letter-{}".format(i))
        for i in range(n)
    ]


def _calibrate(capsys, folder, examples, *flags):
    """Run ``gtrex calibrate`` on ``examples`` with a report file."""
    _write_jsonl(folder / "labelled.jsonl", examples)
    return _run(capsys, ["calibrate", "labelled.jsonl", *flags, "-o", "report.json"])


def _replay_calibrate(capsys, folder, run, kind):
    """Repeat one calibrate run of the replay lock; check what must stay exact.

    The exit status, stdout and the report are those of 1.1.0 (the report apart
    from the version).  Returns the 1.1.0 stderr lines and the lines of this run.
    """
    stored = CLI_1_1_0[run]
    _write_jsonl(folder / "labelled.jsonl", corpus.calibration_examples(kind))
    status, out, err = _run(capsys, stored["argv"])
    assert (status, out) == (stored["status"], stored["stdout"])
    written = _read_text(folder / "report.json")
    assert make_golden.mask_text(written) == stored["output:report.json"]
    assert json.loads(written)["gtrex_version"] == gtrex.__version__
    return stored["stderr"].splitlines(), err.splitlines()


def test_required_examples_is_the_smallest_set_the_risk_test_can_pass():
    assert _required_examples(0.05, 0.05) == 59
    certified = calibrate_risk(_faithful(59), alpha=0.05, delta=0.05)
    assert (certified.n, certified.guarantee_status) == (59, "conditional")
    assert certified.empirical["violations"] == 0
    with pytest.raises(CalibrationError, match="no threshold could be certified"):
        calibrate_risk(_faithful(58), alpha=0.05, delta=0.05)
    # The ratio of the two logarithms is a whole number here.
    assert _required_examples(0.5, 0.25) == 2
    assert _required_examples(0.5, 0.5) == 1
    # A private helper: neither exported nor listed.
    assert "_required_examples" not in gtrex.__all__
    assert not hasattr(gtrex, "required_examples")
    assert not hasattr(gtrex, "_required_examples")


def test_required_examples_agrees_with_the_test_calibrate_risk_runs():
    levels = [step / 40 for step in range(1, 40)] + [0.001, 0.01, 0.99, 0.999]
    for alpha in levels:
        for delta in levels:
            needed = _required_examples(alpha, delta)
            assert needed >= 1
            assert _binomial_p_value(0, needed, alpha) <= delta, (alpha, delta)
            assert _binomial_p_value(0, needed - 1, alpha) > delta, (alpha, delta)
    # Levels at which the plain formula ceil(log(delta) / log(1 - alpha)) is one
    # off in either direction; the helper follows the p-value the test computes.
    for alpha, delta, needed in ((0.5, 0.125, 4), (0.05, 0.95, 1), (0.99, 0.01, 2)):
        assert _required_examples(alpha, delta) == needed
        calibrate_risk(_faithful(needed), alpha=alpha, delta=delta)
        if needed > 1:
            with pytest.raises(CalibrationError):
                calibrate_risk(_faithful(needed - 1), alpha=alpha, delta=delta)
    for alpha, delta in ((0.1, 0.1), (0.01, 0.05), (0.2, 0.01)):
        needed = _required_examples(alpha, delta)
        calibrate_risk(_faithful(needed), alpha=alpha, delta=delta)
        with pytest.raises(CalibrationError):
            calibrate_risk(_faithful(needed - 1), alpha=alpha, delta=delta)
    # More are needed as soon as an accepted example is unfaithful.
    examples = [*_faithful(59), LabelledRepair(score=1.0, faithful=False, group="letter-x")]
    with pytest.raises(CalibrationError):
        calibrate_risk(examples, alpha=0.05, delta=0.05)


def _first_passing(alpha, delta, limit):
    """The first size at which no violation passes the risk test, by trying each."""
    return next(n for n in range(1, limit) if _binomial_p_value(0, n, alpha) <= delta)


def test_required_examples_is_the_first_size_that_passes_where_rounding_makes_a_plateau():
    # Next to 1.0 and next to 0.0 a float has few values to give, so several
    # sizes in a row get the same p-value and the closed form can be several
    # off.  The helper must still name the first size the test passes.
    just_below_one = 1.0 - 2.0 ** -53
    for alpha, delta, limit in (
        (1e-17, just_below_one, 64),
        (1e-16, just_below_one, 64),
        (3e-16, 1.0 - 2.0 ** -52, 64),
        (0.1, 5e-324, 7200),
        (0.5, 5e-324, 1200),
        (0.05, 0.05, 64),
    ):
        needed = _required_examples(alpha, delta)
        assert needed == _first_passing(alpha, delta, limit), (alpha, delta)
        assert _binomial_p_value(0, needed, alpha) <= delta
        assert needed == 1 or _binomial_p_value(0, needed - 1, alpha) > delta

    # A set of that size is certified, and a set one smaller is not.
    needed = _required_examples(1e-17, just_below_one)
    assert needed > 1
    calibrate_risk(_faithful(needed), alpha=1e-17, delta=just_below_one)
    with pytest.raises(CalibrationError):
        calibrate_risk(_faithful(needed - 1), alpha=1e-17, delta=just_below_one)

    # A size no loop could walk to: found by bisection, and still the first.
    needed = _required_examples(1e-300, 0.05)
    assert 10 ** 300 < needed < 10 ** 301
    assert _binomial_p_value(0, needed, 1e-300) <= 0.05
    assert _binomial_p_value(0, needed - 1, 1e-300) > 0.05


def test_the_number_calibrate_names_is_a_size_that_passes(capsys, folder):
    # Through the command, at levels where the closed form is several off: a
    # run one example short names N, and a run with N examples is certified.
    levels = ["--alpha", "1e-17", "--delta", "0.9999999999999999"]
    needed = _required_examples(1e-17, 0.9999999999999999)
    assert needed == _first_passing(1e-17, 0.9999999999999999, 64) > 1
    records = [
        {"score": 0.5 + i / 200, "faithful": True, "group": "reed-{}".format(i)}
        for i in range(needed)
    ]
    status, _, err = _calibrate(capsys, folder, records[:-1], "--method", "risk", *levels)
    assert status == 1
    assert (
        "need at least {} independent examples, and more when some accepted examples "
        "are unfaithful. This run has n={}.".format(needed, needed - 1)
    ) in err
    status, _, err = _calibrate(capsys, folder, records, "--method", "risk", *levels)
    assert (status, err) == (0, "")


def test_the_report_holds_the_numbers_of_the_calibration_at_full_precision(capsys, folder):
    # The comparison with the 1.1.0 fixture rounds a p-value to ten digits,
    # because its last digits depend on the platform's math library.  Within
    # one process they do not: the report must hold, digit for digit, what
    # `calibrate_risk` and `calibrate_coverage` return for the same examples.
    for kind in ("independent_59", "independent_59_five_decimals", "mixed_120"):
        records = corpus.calibration_examples(kind)
        status, _, err = _calibrate(capsys, folder, records)
        assert (status, err) == (0, "")
        written = _read_text(folder / "report.json")
        report = json.loads(written)
        examples = [LabelledRepair(**record) for record in records]
        risk = calibrate_risk(examples, alpha=0.05, delta=0.05, policy=DEFAULT)
        assert report["risk"] == risk.as_dict()
        p_value = risk.empirical["p_value"]
        assert 0.0 < p_value <= 0.05
        assert p_value == _binomial_p_value(
            risk.empirical["violations"], risk.n, 0.05
        )
        assert written.count('"p_value": {!r}'.format(p_value)) == 1
        coverage = calibrate_coverage(
            [example.score for example in examples if example.faithful],
            alpha=0.10, policy=DEFAULT,
        )
        assert report["coverage"] == coverage.as_dict()
        assert '"threshold": {!r}'.format(risk.threshold) in written


def test_one_group_of_twelve_says_the_risk_test_did_not_run(capsys, folder):
    stored, lines = _replay_calibrate(
        capsys, folder, "calibrate-one-group-of-twelve", "one_group_12"
    )
    assert CLI_1_1_0["calibrate-one-group-of-twelve"]["argv"][1:4] == [
        "labelled.jsonl", "--method", "both",
    ]
    assert CLI_1_1_0["calibrate-one-group-of-twelve"]["status"] == 1
    # The two lines 1.1.0 printed are kept, with the new ones between them.
    assert len(stored) == 2 and stored[1] == FAILED_LINE
    assert lines == [
        stored[0],
        "  note       the risk test did not run. Examples: 12; distinct groups: 1; "
        "repeated groups: 1; examples without a group: 0.",
        "  note       {}.".format(REQUIREMENT),
        COVERAGE_WARNING,
        stored[1],
    ]
    # No threshold was tested, so no count of accepted unfaithful examples.
    assert "candidate" not in "\n".join(lines[1:])

    # The report carries no risk calibration, and `gtrex repair` refuses it.
    report = json.loads(_read_text(folder / "report.json"))
    assert report["status"] == {"risk": "failed", "coverage": "ok"}
    assert "risk" not in report and "coverage" in report
    assert report["errors"] == {"risk": stored[0].split("failed: ", 1)[1]}
    _write_jsonl(folder / "claims.jsonl", MARKED_CLAIMS[:1])
    with pytest.raises(SystemExit, match="the report has no risk calibration"):
        main(["repair", "claims.jsonl", "--calibration", "report.json"])


def test_repeated_groups_are_counted_with_the_examples_that_have_no_group(capsys, folder):
    stored, lines = _replay_calibrate(
        capsys, folder, "calibrate-repeated-groups-refused", "paired_groups_60"
    )
    assert lines[0] == stored[0] and lines[-1] == stored[1] == FAILED_LINE
    assert lines[1:-1] == [
        "  note       the risk test did not run. Examples: 60; distinct groups: 30; "
        "repeated groups: 30; examples without a group: 0.",
        "  note       {}.".format(REQUIREMENT),
        COVERAGE_WARNING,
    ]

    examples = [
        {"score": 0.7, "faithful": True, "group": "north"},
        {"score": 0.8, "faithful": False, "group": "north"},
        {"score": 0.9, "faithful": True, "group": "south"},
        {"score": 0.6, "faithful": True},
        {"score": 0.5, "faithful": True},
    ]
    status, out, err = _calibrate(capsys, folder, examples, "--method", "risk")
    assert (status, out) == (1, "")
    lines = err.splitlines()
    assert lines[1] == (
        "  note       the risk test did not run. Examples: 5; distinct groups: 2; "
        "repeated groups: 1; examples without a group: 2."
    )
    assert lines[2] == "  note       {}.".format(REQUIREMENT)
    # Coverage was not requested: nothing to warn about.
    assert lines[3:] == [FAILED_LINE]


def test_fifty_eight_independent_examples_name_the_59_they_need(capsys, folder):
    stored, lines = _replay_calibrate(capsys, folder, "calibrate-58-examples", "independent_58")
    assert CLI_1_1_0["calibrate-58-examples"]["status"] == 1
    assert lines == [
        stored[0],
        "  note       {}. This run has n=58.".format(REQUIREMENT),
        "  note       the most conservative candidate threshold is 1.0; unfaithful "
        "examples it accepted: 0.",
        COVERAGE_WARNING,
        stored[1],
    ]
    assert "n=58" in stored[0] and stored[1] == FAILED_LINE


def test_unfaithful_examples_at_the_top_score_are_counted(capsys, folder):
    # Seventy independent examples, more than the 59, and the risk test still
    # fails: four unfaithful ones score 1.0, which every threshold accepts.
    examples = [
        {"score": 1.0 if i < 4 else 0.5 + i / 200, "faithful": i >= 4, "group": "leaf-{}".format(i)}
        for i in range(70)
    ]
    status, out, err = _calibrate(capsys, folder, examples, "--method", "risk")
    assert (status, out) == (1, "")
    lines = err.splitlines()
    assert lines[0].startswith("Risk calibration failed: no threshold could be certified")
    assert lines[1:] == [
        "  note       {}. This run has n=70.".format(REQUIREMENT),
        "  note       the most conservative candidate threshold is 1.0; unfaithful "
        "examples it accepted: 4.",
        FAILED_LINE,
    ]
    # The levels the user set are the ones named.
    status, _, err = _calibrate(
        capsys, folder, examples[4:14], "--method", "risk", "--alpha", "0.1", "--delta", "0.2"
    )
    assert status == 1
    assert _required_examples(0.1, 0.2) == 16
    assert (
        "alpha=0.1 and delta=0.2 need at least 16 independent examples, and more when "
        "some accepted examples are unfaithful. This run has n=10."
    ) in err


def test_the_coverage_warning_needs_a_coverage_threshold_and_a_failed_risk_part(capsys, folder):
    few = corpus.calibration_examples("independent_58")[:5]
    # Both parts fail: there is no coverage threshold to mistake for a certificate.
    status, out, err = _calibrate(capsys, folder, few)
    assert (status, out) == (1, "")
    assert "Coverage calibration failed" in err and "WARNING" not in err
    assert "This run has n=5." in err
    assert err.splitlines()[-1] == (
        "gtrex calibrate: risk and coverage calibration failed; exit status 1"
    )
    # Coverage alone was asked for: the 1.1.0 output, nothing on stderr.
    stored = CLI_1_1_0["calibrate-coverage-only"]
    assert (stored["status"], stored["stderr"]) == (0, "")
    _write_jsonl(folder / "labelled.jsonl", corpus.calibration_examples("independent_59"))
    assert _run(capsys, stored["argv"]) == (0, stored["stdout"], "")


def test_the_new_lines_go_to_stderr_when_the_report_goes_to_stdout(capsys, folder):
    _write_jsonl(folder / "labelled.jsonl", corpus.calibration_examples("independent_58"))
    status, out, err = _run(capsys, ["calibrate", "labelled.jsonl", "-o", "-"])
    assert status == 1
    # stdout is the report and nothing else.
    report = json.loads(out)
    assert report["status"] == {"risk": "failed", "coverage": "ok"}
    assert sorted(report) == sorted(
        json.loads(CLI_1_1_0["calibrate-58-examples"]["output:report.json"])
    )
    for needle in ("at least 59 independent examples", "This run has n=58.", COVERAGE_WARNING):
        assert needle in err and needle not in out


def test_a_passing_calibration_prints_no_new_line(capsys, folder):
    for run, kind in (
        ("calibrate", "independent_59"),
        ("calibrate-five-decimals", "independent_59_five_decimals"),
        ("calibrate-mixed-labels-compare", "mixed_120"),
    ):
        stored, lines = _replay_calibrate(capsys, folder, run, kind)
        assert CLI_1_1_0[run]["status"] == 0
        assert lines == stored == []


def test_allowed_repeated_groups_give_an_uncertified_result_and_exit_0(capsys, folder):
    stored, lines = _replay_calibrate(
        capsys, folder, "calibrate-allow-repeated-groups", "paired_groups_60"
    )
    assert "--allow-repeated-groups" in CLI_1_1_0["calibrate-allow-repeated-groups"]["argv"]
    assert CLI_1_1_0["calibrate-allow-repeated-groups"]["status"] == 0
    assert lines == stored == [
        "  WARNING    repeated groups were allowed, so the examples are not independent "
        "and the guarantee above does not hold."
    ]
    report = json.loads(_read_text(folder / "report.json"))
    assert report["status"] == {"risk": "ok", "coverage": "ok"}
    assert report["risk"]["guarantee_status"] == "uncertified"
    assert report["risk"]["guarantee"].startswith("NOT CERTIFIED")
    assert report["risk"]["assumptions"]["group_check"] == "bypassed"
    assert report["coverage"]["guarantee_status"] == "conditional"
    # The flag does not make a small set pass: twelve examples of one group
    # are tested, fail, and are told how many the levels need.
    _write_jsonl(folder / "labelled.jsonl", corpus.calibration_examples("one_group_12"))
    status, _, err = _run(capsys, ["calibrate", "labelled.jsonl", "--allow-repeated-groups"])
    assert status == 1
    assert "the risk test did not run" not in err
    assert "at least 59 independent examples" in err and "This run has n=12." in err


def test_a_level_too_small_to_count_for_still_exits_1(capsys, folder):
    with pytest.raises(OverflowError):
        _required_examples(1e-320, 0.05)
    _write_jsonl(folder / "labelled.jsonl", corpus.calibration_examples("independent_58"))
    status, _, err = _run(
        capsys, ["calibrate", "labelled.jsonl", "--method", "risk", "--alpha", "1e-320"]
    )
    assert status == 1
    assert "need more independent examples than can be counted, and more when" in err
    assert err.splitlines()[-1] == FAILED_LINE


# --------------------------------------------------------------------------
# gtrex repair --changes: a word-level record of what a repair changed
# --------------------------------------------------------------------------

CHANGE_KEYS = [
    "class", "added", "dropped", "replaced", "interior_fill", "numeric_punctuation_changed",
]


def _record(kind, added=(), dropped=(), replaced=(), interior_fill=False, numeric=False):
    """A change record, written out in full."""
    return {
        "class": kind,
        "added": list(added),
        "dropped": list(dropped),
        "replaced": [[list(old), list(new)] for old, new in replaced],
        "interior_fill": interior_fill,
        "numeric_punctuation_changed": numeric,
    }


#: Nothing to read first: the same words, the same signs and separators.
SAME_TOKENS = _record("same_tokens")
#: The module; ``gtrex.repair`` itself is the function of that name.
repair_module = importlib.import_module("gtrex.repair")


def test_word_changes_is_exported():
    assert gtrex.word_changes is word_changes
    assert repair_module.word_changes is word_changes
    assert "word_changes" in gtrex.__all__
    assert list(inspect.signature(word_changes).parameters) == ["claim", "stored"]


@pytest.mark.parametrize(("claim", "stored", "expected"), [
    ("The kiln is fired twice a week.", "The kiln is fired twice a week!", SAME_TOKENS),
    ("The kiln is fired twice a week.", "The kiln is fired twice a week in winter.",
     _record("adds_only", added=["in", "winter"])),
    ("The old kiln is fired twice a week.", "kiln is fired twice a week",
     _record("drops_only", dropped=["the", "old"])),
    ("The kiln is fired twice a week.", "The kiln is fired once a week.",
     _record("mixed", replaced=[(["twice"], ["once"])])),
    # Words gained and words lost, with nothing replaced, are mixed too.
    ("The old kiln is fired twice a week.", "The kiln is fired twice a week in winter.",
     _record("mixed", added=["in", "winter"], dropped=["old"])),
    # Two replaced runs are kept apart, in order, each with all its words.
    ("The kiln is fired twice a week by the apprentice.",
     "The oven is fired twice a week by two older hands.",
     _record("mixed", replaced=[(["kiln"], ["oven"]), (["the", "apprentice"],
                                                       ["two", "older", "hands"])])),
])
def test_one_pair_for_each_class(claim, stored, expected):
    record = word_changes(claim, stored)
    assert record == expected
    assert list(record) == CHANGE_KEYS
    assert type(record["interior_fill"]) is bool
    assert type(record["numeric_punctuation_changed"]) is bool
    # Plain lists and strings: the record goes into a JSON line as it is.
    assert json.loads(json.dumps(record)) == record


def test_the_same_words_in_another_order_are_mixed():
    # A clause moved to the other end.
    assert word_changes(
        "twice a week the kiln is fired", "the kiln is fired twice a week"
    ) == _record("mixed", added=["twice", "a", "week"], dropped=["twice", "a", "week"])
    # The same, with words that occur twice on each side.
    claim, stored = "the bell rings and the bell stops", "the bell stops and the bell rings"
    assert sorted(claim.split()) == sorted(stored.split())
    assert word_changes(claim, stored) == _record(
        "mixed", added=["the", "bell", "stops", "and"], dropped=["and", "the", "bell", "stops"]
    )


#: Four lines of an invented set of watch rules, repeated in no regular order.
WATCH_LINES = {
    "a": "the lamp is trimmed at dusk",
    "b": "the log is signed by the keeper",
    "c": "the lens is wiped with a dry cloth",
    "d": "and the stair is swept before the watch",
}
WATCH_ORDER = "abacbdacdbcadbbcadcabdcbadcdabcbdacdab"
#: What the stored text says at five of the 38 places.
WATCH_EDITS = {
    7: "the lens is wiped with a cloth",
    11: "the lamp is trimmed and filled at dusk",
    20: "the log is signed by the mate",
    24: "the lamp is never trimmed at dusk",
    32: "and the stair is swept",
}


def test_a_long_repetitive_quotation_gives_the_exact_ordered_runs():
    lines = [WATCH_LINES[letter] for letter in WATCH_ORDER]
    claim = ", ".join(lines) + "."
    stored = ", ".join(WATCH_EDITS.get(place, line) for place, line in enumerate(lines)) + "."
    left, right = (text.replace(",", "").rstrip(".").split() for text in (claim, stored))
    assert (len(left), len(right)) == (274, 273)
    # Every word of the claim occurs at least nine times.
    assert min(left.count(word) for word in set(left)) >= 9

    assert word_changes(claim, stored) == _record(
        "mixed",
        added=["and", "filled", "never"],
        dropped=["dry", "before", "the", "watch"],
        replaced=[(["keeper"], ["mate"])],
        interior_fill=True,
    )
    # difflib's automatic junk heuristic, left on, calls every recurring word of
    # a quotation this long noise and does not find these five runs.
    runs = ["delete", "insert", "replace", "insert", "delete"]
    for autojunk, found in ((False, True), (True, False)):
        matcher = difflib.SequenceMatcher(None, left, right, autojunk=autojunk)
        tags = [opcode[0] for opcode in matcher.get_opcodes() if opcode[0] != "equal"]
        assert (tags == runs) is found


@pytest.mark.parametrize(("claim", "stored"), [
    # Curled marks and long dashes, capitals, runs of spaces.
    ("The potter\u2019s wheel \u2014 the \u201cBig One\u201d \u2014 turns",
     "the potter's   wheel - the \"big one\" - TURNS"),
    # A line break, a tab, a no-break space.
    ("the fired\npots\tcool on\u00a0the rack", "the fired pots cool on the rack"),
    # A curled apostrophe inside a word, and a trademark sign after one.
    ("Glazeworks\u2122 jars don\u2019t chip", "Glazeworks jars don't chip"),
    ("Glazeworks\u00ae jars", "Glazeworks jars"),
    # The same signs written as entities.
    ("Glazeworks&trade; jars &amp; lids don&rsquo;t chip", "Glazeworks jars & lids don't chip"),
    # A soft hyphen and a zero-width space inside a word.
    ("un\u00adglazed pots and stone\u200bware", "unglazed pots and stoneware"),
    # Compatibility forms: full-width letters and digits, a ligature.
    ("\uff46\uff49\uff52\uff45\uff44 \uff13\uff10 pots, \ufb01ve cracked",
     "fired 30 pots, five cracked"),
    # Marks, dots and final punctuation at the edges are not words.
    ("\u201cThe kiln is fired twice a week.\u201d", "The kiln is fired twice a week"),
    ("... the kiln is fired twice a week ...", "The kiln is fired twice a week."),
    ("'the kiln is fired twice a week\u2026'", "The kiln is fired twice a week;"),
    # Case is folded, not lowered: a sharp s is a double s in capitals.
    ("the kiln on Stra\u00dfe nine", "THE KILN ON STRASSE NINE"),
    # An accent written as a letter and a combining mark, and as one letter.
    ("the cafe\u0301 by the kiln", "the caf\u00e9 by the kiln"),
    ("the CAFE\u0301 by the kiln", "the caf\u00e9 by the kiln"),
])
def test_typography_case_and_spacing_are_not_changes(claim, stored):
    assert claim != stored
    assert word_changes(claim, stored) == SAME_TOKENS
    assert word_changes(stored, claim) == SAME_TOKENS


def test_an_apostrophe_inside_a_word_belongs_to_it():
    assert word_changes("the potter's wheel", "the potters wheel") == _record(
        "mixed", replaced=[(["potter's"], ["potters"])]
    )
    assert word_changes("the potters' wheel", "the potters wheel") == SAME_TOKENS
    assert word_changes("'tis the potter's wheel", "tis the potter\u2019s wheel") == SAME_TOKENS


@pytest.mark.parametrize(("claim", "stored", "old", "new"), [
    # Devanagari: the vowel sign after the first letter is another one.
    ("\u0915\u0940 \u0928\u093e\u0935", "\u0915\u0947 \u0928\u093e\u0935",
     "\u0915\u0940", "\u0915\u0947"),
    # Thai: the two words differ in the tone mark alone.
    ("\u0e44\u0e21\u0e49 \u0e14\u0e35", "\u0e44\u0e21\u0e48 \u0e14\u0e35",
     "\u0e44\u0e21\u0e49", "\u0e44\u0e21\u0e48"),
    # An accent, written either way, against none.
    ("the cafe by the kiln", "the caf\u00e9 by the kiln", "cafe", "caf\u00e9"),
    ("the cafe by the kiln", "the cafe\u0301 by the kiln", "cafe", "caf\u00e9"),
    # Pointed Hebrew against the same word without points: one word, not three.
    ("\u05e9\u05b8\u05c1\u05dc\u05d5\u05b9\u05dd", "\u05e9\u05dc\u05d5\u05dd",
     "\u05e9\u05b8\u05c1\u05dc\u05d5\u05b9\u05dd", "\u05e9\u05dc\u05d5\u05dd"),
    # A capital dotted I folds to an i and a combining dot: still one word.
    ("\u0130stanbul", "istanbul", "i\u0307stanbul", "istanbul"),
])
def test_a_combining_mark_belongs_to_its_word(claim, stored, old, new):
    # A mark that changes the word must show as a replaced word.  Read as a
    # word boundary it would be dropped, and the record would say that the two
    # texts have the same words.
    assert word_changes(claim, stored) == _record("mixed", replaced=[([old], [new])])
    assert word_changes(stored, claim) == _record("mixed", replaced=[([new], [old])])
    assert word_changes(claim, claim.upper()) == SAME_TOKENS


@pytest.mark.parametrize(("claim", "stored"), [
    # Brackets that mark a negative amount.
    ("(1,234)", "1,234"),
    ("a loss of (1,234) crowns", "a loss of 1,234 crowns"),
    ("($5)", "$5"),
    ("(5%)", "5%"),
    ("( $ 12.5 % )", "$12.5%"),
    # A minus sign, also as the minus character and before a currency sign.
    ("-5%", "5%"),
    ("\u22125%", "5%"),
    ("-$5 million", "$5 million"),
    ("-.5 points", ".5 points"),
    ("rose 5% and then fell -5%", "rose 5% and then fell 5%"),
    # The sign moved from one of two equal figures to the other.
    ("from -3 to 3", "from 3 to -3"),
    # Another separator inside the figure.
    ("1,234", "1.234"),
    ("3.5 tonnes", "3,5 tonnes"),
    # In brackets, the currency or percent sign may stand on either side.
    ("(25 \u20ac)", "25 \u20ac"),
    ("(25\u20ac)", "25\u20ac"),
    ("a float of (25 \u20ac) in the till", "a float of 25 \u20ac in the till"),
    ("(\u20ac 25 %)", "\u20ac 25 %"),
    ("(25 % )", "25 %"),
    # With spaces elsewhere in the pair, a sign or a separator that is gone
    # or is another one still counts.
    ("wood -6 g", "wood  6 g"),
    ("cost -\u20ac8", "cost \u20ac 8"),
    ("case 15,240", "case 15. 240"),
    ("rooms 3, 5 and 7", "rooms 3.5 and 7"),
    ("a .5 share", "a 5 share"),
    ("-15, 240 crowns", "15,240 crowns"),
    ("(15, 240) crowns", "15,240 crowns"),
    # A full stop or a letter before the sign makes it a hyphen; after a
    # space, a comma or a colon it is a minus.
    ("no.-3", "no -3"),
    ("no.-3", "no: -3"),
    ("shelf-5", "shelf, -5"),
])
def test_another_sign_or_separator_on_a_shared_figure_is_flagged(claim, stored):
    expected = _record("same_tokens", numeric=True)
    assert word_changes(claim, stored) == expected
    assert word_changes(stored, claim) == expected


@pytest.mark.parametrize(("claim", "stored"), [
    # Spacing alone.
    ("$ 349.4", "$349.4"),
    ("13.0 %", "13.0%"),
    ("2023-2024", "2023 - 2024"),
    ("(1,234)", "( 1,234 )"),
    ("( $5 )", "($5)"),
    # A dash between two years or two pages is a range, not a sign.
    ("2023\u20132024", "2023-2024"),
    ("pages 5-7", "pages 5 - 7"),
    # A hyphen after a letter is not a sign either.
    ("kiln-2 and shelf_3", "kiln 2 and shelf 3"),
    # The same sign in another spelling.
    ("-5%", "\u22125%"),
    ("-$5 million", "\u2212$5 million"),
    ("kiln_-2 and no.-3", "kiln_2 and no. 3"),
    # Brackets around words, not around the figure alone.
    ("(5 crates)", "5 crates"),
    ("(see table 5)", "see table 5"),
    ("(25 \u20ac each)", "25 \u20ac each"),
    # One currency sign and one percent sign, no more.
    ("(\u20ac5 $)", "\u20ac5 $"),
    ("(5 %%)", "5 %%"),
    # A bracketed amount with its currency sign on the other side.
    ("(25\u20ac)", "(\u20ac25)"),
    ("(25 \u20ac)", "( \u20ac 25 )"),
    # A space next to a comma or a point between two figures.
    ("items 1, 2 and 3", "items 1,2 and 3"),
    ("in 2023, 2024", "in 2023,2024"),
    ("section 3. 5 crates", "section 3.5 crates"),
    ("case 15,240", "case 15, 240"),
    ("Items 1 , 2 and 3.", "items 1,2 and 3"),
    # A comma between two figures that stay two figures.
    ("in 2023, 2024", "in 2023 2024"),
    ("(15, 240)", "15, 240"),
    # A space next to a minus sign.
    ("wood -6 g", "wood - 6 g"),
    ("cost -\u20ac8", "cost -\u20ac 8"),
    ("Wood -6 g.", "wood - 6 g"),
    ("kiln -2", "kiln-2"),
    ("(-5)", "( - 5 )"),
])
def test_spacing_ranges_and_hyphens_are_not_flagged(claim, stored):
    assert word_changes(claim, stored) == SAME_TOKENS
    assert word_changes(stored, claim) == SAME_TOKENS


def test_texts_that_differ_in_white_space_alone_never_set_the_flag():
    # Whatever the spaces do to the figures: join a point to one, part a
    # minus from one, split one at its comma.
    for claim, stored in (
        ("ratio .5 held", "ratio.5 held"),
        ("ends. 5 crates", "ends .5 crates"),
        ("- 1,234 . 5 (6) -7", "-1, 234.5 ( 6 ) - 7"),
        ("1 234 crowns", "1234 crowns"),
    ):
        assert "".join(claim.split()) == "".join(stored.split())
        assert word_changes(claim, stored)["numeric_punctuation_changed"] is False
        assert word_changes(stored, claim)["numeric_punctuation_changed"] is False


def test_a_substitution_that_loses_the_brackets_of_an_amount_is_flagged(capsys, folder):
    # Through the command: the claim gives the amount in brackets, the source
    # does not, and the repair stores the words of the source.
    source = (
        "Notes from the autumn fair. The float left in the cider stall till was 40 \u20ac "
        "when the gates shut, and the stall keeper signed for it."
    )
    claim = "The float left in the cider stall till was (40 \u20ac) when the gates were shut."
    _write_jsonl(folder / "till.jsonl", [{"id": "till", "claim": claim, "source": source}])
    status, _, _ = _run(capsys, ["repair", "till.jsonl", "--changes", "-o", "till-out.jsonl"])
    assert status == 0
    (record,) = _records((folder / "till-out.jsonl").read_bytes())
    assert record["gtrex"]["action"] == "substituted"
    assert "(" not in record["claim"] and "40 \u20ac" in record["claim"]
    assert record["gtrex"]["changes"] == word_changes(claim, record["claim"])
    assert record["gtrex"]["changes"]["numeric_punctuation_changed"] is True


def test_the_sign_flag_reads_only_figures_both_texts_share():
    # With other changes around it, a shared figure is still compared.
    assert word_changes(
        "A loss of (1,234) crowns in the first year.",
        "a net loss of 1,234 crowns in the first year",
    ) == _record("adds_only", added=["net"], interior_fill=True, numeric=True)
    # A figure that is not shared is a replaced word, not a sign change.
    assert word_changes("a loss of (1,234) crowns", "a loss of 1,250 crowns") == _record(
        "mixed", replaced=[(["234"], ["250"])]
    )
    # A separator that joins or splits the words is in the lists already.
    assert word_changes("1,234 crates", "1234 crates") == _record(
        "mixed", replaced=[(["1", "234"], ["1234"])]
    )


@pytest.mark.parametrize(("claim", "stored", "added", "interior_fill"), [
    # A qualifier inside the sentence.
    ("The kiln is fired twice a week.", "The kiln is usually fired twice a week.",
     ["usually"], True),
    ("The kiln is fired twice a week.", "The kiln is not, as a rule, fired twice a week.",
     ["not", "as", "a", "rule"], True),
    # A table row that gains a figure in the middle.
    ("Stoneware 120 140", "Stoneware    120    131    140", ["131"], True),
    ("Stoneware 2021 1,250 2,410", "Stoneware 2021 1,250 1,900 2,410", ["1", "900"], True),
    # Words gained at an edge only.
    ("kiln is fired twice", "The kiln is fired twice", ["the"], False),
    ("The kiln is fired", "The kiln is fired twice a week", ["twice", "a", "week"], False),
    ("kiln is fired", "The kiln is fired twice", ["the", "twice"], False),
    # At an edge and inside.
    ("kiln is fired", "The kiln is seldom fired", ["the", "seldom"], True),
])
def test_words_gained_between_shared_runs_are_an_interior_fill(
    claim, stored, added, interior_fill
):
    assert word_changes(claim, stored) == _record(
        "adds_only", added=added, interior_fill=interior_fill
    )


def test_a_replaced_or_dropped_word_is_not_an_interior_fill():
    assert word_changes("fired twice a week", "fired once a week")["interior_fill"] is False
    assert word_changes("fired twice a week", "fired a week") == _record(
        "drops_only", dropped=["twice"]
    )
    # With a word dropped elsewhere, a word gained inside still counts.
    assert word_changes("the old kiln is fired", "the kiln is seldom fired") == _record(
        "mixed", added=["seldom"], dropped=["old"], interior_fill=True
    )


def test_every_comparison_turns_the_junk_heuristic_off(monkeypatch):
    calls = []
    matcher = difflib.SequenceMatcher

    def recording(*arguments, **options):
        calls.append((arguments, options))
        return matcher(*arguments, **options)

    # Only the name `difflib` inside gtrex.repair is replaced.
    monkeypatch.setattr(
        repair_module, "difflib", types.SimpleNamespace(SequenceMatcher=recording)
    )
    record = word_changes(
        "A loss of (1,234) crowns in 3 years, they said.", "a net loss of 1,234 crowns"
    )
    assert record == _record(
        "mixed", added=["net"], dropped=["in", "3", "years", "they", "said"],
        interior_fill=True, numeric=True,
    )
    # One comparison of the words and one of the figures.
    assert calls == [
        ((None, ["a", "loss", "of", "1", "234", "crowns", "in", "3", "years", "they", "said"],
          ["a", "net", "loss", "of", "1", "234", "crowns"]), {"autojunk": False}),
        ((None, ["1,234", "3"], ["1,234"]), {"autojunk": False}),
    ]


def test_equal_lists_are_not_given_to_the_matcher(monkeypatch):
    # With the junk heuristic off, the matcher's time grows with the square of
    # how often a token recurs.  Two equal lists have nothing to align, and
    # the most common record, the same words in the same order, must not pay
    # for a comparison.
    def refuse(*arguments, **options):
        raise AssertionError("a matcher was built for two equal lists")

    monkeypatch.setattr(
        repair_module, "difflib", types.SimpleNamespace(SequenceMatcher=refuse)
    )
    column = " ".join(["0"] * 20000)
    assert word_changes(column, column.replace(" ", "\n")) == SAME_TOKENS
    assert word_changes("Fired 30 Pots.", "fired 30 pots") == SAME_TOKENS
    assert word_changes("", "...") == SAME_TOKENS
    # Equal figures are compared one by one, and a sign is still seen.
    assert word_changes("a loss of (1,234) crowns", "a loss of 1,234 crowns") == _record(
        "same_tokens", numeric=True
    )
    assert word_changes("from -3 to 3", "from 3 to -3") == _record("same_tokens", numeric=True)
    # Equal words, other figures: the separator rule needs no matcher either.
    assert word_changes("1,234 crowns", "1.234 crowns") == _record("same_tokens", numeric=True)


def test_repair_has_a_changes_flag_that_is_off_by_default(capsys):
    assert build_parser().parse_args(["repair", "claims.jsonl"]).changes is False
    assert build_parser().parse_args(["repair", "claims.jsonl", "--changes"]).changes is True
    with pytest.raises(SystemExit) as stop:
        main(["repair", "--help"])
    assert stop.value.code == 0
    printed = " ".join(capsys.readouterr().out.split())
    assert "[--changes]" in printed
    assert "It orders a review and certifies nothing" in printed
    # The flag belongs to `gtrex repair` alone.
    for command in ("verify", "sensitivity", "calibrate"):
        with pytest.raises(SystemExit) as stop:
            main([command, "claims.jsonl", "--changes"])
        assert stop.value.code == 2
        assert "unrecognized arguments: --changes" in capsys.readouterr().err


def test_the_short_form_of_calibration_that_1_1_0_accepted_still_parses(capsys, folder):
    # argparse accepts any prefix of an option that fits one option only.  Under
    # 1.1.0 `--c` fitted --calibration alone; --changes starts with it too.
    for spelling in ("--c", "--ca", "--calib", "--calibration"):
        arguments = build_parser().parse_args(["repair", "claims.jsonl", spelling, "report.json"])
        assert (arguments.calibration, arguments.changes) == ("report.json", False)
    for spelling in ("--ch", "--change", "--changes"):
        arguments = build_parser().parse_args(["repair", "claims.jsonl", spelling])
        assert (arguments.calibration, arguments.changes) == (None, True)
    arguments = build_parser().parse_args(
        ["repair", "claims.jsonl", "--c", "report.json", "--changes"]
    )
    assert (arguments.calibration, arguments.changes) == ("report.json", True)

    # The short form is not listed, and it is the same option to the command.
    with pytest.raises(SystemExit):
        main(["repair", "--help"])
    printed = capsys.readouterr().out
    assert "--calibration CALIBRATION" in printed
    assert "--c " not in printed and "--c]" not in printed
    _write_jsonl(folder / "claims.jsonl", MARKED_CLAIMS[:1])
    messages = []
    for spelling in ("--c", "--calibration"):
        with pytest.raises(SystemExit) as stop:
            main(["repair", "claims.jsonl", spelling, "no-such-report.json"])
        messages.append(stop.value.code)
    assert messages[0] == messages[1]
    assert messages[0].startswith("no-such-report.json: cannot read: ")
    with pytest.raises(SystemExit, match="pass --threshold or --calibration, not both"):
        main(["repair", "claims.jsonl", "--threshold", "0.9", "--c", "no-such-report.json"])


#: The four runs of the replay lock that write a repair output and a manifest.
REPAIR_RUNS_1_1_0 = (
    "repair", "repair-threshold-0.9", "repair-annotate", "repair-salvage-drop-rejected",
)


def _without_changes(raw):
    """A repair output with every ``changes`` member cut out, and their number.

    Only the bytes of the member are removed, and no line is written again:
    it is the last member of the ``gtrex`` object, which ends the line.  Every
    other byte of the output, line ends included, is left as the command wrote
    it.
    """
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    lines, deleted = [], 0
    for line in raw.split(newline):
        if line:
            changes = json.loads(line.decode("utf-8"))["gtrex"].get("changes")
            if changes is not None:
                member = ', "changes": ' + json.dumps(changes, ensure_ascii=False)
                end = (member + "}}").encode("utf-8")
                assert line.endswith(end)
                line = line[: -len(end)] + b"}}"
                deleted += 1
        lines.append(line)
    return newline.join(lines), deleted


def _records(raw):
    return [json.loads(line) for line in raw.decode("utf-8").splitlines()]


@pytest.mark.parametrize("run", REPAIR_RUNS_1_1_0)
def test_deleting_the_changes_objects_gives_the_output_of_1_1_0(
    capsys, folder, replay_claims, run
):
    stored = CLI_1_1_0[run]
    argv = stored["argv"]
    assert argv[:2] == ["repair", "claims.jsonl"]
    assert argv[-4:] == ["-o", "out.jsonl", "--manifest", "manifest.json"]
    assert "--changes" not in argv

    # Without the flag: the records, the manifest and the summary of 1.1.0.
    status, out, err = _run(capsys, argv)
    assert (status, out) == (stored["status"], stored["stdout"]) == (0, "")
    assert make_golden.mask_text(err) == stored["stderr"]
    plain = (folder / "out.jsonl").read_bytes()
    manifest = (folder / "manifest.json").read_bytes().decode("utf-8")
    assert make_golden._jsonl_record(plain.decode("utf-8")) == stored["output:out.jsonl"]
    assert make_golden.mask_text(manifest) == stored["output:manifest.json"]
    assert _without_changes(plain) == (plain, 0)

    # With the flag: the same bytes once every `changes` object is deleted.
    status, out, flagged_err = _run(capsys, [*argv, "--changes"])
    assert (status, out) == (0, "")
    flagged = (folder / "out.jsonl").read_bytes()
    flagged_manifest = (folder / "manifest.json").read_bytes().decode("utf-8")
    stripped, deleted = _without_changes(flagged)
    assert stripped == plain
    assert make_golden._jsonl_record(stripped.decode("utf-8")) == stored["output:out.jsonl"]
    # The manifest (apart from its time stamp) and the printed summary are the same.
    assert make_golden.mask_text(flagged_manifest) == stored["output:manifest.json"]
    before, after = json.loads(manifest), json.loads(flagged_manifest)
    assert before.pop("generated_utc") and after.pop("generated_utc")
    assert after == before and list(after) == list(before)
    assert "changes" not in flagged_manifest
    assert flagged_err == err

    # Actions, stages, stored texts, thresholds and identifiers, record by record.
    rewritten = 0
    for with_flag, without in zip(_records(flagged), _records(plain), strict=True):
        verdict, reference = with_flag["gtrex"], without["gtrex"]
        assert with_flag["id"] == without["id"] and with_flag["claim"] == without["claim"]
        for key in ("action", "stage", "accepted", "grounded", "changed", "before", "after"):
            assert verdict[key] == reference[key]
        for key in ("threshold", "threshold_source", "alignment", "salvage"):
            assert verdict.get(key) == reference.get(key)
        assert ("changes" in verdict) is reference["changed"]
        assert "changes" not in reference
        if "changes" in verdict:
            rewritten += 1
            assert list(verdict) == [*reference, "changes"]
            assert verdict["changes"] == word_changes(
                verdict["claim_original"], with_flag["claim"]
            )
            assert verdict["action"] in {"normalized", "substituted", "salvaged"}
        else:
            assert list(verdict) == list(reference)
    assert deleted == rewritten == after["repairs"]["changed"]
    if run == "repair-annotate":
        # Nothing is rewritten, so the flag adds nothing at all.
        assert rewritten == 0 and flagged == plain
    else:
        assert rewritten > 0 and flagged != plain


#: An invented notice, with one table row.
SEED_HALL = (
    "The seed library opens on the first Saturday of each month. "
    "Members may borrow up to 12 packets a season, and no packet leaves the hall "
    "without a label. Returned seed is dried for 3 weeks before it is shelved. "
    "The hall\u2019s stove is lit only when the frost holds past noon.\n"
    "Borlotti bean    2021    140    131    165\n"
    "Every visitor signs the green book, and the warden counts the trays at dusk.\n"
)
SEED_CLAIMS = {
    "verbatim": "The seed library opens on the first Saturday of each month.",
    "capitals": "THE SEED LIBRARY OPENS ON THE FIRST SATURDAY OF EACH MONTH.",
    "straight-apostrophe": "The hall's stove is lit only when the frost holds past noon.",
    "words-left-out": (
        "Members may borrow up to 12 packets, and no packet leaves the hall without a label."
    ),
    "word-replaced": "Returned seed is dried for 3 weeks before it gets shelved.",
    "row-figure-left-out": "Borlotti bean 2021 131 165",
    "extra-words": (
        "As the notice says, every visitor signs the green book, and the warden counts "
        "the trays at dusk."
    ),
    "spliced": (
        "The seed library opens on the first Saturday of each month ... and the roof "
        "was mended in spring."
    ),
    "changed-figure": (
        "Members may borrow up to 15 packets a season, and no packet leaves the hall "
        "without a label."
    ),
    "absent": "The orchard gate is locked by the miller on feast days.",
}
#: The action of each claim with fragment salvage on, and the class of its record.
SEED_OUTCOMES = {
    "verbatim": ("accepted", None),
    "capitals": ("normalized", "same_tokens"),
    "straight-apostrophe": ("normalized", "same_tokens"),
    "words-left-out": ("substituted", "adds_only"),
    "word-replaced": ("substituted", "mixed"),
    "row-figure-left-out": ("substituted", "adds_only"),
    "extra-words": ("substituted", "drops_only"),
    "spliced": ("salvaged", "drops_only"),
    "changed-figure": ("rejected", None),
    "absent": ("rejected", None),
}


@pytest.fixture
def seed_claims(folder):
    return _write_jsonl(folder / "seed.jsonl", [
        {"id": name, "claim": claim, "source": SEED_HALL}
        for name, claim in SEED_CLAIMS.items()
    ])


def test_a_record_is_attached_to_every_rewritten_claim_and_to_no_other(capsys, seed_claims):
    status, out, _ = _run(
        capsys, ["repair", seed_claims.name, "--salvage", "longest_grounded", "--changes"]
    )
    assert status == 0
    records = {record["id"]: record for record in map(json.loads, out.splitlines())}
    assert {
        name: (record["gtrex"]["action"], record["gtrex"].get("changes", {}).get("class"))
        for name, record in records.items()
    } == SEED_OUTCOMES
    for record in records.values():
        verdict = record["gtrex"]
        rewritten = verdict["action"] in {"normalized", "substituted", "salvaged"}
        assert ("changes" in verdict) is rewritten is verdict["changed"]
        if rewritten:
            # The last key, and the claim as given against the stored text.
            assert list(verdict)[-1] == "changes"
            assert list(verdict["changes"]) == CHANGE_KEYS
            assert verdict["changes"] == word_changes(SEED_CLAIMS[record["id"]], record["claim"])
            assert verdict["claim_original"] == SEED_CLAIMS[record["id"]]

    def changes(name):
        return records[name]["gtrex"]["changes"]

    assert changes("capitals") == changes("straight-apostrophe") == SAME_TOKENS
    assert records["straight-apostrophe"]["claim"] == (
        "The hall\u2019s stove is lit only when the frost holds past noon."
    )
    assert changes("words-left-out") == _record(
        "adds_only", added=["a", "season"], interior_fill=True
    )
    assert changes("row-figure-left-out") == _record(
        "adds_only", added=["140"], interior_fill=True
    )
    assert changes("word-replaced") == _record("mixed", replaced=[(["gets"], ["is"])])
    assert changes("extra-words") == _record(
        "drops_only", dropped=["as", "the", "notice", "says"]
    )
    assert changes("spliced") == _record(
        "drops_only", dropped=["and", "the", "roof", "was", "mended", "in", "spring"]
    )
    # A rejection that reached the guards carries its located span and no record.
    refused = records["changed-figure"]["gtrex"]
    assert (refused["stage"], "alignment" in refused) == ("numeric_guard", True)


def test_no_record_on_an_annotation_or_when_rejections_are_dropped(capsys, seed_claims):
    # annotate keeps every claim as given: located spans, salvage evidence, no record.
    status, out, _ = _run(capsys, [
        "repair", seed_claims.name, "--repair-mode", "annotate",
        "--salvage", "longest_grounded", "--changes",
    ])
    assert status == 0
    verdicts = {
        record["id"]: record["gtrex"] for record in map(json.loads, out.splitlines())
    }
    assert sorted({verdict["action"] for verdict in verdicts.values()}) == [
        "accepted", "annotated", "rejected",
    ]
    assert verdicts["words-left-out"]["stage"] == "alignment"
    assert verdicts["spliced"]["stage"] == "fragment_salvage"
    assert not any(verdict["changed"] for verdict in verdicts.values())
    assert '"changes"' not in out

    # --drop-rejected and --changes together: the rejections go, the records stay.
    status, out, _ = _run(capsys, [
        "repair", seed_claims.name, "--threshold", "0.9", "--drop-rejected", "--changes",
    ])
    assert status == 0
    kept = {record["id"]: record["gtrex"] for record in map(json.loads, out.splitlines())}
    assert {name: "changes" in verdict for name, verdict in kept.items()} == {
        "verbatim": False,
        "capitals": True,
        "straight-apostrophe": True,
        "words-left-out": True,
        "word-replaced": True,
        "row-figure-left-out": True,
    }
    assert all(verdict["threshold"] == 0.9 for verdict in kept.values())


def test_without_the_flag_word_changes_is_never_called(
    capsys, folder, replay_claims, seed_claims, monkeypatch
):
    def refuse(claim, stored):
        raise AssertionError("word_changes was called")

    monkeypatch.setattr(importlib.import_module("gtrex.cli"), "word_changes", refuse)
    monkeypatch.setattr(repair_module, "word_changes", refuse)

    # The command line without the flag, on the lock's claims and on these.
    stored = CLI_1_1_0["repair"]
    status, _, _ = _run(capsys, stored["argv"])
    assert status == 0
    written = (folder / "out.jsonl").read_bytes().decode("utf-8")
    assert make_golden._jsonl_record(written) == stored["output:out.jsonl"]
    status, out, _ = _run(capsys, ["repair", seed_claims.name, "--salvage", "longest_grounded"])
    assert status == 0
    assert sum(json.loads(line)["gtrex"]["changed"] for line in out.splitlines()) == 7
    assert '"changes"' not in out

    # The Python interface: a Repair and its dictionary carry no record.
    policy = dataclasses.replace(
        DEFAULT, repair_threshold=0.65, salvage_policy="longest_grounded"
    )
    results = repair_all(list(SEED_CLAIMS.values()), SEED_HALL, policy)
    assert {name: result.action for name, result in zip(SEED_CLAIMS, results, strict=True)} == {
        name: action for name, (action, _) in SEED_OUTCOMES.items()
    }
    assert sum(result.changed for result in results) == 7
    for result in results:
        assert "changes" not in result.as_dict()
        assert list(result.as_dict())[:8] == [
            "claim_original", "action", "stage", "accepted", "grounded", "changed",
            "before", "after",
        ]

    # With the flag the command does call it, on the first rewritten claim.
    with pytest.raises(AssertionError, match="word_changes was called"):
        main(["repair", seed_claims.name, "--changes"])
