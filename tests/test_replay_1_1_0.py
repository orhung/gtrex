"""The replay lock: at default settings this tree gives the outcomes of gtrex 1.1.0.

``tests/fixtures/replay_1_1_0.json`` holds what the published 1.1.0 wheel did
with the synthetic corpus in ``tests/replay/corpus.py``: every certificate
under STRICT, DEFAULT, PERMISSIVE and DEFAULT with a marker pattern, every
offset-bound check, every repair at 0.65, at 0.90 and in annotate mode, the
policy identities, the migration of historical policy files, a calibration,
and the output of every CLI command.  These tests run the same corpus through
the tree under test and compare, field by field.

The fixture is written by ``tests/replay/make_golden.py`` from the 1.1.0
wheel and never from this tree.  A failure here means a default changed: fix
the change, do not regenerate the fixture.

The tree under test is ``src`` of this repository.  When another gtrex is the
one imported (an installed release earlier on the path), the suite fails
instead of comparing that copy; set ``GTREX_REPLAY_INSTALLED=1`` to test an
installed build on purpose.
"""

import hashlib
import importlib
import json
import os
import re
import sys
import warnings
from pathlib import Path

import pytest

import gtrex
from gtrex import (
    DEFAULT,
    PERMISSIVE,
    SCHEMA_VERSION,
    SCORER_REVISION,
    STRICT,
    VERIFIER_REVISION,
    Calibration,
    Policy,
    Repairer,
)

TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
compare_versions = importlib.import_module("replay.compare_versions")
corpus = importlib.import_module("replay.corpus")
make_golden = importlib.import_module("replay.make_golden")

FIXTURE = TESTS / "fixtures" / "replay_1_1_0.json"
GOLDEN = json.loads(FIXTURE.read_text(encoding="ascii"))
EXPECTED = GOLDEN["sections"]
BASELINE_FILES = GOLDEN["baseline_files"]
REPORT_1_1_0 = BASELINE_FILES["calibration_report.json"]
NAMES = ("1.1.0", "this tree")

#: (CLI run, section and group that hold the fields behind its JSON Lines).
JSONL_RUNS = (
    ("verify", "certificates", "default"),
    ("verify-strict", "certificates", "strict"),
    ("verify-permissive", "certificates", "permissive"),
    ("verify-marked", "certificates", "default_marked"),
    ("repair", "repairs", "substitute_default_threshold"),
    ("repair-threshold-0.9", "repairs", "substitute_0.90"),
    ("repair-annotate", "repairs", "annotate_default_threshold"),
)


#: Set to 1 to run the lock against an installed gtrex instead of ``src``.
INSTALLED_ON_PURPOSE = os.environ.get("GTREX_REPLAY_INSTALLED") == "1"
SOURCE_TREE = make_golden.REPOSITORY / "src"


def _imported_from_this_tree():
    return SOURCE_TREE.resolve() in Path(gtrex.__file__).resolve().parents


def _require_the_tree_under_test():
    if _imported_from_this_tree() or INSTALLED_ON_PURPOSE:
        return
    pytest.fail(
        "gtrex {} was imported from {}, not from {}: the lock would compare that "
        "copy, not this tree. Set GTREX_REPLAY_INSTALLED=1 to test an installed "
        "build on purpose.".format(gtrex.__version__, gtrex.__file__, SOURCE_TREE),
        pytrace=False,
    )


@pytest.fixture(scope="module")
def candidate():
    """The corpus run through the tree under test."""
    print("tree under test: gtrex {} from {}".format(gtrex.__version__, gtrex.__file__))
    _require_the_tree_under_test()
    return make_golden.snapshot(baseline_files=BASELINE_FILES)["sections"]


@pytest.fixture(scope="module")
def results(candidate):
    return compare_versions.compare_snapshots(EXPECTED, candidate)


def _unequal(results, prefix=""):
    return [
        result for result in compare_versions.differences(results)
        if result["section"].startswith(prefix)
    ]


def _explain(results):
    return "\n" + compare_versions.report(results, names=NAMES, only_differences=True)


# -- the tree under test and the fixture ----------------------------------------


def test_the_tree_under_test_is_this_repository():
    # Every comparison below goes through the `candidate` fixture, which makes
    # the same check; this test says so by name.
    _require_the_tree_under_test()
    if not INSTALLED_ON_PURPOSE:
        assert _imported_from_this_tree()


def test_the_fixture_was_generated_from_the_published_1_1_0_wheel():
    baseline = GOLDEN["header"]["baseline"]
    assert baseline["package"] == "gtrex"
    assert baseline["version"] == "1.1.0"
    assert baseline["origin"] == "wheel"
    assert re.fullmatch(r"3\.\d+\.\d+", baseline["python"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", baseline["unicode"])
    assert GOLDEN["header"]["format"] == make_golden.FORMAT
    assert list(EXPECTED) == list(make_golden.SECTIONS)
    assert json.loads(REPORT_1_1_0)["gtrex_version"] == "1.1.0"
    # The header states every mask and tolerance of the comparison.
    assert GOLDEN["header"]["masks"] == list(make_golden.MASKS)
    assert len(make_golden.MASKS) == 6
    assert sum("stderr" in mask for mask in make_golden.MASKS) == 1


def test_a_baseline_is_called_wheel_only_when_its_files_are_the_published_ones(
    tmp_path, monkeypatch
):
    # The published wheel's files are pinned by digest in make_golden.py.
    assert sorted(make_golden.WHEEL_FILES) == [
        "__init__.py", "align.py", "cli.py", "conformal.py", "export_audit.py",
        "normalize.py", "policy.py", "py.typed", "repair.py", "report.py", "verify.py",
    ]
    assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in make_golden.WHEEL_FILES.values())
    # A small stand-in package: the rule is tested, not the files of this tree.
    package = tmp_path / "site" / "gtrex"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b'__version__ = "1.1.0"\n')
    (package / "policy.py").write_bytes(b"DEFAULT_REPAIR_THRESHOLD = 0.65\n")
    (package / "py.typed").write_bytes(b"")
    init = str(package / "__init__.py")
    pinned = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in package.iterdir()
    }
    monkeypatch.setattr(make_golden, "WHEEL_FILES", pinned)
    assert make_golden.wheel_differences(init) == []
    assert make_golden.wheel_origin(init) == "wheel"
    # A byte cache beside the files does not count.
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "policy.cpython-312.pyc").write_bytes(b"cache")
    assert make_golden.wheel_origin(init) == "wheel"

    # A rebuilt package whose RECORD agrees with its own changed file is not
    # the wheel: the RECORD beside the package is never consulted.
    policy = package / "policy.py"
    original = policy.read_bytes()
    policy.write_bytes(original + b"\nDEFAULT_REPAIR_THRESHOLD = 0.64\n")
    record = tmp_path / "site" / "gtrex-1.1.0.dist-info" / "RECORD"
    record.parent.mkdir()
    record.write_text(
        "".join(
            "gtrex/{},sha256={},{}\n".format(
                path.name, hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_size
            )
            for path in sorted(package.iterdir()) if path.is_file()
        ),
        encoding="utf-8",
    )
    assert make_golden.wheel_differences(init) == ["policy.py differs from the wheel's file"]
    assert make_golden.wheel_origin(init) == "source copy"
    policy.write_bytes(original)
    assert make_golden.wheel_origin(init) == "wheel"
    # A file the wheel does not have, and a file of the wheel that is gone.
    (package / "extra.py").write_text("", encoding="utf-8")
    assert make_golden.wheel_differences(init) == ["extra.py is not a file of the wheel"]
    (package / "extra.py").unlink()
    (package / "py.typed").unlink()
    assert make_golden.wheel_differences(init) == ["py.typed is missing"]


def test_the_corpus_is_the_one_the_fixture_was_generated_from():
    header = GOLDEN["header"]
    assert header["corpus_sha256"] == corpus.corpus_digest(), (
        "tests/replay/corpus.py changed after the fixture was written; regenerate "
        "the fixture from the 1.1.0 wheel with tests/replay/make_golden.py"
    )
    assert header["counts"]["cases"] == len(corpus.CASES)
    assert header["counts"]["span_cases"] == len(corpus.SPAN_CASES)
    assert header["counts"]["sources"] == len(corpus.SOURCES)
    assert header["counts"]["by_family"] == corpus.family_counts()
    case_ids = [case["id"] for case in corpus.CASES]
    assert len(set(case_ids)) == len(case_ids)
    for policy in corpus.policies():
        assert list(EXPECTED["certificates"][policy]) == case_ids
        assert list(EXPECTED["verify_at"][policy]) == [c["id"] for c in corpus.SPAN_CASES]
    for name, _policy, cases in corpus.repair_runs():
        assert list(EXPECTED["repairs"][name]) == [case["id"] for case in cases]


def test_the_fixture_names_no_path():
    # make_golden.py also refuses to write a fixture that holds the user name,
    # the machine name or a folder of the machine it runs on.
    text = FIXTURE.read_bytes().decode("ascii")
    assert "\r" not in text
    for needle in ("Users", "/home/", "/tmp/", "/var/", "AppData", "site-packages", "baseline_1.1.0"):
        assert needle not in text, needle
    # In JSON a Windows path reads C:\\folder and a network path starts with four
    # backslashes; neither a drive letter nor such a prefix may occur.
    assert not re.search(r"[A-Za-z]:\\\\|[A-Za-z]:/|\\\\\\\\[A-Za-z]", text)


def test_the_corpus_covers_every_family_tier_verdict_action_and_guard():
    assert set(corpus.family_counts()) == set("abcdefghp")
    assert all(count >= 2 for count in corpus.family_counts().values())
    default = EXPECTED["certificates"]["default"].values()
    assert {record["verdict"] for record in default} == {
        "grounded", "grounded_loose", "stitched", "unlocated", "degenerate"
    }
    assert {record["tier"] for record in default} == {
        "exact", "whitespace", "typography", "case", "skeleton", None
    }
    assert {
        status for record in default for status in record["fragment_statuses"]
    } == {"found", "not_found", "too_short"}
    strict = EXPECTED["certificates"]["strict"].values()
    assert {record["tier"] for record in strict} == {"exact", "whitespace", "typography", None}
    substituted = EXPECTED["repairs"]["substitute_default_threshold"].values()
    assert {record["action"] for record in substituted} == {
        "accepted", "normalized", "substituted", "rejected"
    }
    assert {record["stage"] for record in substituted} == {
        "verify", "alignment", "numeric_guard", "polarity_guard", "span_guard",
        "boundary_guard",
    }
    annotated = EXPECTED["repairs"]["annotate_default_threshold"].values()
    assert "annotated" in {record["action"] for record in annotated}
    assert "salvaged" in {r["action"] for r in EXPECTED["repairs"]["substitute_salvage"].values()}
    assert ("annotated", "fragment_salvage") in {
        (r["action"], r["stage"]) for r in EXPECTED["repairs"]["annotate_salvage"].values()
    }
    # The two thresholds decide differently on some claims, or 0.90 locks nothing.
    at_090 = EXPECTED["repairs"]["substitute_0.90"]
    moved = [
        key for key, record in EXPECTED["repairs"]["substitute_default_threshold"].items()
        if record["action"] != at_090[key]["action"]
    ]
    assert len(moved) >= 10
    # With the content guards off the planted edits go through; with repair
    # off nothing is rewritten and no threshold is recorded.
    unguarded = EXPECTED["repairs"]["substitute_guards_off"]
    assert unguarded["h-negation-dropped"]["action"] == "substituted"
    assert unguarded["h-digit-changed"]["action"] == "substituted"
    for run in ("strict_repair_off", "permissive_repair_off"):
        records = EXPECTED["repairs"][run].values()
        assert {record["action"] for record in records} <= {"accepted", "rejected"}
        assert not any("threshold" in record or record["changed"] for record in records)
    strict_off = EXPECTED["repairs"]["strict_repair_off"]
    assert (strict_off["a-case-1"]["action"], strict_off["a-case-1"]["stage"]) == (
        "rejected", "verify"
    )
    spans = EXPECTED["verify_at"]["default"].values()
    assert {record.get("found_elsewhere") for record in spans} == {None, True, False}
    assert any("error" in record for record in spans)
    # The rule sweeps tell the entries of each rule table from their neighbours.
    api = EXPECTED["api"]
    for group, keys in (
        ("sweep_between_letters", corpus.SWEEP_CHARACTERS),
        ("sweep_between_figures", corpus.SWEEP_CHARACTERS),
        ("sweep_before_figure", corpus.SWEEP_CHARACTERS),
    ):
        assert list(api[group]) == ["U+{:04X}".format(ord(key)) for key in keys]
    for group, keys in (
        ("sweep_word_before_clipped_span", corpus.SWEEP_WORDS),
        ("sweep_word_left_out", corpus.SWEEP_WORDS),
        ("sweep_word_added", corpus.SWEEP_WORDS),
        ("sweep_abbreviation_before_capital", corpus.SWEEP_ABBREVIATIONS),
        ("sweep_clause_opener_after_comma", corpus.SWEEP_CLAUSE_OPENERS),
    ):
        assert list(api[group]) == list(keys)
        assert len({(record[0], record[1]) for record in api[group].values()}) >= 2, group
    assert set(gtrex.DEFAULT_POLARITY_TOKENS) <= set(corpus.SWEEP_WORDS)
    assert {tuple(record[:2]) for record in api["sweep_word_added"].values()} == {
        ("rejected", "numeric_guard"), ("rejected", "polarity_guard"),
        ("substituted", "alignment"),
    }
    letters, figures = api["sweep_between_letters"], api["sweep_between_figures"]
    assert letters["U+002D"]["head"][0] == "unlocated"      # a hyphen joins two words
    assert letters["U+002B"]["head"][0] == "grounded"       # a plus sign does not
    assert figures["U+003A"]["head"][0] == "unlocated"      # 12:345 is one figure
    assert figures["U+003B"]["head"][0] == "grounded"       # 12;345 is two
    assert figures["U+2009"]["tiers"][1] == "x 12 345 y"    # a thin space is whitespace
    assert api["sweep_before_figure"]["U+2212"][0] == "unlocated"   # a minus sign is a sign
    # Evidence placeholders: each listed cell is counted as the list says.
    audit = json.loads(EXPECTED["cli"]["audit-export-placeholders"]["output:audit.json"])
    assert audit["answer_cells_missing_evidence"] == len(corpus.EVIDENCE_PLACEHOLDERS)
    assert audit["answer_cells_with_evidence"] == len(corpus.EVIDENCE_NOT_PLACEHOLDERS)


# -- identity -----------------------------------------------------------------


def test_revisions_and_schema_names_are_those_of_1_1_0(candidate):
    values = EXPECTED["constants"]["values"]
    assert VERIFIER_REVISION == values["VERIFIER_REVISION"] == 7
    assert SCORER_REVISION == values["SCORER_REVISION"] == 4
    assert SCHEMA_VERSION == values["schema.policy"] == "gtrex/policy/2"
    assert values["schema.manifest"] == "gtrex/manifest/1"
    assert values["schema.calibration"] == "gtrex/calibration/1"
    assert values["schema.calibration_report"] == "gtrex/calibration-report/1"
    assert candidate["constants"]["values"] == values


def test_builtin_identifiers_are_those_of_1_1_0():
    published = {
        "strict": "5d19090f1289b5d1",
        "default": "e7f3cb264417247b",
        "permissive": "1c08d07c06721bdd",
    }
    for name, policy in (("strict", STRICT), ("default", DEFAULT), ("permissive", PERMISSIVE)):
        stored = EXPECTED["policies"][name]
        assert stored["fingerprint"] == published[name]
        assert policy.fingerprint == published[name]
        assert policy.identities() == stored["identities"]
        assert policy.as_dict() == stored["as_dict"]
        assert policy.to_json() == stored["to_json"]


# -- the comparison -----------------------------------------------------------


@pytest.mark.parametrize("section", make_golden.SECTIONS)
def test_section_equals_1_1_0(section, results):
    unequal = _unequal(results, section + "/")
    assert not unequal, _explain(unequal)


def test_nothing_differs_and_nothing_is_new(candidate, results):
    assert not _unequal(results), _explain(_unequal(results))
    expected_groups = [name for name, _ in compare_versions.iter_groups(EXPECTED)]
    assert [name for name, _ in compare_versions.iter_groups(candidate)] == expected_groups
    assert [result["section"] for result in results] == expected_groups
    assert all(
        result["expected_sha256"] == result["actual_sha256"] for result in results
    )


def test_verify_and_repair_jsonl_are_byte_equal(candidate):
    for run, _section, _group in (*JSONL_RUNS, ("verify-at-offsets", "", "")):
        stored = EXPECTED["cli"][run]["output:out.jsonl"]
        written = candidate["cli"][run]["output:out.jsonl"]
        assert written["sha256"] == stored["sha256"], run
        assert written == stored, run
    # Lines printed to stdout are kept in full.
    for run in ("verify-to-stdout", "repair-to-stdout"):
        assert candidate["cli"][run]["stdout"] == EXPECTED["cli"][run]["stdout"]
        assert EXPECTED["cli"][run]["stdout"].count("\n") == 12


def test_the_stored_jsonl_digests_are_those_of_the_stored_records():
    # The fixture keeps one digest per JSON Lines record.  Rebuilding each line
    # from the stored fields shows which fields a digest stands for.
    claims = {case["id"]: case["claim"] for case in corpus.CASES}
    for run, section, group in JSONL_RUNS:
        stored = EXPECTED["cli"][run]["output:out.jsonl"]
        lines = []
        for case_id, record in EXPECTED[section][group].items():
            record = dict(record)
            claim = claims[case_id]
            if section == "repairs":
                text = record.pop("stored_text")
                claim = text if record["accepted"] else claim
            payload = {"id": case_id, "claim": claim, "gtrex": record}
            lines.append(json.dumps(payload, ensure_ascii=False))
        digests = {
            case_id: hashlib.sha256(line.encode("utf-8")).hexdigest()[:16]
            for case_id, line in zip(claims, lines, strict=True)
        }
        assert digests == stored["line_sha256"], run
        whole = "\n".join(lines) + "\n"
        assert hashlib.sha256(whole.encode("utf-8")).hexdigest() == stored["sha256"], run


def test_cli_exit_statuses_are_those_of_1_1_0(candidate):
    stored = {name: record["status"] for name, record in EXPECTED["cli"].items()}
    assert {name: record["status"] for name, record in candidate["cli"].items()} == stored
    assert set(stored.values()) == {0, 1}
    for name in ("verify", "repair", "sensitivity", "calibrate", "explain", "audit-export"):
        assert stored[name] == 0


def test_only_failing_calibrate_runs_may_gain_stderr_lines():
    # 1.4.9 adds diagnostics to failing `gtrex calibrate` runs.  For those runs
    # the lines 1.1.0 printed must stay, in order; every other stderr is exact.
    rule = compare_versions.STDERR_MAY_GAIN_LINES
    assert rule == make_golden.STDERR_MAY_GAIN_LINES
    lenient = {name for name, record in EXPECTED["cli"].items() if record["stderr_rule"] == rule}
    assert lenient == {
        "calibrate-repeated-groups-refused", "calibrate-one-group-of-twelve",
        "calibrate-58-examples",
    }
    for name in lenient:
        assert EXPECTED["cli"][name]["argv"][0] == "calibrate"
        assert EXPECTED["cli"][name]["status"] == 1
    assert {r["stderr_rule"] for n, r in EXPECTED["cli"].items() if n not in lenient} == {"exact"}

    stored = EXPECTED["cli"]["calibrate-58-examples"]
    first, last = stored["stderr"].splitlines()
    grown = dict(stored, stderr="\n".join([first, "a new diagnostic line", last]) + "\n")
    assert not _unequal(compare_versions.compare_snapshots(
        {"cli": {"run": stored}}, {"cli": {"run": grown}}
    ))
    for changed in (
        dict(stored, stderr=last + "\n"),                       # a 1.1.0 line was dropped
        dict(stored, stderr="\n".join([last, first]) + "\n"),   # the order changed
        dict(grown, stdout=stored["stdout"] + "more\n"),        # stdout is exact
        dict(grown, status=0),                                  # the status is exact
    ):
        assert _unequal(compare_versions.compare_snapshots(
            {"cli": {"run": stored}}, {"cli": {"run": changed}}
        ))
    # The rule comes from the 1.1.0 side: an exact record stays exact.
    exact = dict(stored, stderr_rule="exact")
    assert _unequal(compare_versions.compare_snapshots(
        {"cli": {"run": exact}}, {"cli": {"run": dict(grown, stderr_rule="exact")}}
    ))


# -- the probes this lock was built around -------------------------------------


def test_drift_probes_and_the_inner_ellipsis_claim_keep_their_outcome(candidate):
    assert set(corpus.PINNED_REPAIRS) == {
        "p-drift-batch-no", "p-drift-no-delay", "p-drift-control", "c-inner-gap-filled",
        "h-score-equals-threshold",
    }
    for side in (EXPECTED, candidate):
        run = side["repairs"]["substitute_default_threshold"]
        for case_id, outcome in corpus.PINNED_REPAIRS.items():
            assert (run[case_id]["action"], run[case_id]["stage"]) == outcome, case_id
        # Both probes are refused at the polarity guard; the control, which
        # differs only in "[Batch 5]", is substituted.
        for case_id in ("p-drift-batch-no", "p-drift-no-delay", "p-drift-control"):
            assert run[case_id]["before"]["verdict"] == "grounded_loose"
            assert run[case_id]["before"]["tier"] == "skeleton"
            assert run[case_id]["alignment"]["text"] == corpus.ARBOR
        assert run["p-drift-batch-no"]["stage"] == "polarity_guard"
        assert run["p-drift-no-delay"]["stage"] == "polarity_guard"
        assert run["p-drift-control"]["stored_text"] == corpus.ARBOR
        # The inner ellipsis: both pieces are found, and the stored text fills
        # the gap with the source's words.
        inner = run["c-inner-gap-filled"]
        assert inner["before"]["verdict"] == "stitched"
        assert inner["before"]["fragment_statuses"] == ["found", "found"]
        assert "weather permitting" in inner["stored_text"]
        assert "..." not in inner["stored_text"]
        # At 0.90 the probes are still refused by the guard, not by the score.
        strict_run = side["repairs"]["substitute_0.90"]
        assert strict_run["p-drift-batch-no"]["stage"] == "polarity_guard"
        assert strict_run["p-drift-no-delay"]["stage"] == "polarity_guard"
        assert strict_run["p-drift-control"]["action"] == "substituted"


def test_named_edge_cases_keep_their_outcome(candidate):
    for side in (EXPECTED, candidate):
        certificates = side["certificates"]["default"]
        for case_id, pinned in corpus.PINNED_CERTIFICATES.items():
            record = certificates[case_id]
            given = (record["verdict"], record["tier"], record["start"], record["end"])
            assert given == pinned, case_id
        repairs = side["repairs"]["substitute_default_threshold"]
        # A score equal to the uncalibrated default threshold is accepted.
        edge = repairs["h-score-equals-threshold"]
        assert edge["alignment"]["score"] == edge["threshold"] == 0.65
        assert (edge["action"], edge["threshold_source"]) == ("substituted", "default")
        assert side["repairs"]["substitute_0.90"]["h-score-equals-threshold"]["stage"] == "alignment"
        # Offsets count code points.  After the one character outside the
        # Basic Multilingual Plane the sentence starts at 2, not at 3.
        astral = corpus.SOURCES["astral"]
        exact = certificates["e-astral-exact"]
        assert astral[exact["start"]:exact["end"]] == exact["span_text"] == corpus.RED_LAMP
        spans = side["verify_at"]["default"]
        assert (spans["e-at-astral"]["start"], spans["e-at-astral"]["end"]) == (2, 39)
        assert spans["e-at-astral"]["requested_span"] == [2, 39]
        assert spans["e-at-astral-utf16-offsets"]["verdict"] == "unlocated"
        assert spans["e-at-astral-utf16-offsets"]["found_elsewhere"] is True
        located = repairs["e-astral-near-miss"]["alignment"]
        assert astral[located["start"]:located["end"]] == located["text"] == corpus.RED_LAMP
        # An occurrence inside a word is passed over for the next one.
        assert spans["e-at-inside-word"]["verdict"] == "unlocated"
        assert spans["e-at-inside-word"]["found_elsewhere"] is True
        assert spans["e-at-later-occurrence"]["verdict"] == "grounded"
        # One refusal per pair of guards names the earlier guard.
        assert repairs["h-two-guards-numeric-polarity"]["stage"] == "numeric_guard"
        assert repairs["h-two-guards-span-boundary"]["stage"] == "span_guard"
        unguarded = side["repairs"]["substitute_guards_off"]
        assert unguarded["h-two-guards-numeric-polarity"]["action"] == "substituted"
        # The calls that leave the policy out give what DEFAULT gives.
        omitted = side["api"]["policy_omitted"]
        assert omitted["Policy()"]["equals_DEFAULT"] is True
        assert omitted["Policy()"]["fingerprint"] == side["policies"]["default"]["fingerprint"]
        for case_id in ("a-case-1", "a-skeleton-1", "h-cosmetic-dropped-word"):
            assert omitted["verify:" + case_id] == certificates[case_id]
            assert omitted["Verifier:" + case_id] == certificates[case_id]
            assert omitted["repair:" + case_id] == repairs[case_id]
            assert omitted["Repairer:" + case_id] == repairs[case_id]
        assert omitted["verify:a-case-1"]["grounded"] is True
        assert omitted["repair:h-cosmetic-dropped-word"]["action"] == "substituted"
        assert omitted["Repairer:threshold"] == [0.65, "default"]
        for case_id in ("e-at-second-case", "e-at-second-loose-span", "e-at-astral"):
            assert omitted["verify_at:" + case_id] == spans[case_id]
            assert omitted["Verifier.verify_at:" + case_id] == spans[case_id]


def test_the_lock_notices_a_changed_polarity_guard(monkeypatch):
    # The guard changes that motivated this lock moved exactly these probes
    # while every identifier stayed the same.  With the guard forced open the
    # comparison must report both.
    monkeypatch.setattr(Repairer, "_polarity_agrees", lambda self, claim, alignment: True)
    patched = make_golden.snapshot(only=("repairs",))["sections"]
    results = {
        result["section"]: result
        for result in compare_versions.compare_snapshots(
            {"repairs": EXPECTED["repairs"]}, patched
        )
    }
    for run in ("substitute_default_threshold", "substitute_0.90", "annotate_default_threshold"):
        differing = set(results["repairs/" + run]["differing_keys"])
        assert {"p-drift-batch-no", "p-drift-no-delay"} <= differing, run
        assert "p-drift-control" not in differing
        assert "a-exact-1" not in differing
    report = compare_versions.report(list(results.values()), names=NAMES)
    assert "DIFFERENT" in report and "first difference" in report


def test_the_lock_does_not_depend_on_the_version_string(monkeypatch):
    # The next release changes `__version__` and nothing else in these outputs.
    import gtrex.cli
    import gtrex.report

    for module in (gtrex, gtrex.cli, gtrex.report):
        monkeypatch.setattr(module, "__version__", "9.9.9")
    renamed = make_golden.snapshot(
        baseline_files=BASELINE_FILES, only=("calibration", "cli")
    )["sections"]
    wanted = {name: EXPECTED[name] for name in ("calibration", "cli")}
    unequal = _unequal(compare_versions.compare_snapshots(wanted, renamed))
    assert not unequal, _explain(unequal)
    assert "9.9.9" not in json.dumps(renamed)


def test_historical_policies_migrate_to_the_fingerprints_1_1_0_gave_them():
    assert sorted(EXPECTED["migrations"]) == sorted(make_golden.HISTORICAL_POLICIES)
    revisions = set()
    for name, stored in EXPECTED["migrations"].items():
        document = json.loads((TESTS / "fixtures" / name).read_text(encoding="utf-8"))
        revision = document["verifier_revision"]
        revisions.add(revision)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            policy = Policy.from_dict(document)
        assert policy.fingerprint == stored["fingerprint"], name
        assert policy.fingerprint != document["fingerprint"]
        assert [w.category.__name__ for w in caught] == [w[0] for w in stored["warnings"]]
        assert len(caught) == 1 and str(caught[0].message) == stored["warnings"][0][1]
        assert policy.migrated_from["fingerprint"] == document["fingerprint"]
        if revision >= 2:
            # A stored digest that does not match the fields is refused.
            assert "error" in stored["tampered_fingerprint"]
            with pytest.raises(ValueError, match="stored fingerprint does not match"):
                Policy.from_dict(dict(document, fingerprint="0" * 16))
    assert revisions == {1, 2, 3, 4, 5, 6}


def test_the_calibration_1_1_0_wrote_still_binds(candidate):
    report = json.loads(REPORT_1_1_0)
    assert report["schema"] == "gtrex/calibration-report/1"
    assert report["n"] == 59 and report["status"] == {"risk": "ok", "coverage": "ok"}
    calibration = Calibration.from_dict(report["risk"])
    assert calibration.binding["gtrex_version"] == "1.1.0"
    assert calibration.binding["calibrated_under_policy"] == DEFAULT.fingerprint
    calibration.check_binding(DEFAULT)
    calibration.check_binding(DEFAULT.with_threshold(calibration.threshold))
    with pytest.raises(ValueError, match="pre-threshold configuration"):
        calibration.check_binding(corpus.policies()["default_marked"])
    # One field of the binding changed at a time: each is checked on its own.
    for field, value in (
        ("scorer_revision", SCORER_REVISION - 1),
        ("verifier_revision", VERIFIER_REVISION - 1),
        ("scorer_fingerprint", "0" * 16),
    ):
        document = json.loads(REPORT_1_1_0)["risk"]
        document["binding"][field] = value
        with pytest.raises(ValueError, match="incompatible " + field):
            Calibration.from_dict(document).check_binding(DEFAULT)
    stored_bindings = EXPECTED["calibration"]["binding_one_field_changed"]
    assert candidate["calibration"]["binding_one_field_changed"] == stored_bindings
    assert [key for key, outcome in stored_bindings.items() if outcome == "ok"] == [
        "calibrated_under_policy", "gtrex_version",
    ]
    # `gtrex repair --calibration` with that report: the same lines as 1.1.0.
    stored, written = EXPECTED["cli"]["repair-calibration"], candidate["cli"]["repair-calibration"]
    assert written["status"] == stored["status"] == 0
    assert written["output:out.jsonl"] == stored["output:out.jsonl"]
    assert written["output:manifest.json"] == stored["output:manifest.json"]
    assert '"repair_threshold_source": "calibration"' in stored["output:manifest.json"]


# -- the tools ----------------------------------------------------------------


def test_compare_snapshots_reports_changed_missing_and_new_records():
    stored = {"certificates": {"default": {
        "one": {"verdict": "grounded", "start": 3, "notes": ["a"]},
        "two": {"verdict": "unlocated", "start": None, "notes": []},
    }}}
    assert not _unequal(compare_versions.compare_snapshots(stored, json.loads(json.dumps(stored))))

    def run(change):
        other = json.loads(json.dumps(stored))
        change(other["certificates"])
        (result,) = compare_versions.compare_snapshots(stored, other)[:1]
        return result

    changed = run(lambda s: s["default"]["one"].update(start=4))
    assert changed["differing_keys"] == ["one"]
    assert changed["first"] == ("one.start", 3, 4)
    assert changed["expected_sha256"] != changed["actual_sha256"]
    assert run(lambda s: s["default"]["two"].update(start=0))["first"] == ("two.start", None, 0)
    assert run(lambda s: s["default"]["one"]["notes"].append("b"))["differing_keys"] == ["one"]
    assert run(lambda s: s["default"].pop("two"))["differing_keys"] == ["two"]
    assert run(lambda s: s["default"].update(three={}))["differing_keys"] == ["three"]
    assert run(lambda s: s["default"]["one"].update(extra=1))["first"][0] == "one.extra"
    # 1 and 1.0, and 0 and False, are different records.
    assert run(lambda s: s["default"]["one"].update(start=3.0))["differing_keys"] == ["one"]
    assert run(lambda s: s["default"]["two"].update(start=False))["differing_keys"] == ["two"]
    gone = compare_versions.compare_snapshots(stored, {})
    assert _unequal(gone) and gone[0]["first"][2] == "<section absent>"
    new = compare_versions.compare_snapshots({}, stored)
    assert _unequal(new) and new[0]["first"][1] == "<section absent>"
    # A group or a section on one side only is a difference, even when empty.
    for left, right in (
        ({}, {"cli": {"new": {}}}),
        ({"cli": {"gone": {}}}, {}),
        ({"cli": {"kept": {"a": 1}}}, {"cli": {"kept": {"a": 1}, "new": {}}}),
        ({}, {"new": {}}),
        ({"gone": {}}, {}),
    ):
        results = compare_versions.compare_snapshots(left, right)
        assert len(_unequal(results)) == 1, (left, right)
        assert "DIFFERENT" in compare_versions.report(results)
    assert not _unequal(compare_versions.compare_snapshots({"cli": {"same": {}}}, {"cli": {"same": {}}}))
    assert not _unequal(compare_versions.compare_snapshots({"same": {}}, {"same": {}}))
    # The one tolerance: a p_value, to ten significant digits.
    left = {"calibration": {"risk": {"calibration": {"empirical": {"p_value": 0.0484945252525}}}}}
    near = {"calibration": {"risk": {"calibration": {"empirical": {"p_value": 0.0484945252526}}}}}
    far = {"calibration": {"risk": {"calibration": {"empirical": {"p_value": 0.0484945262525}}}}}
    assert not _unequal(compare_versions.compare_snapshots(left, near))
    assert _unequal(compare_versions.compare_snapshots(left, far))


def test_claim_streams_compare_the_stored_text_and_survive_any_record_id():
    # In --claims mode each side streams one ASCII JSON line per record.
    repaired = gtrex.Repairer(
        "The mill wheel turns only when the sluice gate is fully open.",
        DEFAULT.with_threshold(0.65),
    ).repair("The mill wheel turns only when the sluice gate is open.")
    record = compare_versions.repair_record(repaired)
    assert record["stored_text"] == repaired.text
    assert "stored_text" not in repaired.as_dict()
    ids = ["plain", "caf\u00e9", "row\nsecond", "tab\there", "\U0001f3a3"]
    lines = [
        compare_versions.stream_line("repair/default", "line {} id {}".format(n, key), record)
        for n, key in enumerate(ids, 1)
    ]
    for line in lines:
        assert line.isascii() and line.endswith("\n") and line.count("\n") == 1
        assert json.loads(line)[0] == "repair/default"
    (same,) = compare_versions.compare_streams(lines, list(lines))
    assert (same["records"], same["differing_keys"]) == (5, [])
    assert same["expected_sha256"] == same["actual_sha256"]
    # A change in the stored text alone is a difference.
    changed = [
        compare_versions.stream_line(
            "repair/default", "line 3 id row\nsecond",
            dict(record, stored_text=record["stored_text"] + "."),
        )
        if number == 3 else line
        for number, line in enumerate(lines, 1)
    ]
    (differs,) = compare_versions.compare_streams(lines, changed)
    assert differs["differing_keys"] == ["line 3 id row\nsecond"]
    assert differs["first"] == (
        "line 3 id row\nsecond.stored_text", record["stored_text"], record["stored_text"] + "."
    )
    # The report is ASCII on one line per entry, whatever the record ids hold.
    printed = compare_versions.report([differs])
    assert printed.isascii() and "line 3 id row\\nsecond.stored_text" in printed
    # A stream that ends early, and one with another record in that place.
    (short,) = compare_versions.compare_streams(lines, lines[:4])
    assert short["differing_keys"] == ["line 5 id \U0001f3a3"]
    assert short["first"][2] == "<stream ended>"
    assert compare_versions.report([short]).isascii()
    other = compare_versions.stream_line("verify/default", "line 1 id plain", {})
    results = compare_versions.compare_streams(lines[:1], [other])
    assert _unequal(results) and results[0]["first"][2].startswith("<record")


def test_compare_versions_runs_two_roots_on_a_claims_file(tmp_path, capsys):
    # End to end, with this tree on both sides: two `python -I` subprocesses.
    if not _imported_from_this_tree():
        pytest.skip("needs the source tree as an import root")
    claims = tmp_path / "claims.jsonl"
    source = "The mill wheel turns only when the sluice gate is fully open."
    rows = [
        {"id": "caf\u00e9", "claim": "The mill wheel turns", "source": source},
        {"id": "row\nsecond", "claim": "the sluice gate is open", "source": source},
        {"id": 3, "claim": "The mill wheel turns", "source": source, "start": 0, "end": 20},
    ]
    claims.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    status = compare_versions.main(
        ["--a", str(SOURCE_TREE), "--b", str(SOURCE_TREE), "--claims", str(claims)]
    )
    printed = capsys.readouterr().out
    assert status == 0, printed
    # Three verify sections, three offset-bound ones (one record), two repairs.
    assert "0 of 8 sections differ." in printed
    assert printed.count("3 records  equal") == 5 and printed.count("1 records  equal") == 3
    # A line break inside a record id does not start a section of its own.
    assert not [line for line in printed.splitlines() if line.startswith("second")]
    assert printed.count("gtrex {} from".format(gtrex.__version__)) == 2
    assert compare_versions.main(
        ["--a", str(tmp_path), "--b", str(SOURCE_TREE), "--claims", str(claims)]
    ) == 2


def test_make_golden_refuses_to_write_from_this_tree(tmp_path):
    inside = str(make_golden.REPOSITORY / "src" / "gtrex" / "__init__.py")
    outside = str(tmp_path / "baseline" / "gtrex" / "__init__.py")
    assert make_golden.refusal("1.1.0", outside, make_golden.REPOSITORY) is None
    assert "inside this repository" in make_golden.refusal("1.1.0", inside)
    assert "not 1.1.0" in make_golden.refusal("1.4.9", outside)
    assert "not 1.1.0" in make_golden.refusal("1.1.0.post1", outside)
    # The tree under test is never a baseline.
    reason = make_golden.refusal(gtrex.__version__, gtrex.__file__)
    if reason is None:
        # Only an installed 1.1.0 outside the repository gets here, and only
        # on purpose: otherwise the import check fails this test.
        _require_the_tree_under_test()
        pytest.skip("GTREX_REPLAY_INSTALLED=1: testing an installed 1.1.0")
    target = tmp_path / "fixture.json"
    with pytest.raises(SystemExit, match="refusing to write the fixture"):
        make_golden.main(["--output", str(target)])
    assert not target.exists()
