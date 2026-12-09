"""The documents say what the code does.

README.md is also the description on the package index, so it has to be
right on its own.  These tests read the documents and compare their tables,
numbers and examples with the package:

* every fenced Python block of README.md, CONTRIBUTING.md and the Markdown
  files under docs/ and paper/ must follow a line
  ``<!-- example: name -->``, and each one is run exactly as printed;
* the tier, policy, guard and migration tables are compared with the
  objects they describe;
* the command line examples are run through ``gtrex.cli.main`` in-process;
* statements that have no example in the document are checked on a few
  invented sentences.

All text is invented.
"""

import dataclasses
import importlib.util
import inspect
import json
import os
import re
import runpy
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

import gtrex
from gtrex import (
    DEFAULT,
    DEFAULT_POLARITY_TOKENS,
    DEFAULT_REPAIR_THRESHOLD,
    PERMISSIVE,
    SCORER_REVISION,
    STRICT,
    VERIFIER_REVISION,
    Calibration,
    DefaultThresholdWarning,
    LabelledRepair,
    Policy,
    Repairer,
    Verifier,
    numeric_keys,
    verify,
    word_changes,
)
from gtrex.align import tokenize
from gtrex.cli import build_parser, main
from gtrex.conformal import _required_examples, calibrate_coverage, calibrate_risk
from gtrex.normalize import LADDERS
from gtrex.policy import LEGACY_SCHEMAS
from gtrex.repair import _DIRECTION_TOKENS, _PREFIX_NEGATIONS
from gtrex.report import Manifest, check_calibration, profile_certificates
from gtrex.verify import VERDICTS

ROOT = Path(__file__).resolve().parents[1]
#: The user guide: README.md is the short front page, the guide holds the rest.
GUIDE = "docs/guide.md"
FIXTURES = ROOT / "tests" / "fixtures"


def _documents(root=ROOT):
    """README.md, CONTRIBUTING.md and every Markdown file under docs/ and paper/."""
    names = ["README.md", "CONTRIBUTING.md"]
    for folder in ("docs", "paper"):
        names.extend(sorted(
            path.relative_to(root).as_posix() for path in (root / folder).rglob("*.md")
        ))
    return tuple(names)


#: The documents this module keeps in line with the code.  A Markdown file
#: that is added to docs/ or paper/ is read without being listed here.
DOCUMENTS = _documents()

#: Files that are no documents but carry statements about the package.
ALSO_READ = ("examples/quickstart.py",)

#: The Python examples whose results the tests below look into, by document.
#: Every other marked Python block of a document is found and run as well.
EXAMPLES = {
    GUIDE: [
        "verify", "markers", "repeated-passages", "default-threshold", "polarity-tokens",
        "encoding-check",
    ],
    "docs/DECISIONS.md": ["marker-pattern", "four-guards"],
}

_MARK = re.compile(r"<!-- example: ([a-z0-9-]+) -->")
_FENCE = re.compile(r"```([A-Za-z0-9_+-]*)[ \t]*")


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def fenced_blocks(text):
    """Every fenced block of a document as ``(name, language, body)``.

    ``name`` is the example name on the line directly above the opening
    fence, or ``None``.  The body is the text between the fences, unchanged.
    """
    lines = text.split("\n")
    blocks = []
    index = 0
    while index < len(lines):
        opened = _FENCE.fullmatch(lines[index])
        if opened is None:
            index += 1
            continue
        mark = _MARK.fullmatch(lines[index - 1]) if index else None
        close = index + 1
        while lines[close] != "```":
            close += 1
        blocks.append((
            mark.group(1) if mark else None,
            opened.group(1),
            "\n".join(lines[index + 1:close]) + "\n",
        ))
        index = close + 1
    return blocks


def python_examples(documents=None):
    """``(document, name)`` of every marked Python block of the documents."""
    return [
        (document, name)
        for document in (DOCUMENTS if documents is None else documents)
        for name, language, _ in fenced_blocks(read(document))
        if language == "python" and name is not None
    ]


def example(document, name):
    """The body of one named example."""
    found = [body for label, _, body in fenced_blocks(read(document)) if label == name]
    assert len(found) == 1, (document, name, len(found))
    return found[0]


def run_example(document, name):
    """Run a Python example exactly as printed; return what it defined.

    A warning that the example does not handle itself is an error, so an
    example cannot depend on a warning being ignored.
    """
    code = compile(example(document, name), "{}:{}".format(document, name), "exec")
    namespace = {"__name__": "docs_example"}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        exec(code, namespace)
    return namespace


def section(text, heading):
    """The text of one ``## heading`` section, without the sections after it."""
    start = text.index("\n## {}\n".format(heading))
    end = text.find("\n## ", start + 1)
    return text[start:end if end != -1 else len(text)]


def prose(text):
    """A text without its fenced blocks, as one line with single spaces."""
    kept, fenced = [], False
    for line in text.split("\n"):
        if _FENCE.fullmatch(line):
            fenced = not fenced
        elif not fenced:
            kept.append(line)
    return " ".join(" ".join(kept).split())


def table(text, first_header):
    """The rows of the Markdown table whose first header cell is ``first_header``."""
    lines = text.split("\n")
    starts = [
        index for index, line in enumerate(lines)
        if line.startswith("| {} |".format(first_header))
    ]
    assert len(starts) == 1, (first_header, len(starts))
    rows = []
    for line in lines[starts[0] + 2:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    header = [cell.strip() for cell in lines[starts[0]].strip().strip("|").split("|")]
    assert rows and all(len(row) == len(header) for row in rows)
    return header, rows


def unticked(cell):
    return cell.strip("`")


def quiet_repair(claim, source, policy=DEFAULT):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DefaultThresholdWarning)
        return Repairer(source, policy).repair(claim)


def run_cli(capsys, argv):
    """Run one command in-process; return its exit status, stdout and stderr."""
    status = main([str(argument) for argument in argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def write_jsonl(path, records):
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    return path


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------------
# The tree under test, and what the documents say about the release
# --------------------------------------------------------------------------


def test_the_working_tree_is_the_package_under_test():
    print("gtrex", gtrex.__version__, gtrex.__file__)
    assert gtrex.__version__ == "1.4.9"
    assert Path(gtrex.__file__).resolve().parent == ROOT / "src" / "gtrex"


def test_the_documents_name_this_release_and_the_release_of_the_results():
    assert "This is release {}.".format(gtrex.__version__) in read(GUIDE)
    assert "gtrex==" not in section(read("README.md"), "Paper")
    assert "paper/prov_export.py" in section(read(GUIDE), "Export as W3C PROV")
    assert VERIFIER_REVISION == 7 and SCORER_REVISION == 4

    notes = " ".join(read("paper/README.md").split())
    assert "This repository is gtrex {}.".format(gtrex.__version__) in notes
    # The exceptions stand at the first mention of the release, not only later.
    assert (
        "The paper's results come from release 1.1.0, except the counts that "
        '"Which release produced the results" lists below.'
    ) in notes
    assert "the Corpus A counts of unmarked joins and fields come from earlier runs" in notes
    assert "The paper's results come from **gtrex 1.1.0** (verifier revision 7)" in notes
    assert "The current release is {}.".format(gtrex.__version__) in notes
    assert "Only the software is released." in notes
    assert "The labels exist and are not released." in notes
    # The counts of the paper's reader study, as the paper prints them.
    assert (
        "Two readers labelled a random 100 of the 805 substitutions on Corpus B, and all 70 "
        "substitutions with mixed token changes, 10 of which are among the 100."
    ) in notes
    assert "No reader judged the 222 guard refusals" in notes
    assert "LangExtract 1.7.0. Release 1.7.1 (October 2026) leaves the alignment defaults unchanged." in notes

    artifact_notes = " ".join(read("paper/NOTES.md").split())
    assert "The current release is {}.".format(gtrex.__version__) in artifact_notes
    # No sentence gives every result to 1.1.0: two Corpus A counts are older.
    assert "Every Corpus A and Corpus B result" not in artifact_notes
    assert (
        "were computed with **gtrex 1.1.0** on Python 3.12.14 (Unicode 15.0.0), except the "
        "Corpus A counts of unmarked joins (Section V-A3) and of fields (Section V-A8), "
        "which come from earlier runs."
    ) in artifact_notes
    # Nobody outside the study can replay the paper: no document says to.
    for document in DOCUMENTS:
        assert "to replay the paper" not in " ".join(read(document).split()), document
    assert "Release 1.7.1 (October 2026) leaves the alignment defaults unchanged." in artifact_notes


def test_the_paper_readmes_give_the_title_and_the_authors_as_printed():
    citation = (
        "A. Orhun Gun and Pierre Jinghong Liang. *gTrex: Making LLM Extractions Auditable. "
        "Compliance-Grade Provenance with Five Levels of Grounding and Guarded Repair.*"
    )
    text = read("paper/README.md")
    assert citation in " ".join(text.replace("\n> ", " ").split())
    # The README gives the paper in IEEE style, with the conference.
    ieee = (
        "A. Orhun Gun and P. J. Liang, “gTrex: Making LLM extractions auditable. "
        "Compliance-grade provenance with five levels of grounding and guarded repair,” "
        "in Proc. IEEE Int. Conf. Big Data (BigData), 2026, to appear."
    )
    assert ieee in " ".join(section(read("README.md"), "Paper").split())


@pytest.mark.parametrize("document", (*DOCUMENTS, *ALSO_READ))
def test_no_document_keeps_a_statement_this_release_made_false(document):
    text = " ".join(read(document).split())
    lowered = text.lower()
    for stale in (
        "two guards",                               # there are four
        "repairing without one is an error",        # a repair uses the default threshold
        "(no default)",
        "this 1.1.0 release",                       # the repository is 1.4.9
        "the version in this repository",
        "reproduction bundle",                      # only the software is released
        "corpus-b-reproduction",
        "in the bundle under",
        "metadata/sampling",
        "is pending",
        "will be recorded here",
        "is recorded here once",
        "meaning-preserving",
        "faithful repair",
        "necessary, not sufficient",                # a paraphrase can pass G3 and fail G1
        "most common cause",                        # no ranking of causes was measured
        "to a court",                               # no such use was evaluated
        "any reasonable threshold",
        "output is always utf-8",                   # messages use the console's encoding
    ):
        assert stale not in lowered, (document, stale)
    # A promise of a later release of data, in any wording that names the act.
    assert not re.search(
        r"\b(will|are to|is to|to) be "
        r"(released|published|shipped|uploaded|provided|made available|added)\b",
        lowered,
    ), document


def test_the_license_sections_say_mit():
    assert section(read("README.md"), "License").split("\n", 2)[2].lstrip().startswith("MIT")
    assert "MIT license" in section(read("paper/README.md"), "Rights")


def test_the_documents_pass_the_hygiene_scan():
    spec = importlib.util.spec_from_file_location(
        "check_release_for_docs", ROOT / "tools" / "check_release.py"
    )
    tool = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = tool
    try:
        spec.loader.exec_module(tool)
        terms = []
        source = os.environ.get(tool.TERMS_ENV, "").strip()
        if source:
            terms = tool.load_terms(source)
        for name in (*DOCUMENTS, "tests/test_docs.py"):
            findings = tool.scan_text(name, read(name), terms)
            # A finding names the place, never the term.
            assert findings == [], [str(finding) for finding in findings]
    finally:
        del sys.modules[spec.name]


# --------------------------------------------------------------------------
# The examples run as printed
# --------------------------------------------------------------------------


@pytest.mark.parametrize("document", DOCUMENTS)
def test_every_python_block_is_a_named_example(document):
    blocks = fenced_blocks(read(document))
    python = [name for name, language, _ in blocks if language == "python"]
    assert None not in python, "{}: a Python block without an example mark".format(document)
    names = [name for name, _, _ in blocks if name is not None]
    assert len(names) == len(set(names))
    # A mark that is not directly above a fence would name nothing.
    marks = [line for line in read(document).split("\n") if _MARK.fullmatch(line)]
    assert len(marks) == len(names)


def test_the_documents_and_the_examples_are_found_not_listed(tmp_path):
    for name in (
        "README.md", "CONTRIBUTING.md", "docs/DECISIONS.md", "docs/README.md",
        "paper/README.md", "paper/NOTES.md", "paper/example/README.md",
    ):
        assert name in DOCUMENTS, name
    found = python_examples()
    for document, names in EXAMPLES.items():
        for name in names:
            assert (document, name) in found, (document, name)
    assert len(found) == len(set(found))
    # A Markdown file that is added under docs/ or paper/ is read as well.
    for folder in ("docs", "paper/deeper"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "docs" / "added.md").write_text("text\n", encoding="utf-8")
    (tmp_path / "docs" / "not-a-document.txt").write_text("text\n", encoding="utf-8")
    (tmp_path / "paper" / "deeper" / "more.md").write_text("text\n", encoding="utf-8")
    assert _documents(tmp_path) == (
        "README.md", "CONTRIBUTING.md", "docs/added.md", "paper/deeper/more.md",
    )


@pytest.mark.parametrize("document, name", python_examples())
def test_the_example_runs_as_printed(document, name):
    run_example(document, name)


def test_an_example_that_fails_is_reported(tmp_path, monkeypatch):
    # The module finds an example in a file it has never seen and runs it.
    (tmp_path / "docs").mkdir()
    (tmp_path / "paper").mkdir()
    (tmp_path / "docs" / "added.md").write_text(
        "<!-- example: wrong -->\n```python\nassert 1 + 1 == 3\n```\n", encoding="utf-8"
    )
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    documents = [name for name in _documents(tmp_path) if (tmp_path / name).is_file()]
    assert python_examples(documents) == [("docs/added.md", "wrong")]
    with pytest.raises(AssertionError):
        run_example("docs/added.md", "wrong")


def test_the_verify_example_reports_what_the_text_says():
    space = run_example(GUIDE, "verify")
    certificate, source = space["cert"], space["source"]
    assert (certificate.verdict, certificate.tier) == ("grounded", "case")
    assert source[certificate.start:certificate.end] == certificate.span_text
    # The whole quotation is checked: a true opening with an invented end fails.
    invented_end = space["verifier"].verify("The ferry leaves the north pier at dawn")
    assert not invented_end.grounded
    # A match may not cut a word.
    assert space["verifier"].verify("The ferry leaves the north pi").verdict != "grounded"
    readme = read(GUIDE)
    _, rows = table(section(readme, "Verify"), "Verdict")
    assert [unticked(row[0]) for row in rows] == list(VERDICTS)
    # The boundary rule is a default, and the policy can turn it off.
    assert "By default a match must start and end at a word or number boundary" in (
        " ".join(readme.split())
    )
    assert not verify("word", "keyword").grounded
    assert verify("word", "keyword", Policy(match_boundaries=False)).grounded
    # The first occurrence at the tightest tier, not the first occurrence.
    tightest = verify("hello world", "HELLO WORLD; hello world.")
    assert (tightest.tier, tightest.start) == ("exact", 13)
    assert " ".join(readme.split()).count(
        "the first occurrence at the tightest tier that matches"
    ) == 2
    # Degenerate means without an alphanumeric character: a fraction is content.
    assert "\u00bd".isalnum() and not "\u00bd".isdigit()
    assert verify("\u00bd", "\u00bd").verdict == "grounded"
    assert verify("...", "...").verdict == "degenerate"
    assert "exactly: without an alphanumeric character" in rows[4][1]
    # A grounded quotation is not a claim about support, and G1 is no condition of it.
    assert verify("The harbour shuts at night.", "The port closes after dusk.").verdict == (
        "unlocated"
    )
    assert "a paraphrase can support a field or a claim and fail G1" in " ".join(readme.split())


def test_the_marker_example_and_what_the_notes_below_it_say():
    space = run_example(GUIDE, "markers")
    policy, parsed, marked = space["policy"], space["parsed"], space["marked"]
    across = space["across"]
    # Offsets and the span text refer to the text as given, markers included.
    row = marked.verify(space["row"])
    assert "|" in row.span_text and parsed[row.start:row.end] == row.span_text
    # A marker becomes one space: across the page break the match is at
    # `whitespace`, which a policy cut at `exact` does not accept.
    assert marked.verify(across).tier == "whitespace"
    strict = Policy(
        ladder_name="strict", accept_through="exact", ellipsis_policy="reject",
        repair_mode="off", marker_pattern=policy.marker_pattern,
    )
    assert Verifier(parsed, strict).verify(across).verdict == "grounded_loose"
    # Text that the pattern matches is not compared: another page number passes.
    assert "Page 3 of 9" in parsed
    other_page = across.replace("pays a second", "pays\nPage 4 of 9\nHarbour Board Minutes\na second")
    assert marked.verify(other_page).grounded
    # A bold mark that touches punctuation leaves a space the quotation lacks.
    bold = "The pilots took the **final**, written offer."
    bold_policy = Policy(marker_pattern=r"\*\*")
    touching = verify("The pilots took the final, written offer.", bold, bold_policy)
    assert (touching.verdict, touching.tier) == ("grounded_loose", "skeleton")
    assert verify("The pilots took the final , written offer.", bold, bold_policy).grounded
    # The lost character stays lost: the guessed one does not ground.
    assert marked.verify("The caf on the pier opens at dawn.").grounded
    assert marked.verify("The caf\u00e9 on the pier opens at dawn.").verdict == "unlocated"
    # The upstream identifiers are part of the fingerprint, and nothing else.
    bare = Policy(marker_pattern=policy.marker_pattern)
    assert dict(policy.upstream) == {"parser": "harbour-parser 2.3", "prompt": "minutes-v4"}
    assert policy.fingerprint != bare.fingerprint
    assert Verifier(parsed, bare).verify(across).as_dict()["tier"] == "whitespace"
    # One space for a marker: `exact` where it stood between two words,
    # `whitespace` where it stood next to a space or a line break.
    assert marked.verify(space["row"]).tier == "exact"
    assert marked.verify(space["heading"]).tier == "whitespace"
    assert marked.verify("The board made a firm offer to the pilots.").tier == "whitespace"
    # Undeclared, a marker keeps a quotation that crosses it from grounding.
    for crossing in (space["row"], across, space["heading"]):
        assert not space["plain"].verify(crossing).grounded
    # The pattern can be declared for the commands the README names, and for
    # no other command.
    parser, commands = _subparsers()
    takes = ("verify", "repair", "calibrate", "explain", "sensitivity")
    for command in takes:
        arguments = parser.parse_args(
            [command, *([] if command == "explain" else ["x.jsonl"]), "--marker-pattern", r"\|"]
        )
        assert arguments.marker_pattern == r"\|"
    assert tuple(
        name for name, command in commands.items()
        if any("--marker-pattern" in action.option_strings for action in command._actions)
    ) == tuple(name for name in commands if name in takes)
    assert (
        "`--marker-pattern` declares the pattern for `verify`, `repair`, `calibrate`, "
        "`explain` and `sensitivity`."
    ) in " ".join(read(GUIDE).split())


def test_every_marker_recipe_of_the_readme_is_needed_by_its_example():
    # Without any one of the six recipes an assertion of the example fails,
    # so each recipe is shown to match what it is printed for.
    lines = example(GUIDE, "markers").split("\n")
    first = lines.index('MARKERS = "|".join([') + 1
    last = lines.index("])", first)
    assert last - first == 6
    for index in range(first, last):
        without = "\n".join(lines[:index] + lines[index + 1:])
        code = compile(without, GUIDE + ":markers without line {}".format(index), "exec")
        with pytest.raises(AssertionError):
            exec(code, {"__name__": "docs_example"})


def test_the_repair_guards_read_a_marker_that_the_quotation_carries():
    source = (
        "The ferry to the north island leaves the old stone pier at dusk on every weekday "
        "of the winter timetable."
    )
    claim = source.replace("leaves the old", "leaves old")
    policy = Policy(marker_pattern=r"@@H[0-9]+@@", repair_threshold=0.65)
    # Verification does not compare the marker ...
    assert verify("@@H2@@" + source, source, policy).grounded
    assert Repairer(source, policy).repair(claim).action == "substituted"
    # ... and the numeric guard reads its digit.
    carried = Repairer(source, policy).repair("@@H2@@" + claim)
    assert (carried.action, carried.stage) == ("rejected", "numeric_guard")
    for document in (GUIDE, "docs/DECISIONS.md"):
        assert "still counts for the numeric guard" in " ".join(read(document).split())


def test_the_repeated_passages_example_binds_the_second_copy():
    space = run_example(GUIDE, "repeated-passages")
    source, sentence = space["source"], space["sentence"]
    start, end = space["start"], space["end"]
    first, second, padded = space["first"], space["second"], space["padded"]
    # One sentence twice, with a character outside ASCII before the second copy.
    assert source.count(sentence) == 2
    assert any(ord(char) > 127 for char in source[:start])
    assert not any(ord(char) > 127 for char in source[:first.start])
    # The second copy is bound, and the slice equals the span text.  The
    # example asserts the slice itself.
    assert "assert source[start:end] == second.span_text == sentence" in (
        example(GUIDE, "repeated-passages")
    )
    assert second.grounded and (second.start, second.end) == (start, end)
    assert second.requested_span == (start, end) and second.found_elsewhere is None
    assert source[start:end] == second.span_text
    # Code points, not bytes.
    assert len(source[:start].encode("utf-8")) != start
    # A padded interval fails, on either side.
    assert padded.verdict == "unlocated" and padded.requested_span == (start, end + 1)
    verifier = space["verifier"]
    for wide in ((start - 1, end), (start, end + 1), (start - 1, end + 1)):
        assert not verifier.verify_at(sentence, *wide).grounded
    # Both wordings and both certificates are kept.
    record = space["record"]
    assert record["quote"] == '"' + sentence + '"' and record["quote_verified"] == sentence
    assert record["certificate_as_given"]["verdict"] == "grounded_loose"
    assert record["certificate_verified"]["verdict"] == "grounded"
    assert record["certificate_verified"]["requested_span"] == [start, end]
    # The stored text of the repair is bound to the span the aligner chose.
    repair, bound = space["repair"], space["bound"]
    assert repair.threshold_source == "policy" and repair.original != repair.text
    assert bound.requested_span == (repair.alignment.start, repair.alignment.end)
    assert source[repair.alignment.start:repair.alignment.end] == repair.text
    # The `after` certificate comes from `verify`: the first occurrence.
    assert (repair.after.start, repair.after.end) == (first.start, first.end)
    assert repair.after.scope == "document"


def test_what_found_elsewhere_does_and_does_not_say():
    once = "The mill wheel turns from the first thaw to the first frost."
    source = "Mill rules. " + once + " The sluice is the miller's to open."
    verifier = Verifier(source)
    start = source.index(once)
    end = start + len(once)
    # Set only when a span check ends `unlocated`.
    assert verifier.verify_at(once, start, end).found_elsewhere is None
    # True from the copy inside an interval that is one character too wide,
    # although no other copy exists.
    assert source.count(once) == 1
    wide = verifier.verify_at(once, start, end + 1)
    assert wide.verdict == "unlocated" and wide.found_elsewhere is True
    # True also when the document holds the quotation only at a looser tier.
    loose = verifier.verify_at(once.replace(" ", ""), 0, 5)
    assert verifier.verify(once.replace(" ", "")).verdict == "grounded_loose"
    assert loose.found_elsewhere is True
    # False when `verify` finds no contiguous match.
    absent = verifier.verify_at("The mill wheel turns all year.", start, end)
    assert absent.verdict == "unlocated" and absent.found_elsewhere is False


def test_the_default_threshold_example_and_the_builtin_repair_modes():
    space = run_example(GUIDE, "default-threshold")
    result = space["result"]
    assert result.threshold == DEFAULT_REPAIR_THRESHOLD == 0.65
    assert result.threshold_source == "default"
    assert "`DEFAULT_REPAIR_THRESHOLD`, 0.65." in " ".join(read(GUIDE).split())
    assert DEFAULT.repair_threshold is None and DEFAULT.repair_mode == "substitute"
    assert STRICT.repair_mode == "off" and PERMISSIVE.repair_mode == "off"
    # A threshold on the policy is recorded as such, and nothing warns.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        chosen = Repairer(space["source"], Policy(repair_threshold=0.8)).repair(result.original)
    assert (chosen.threshold, chosen.threshold_source) == (0.8, "policy")
    # A policy that only verifies has no threshold in force.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        verified = Repairer(space["source"], STRICT).repair(result.original)
    assert (verified.action, verified.threshold, verified.threshold_source) == (
        "rejected", None, None,
    )


def test_what_the_readme_says_a_repair_stores():
    source = "The ferry leaves the north pier at dusk."
    policy = Policy(repair_threshold=0.8)
    # Already grounded at a sound tier: no threshold, no guard.  In
    # `substitute` mode the source's characters are stored.
    same = Repairer(source, policy).repair(source)
    assert (same.action, same.text, same.after) == ("accepted", source, None)
    lowered = Repairer(source, policy).repair(source.lower())
    assert (lowered.action, lowered.text, lowered.stage) == ("normalized", source, "verify")
    assert lowered.original == source.lower() and lowered.before.tier == "case"
    assert lowered.alignment is None and lowered.after.grounded
    # In the other modes the quotation is kept as given.
    for mode in ("annotate", "off"):
        kept = Repairer(source, Policy(repair_threshold=0.8, repair_mode=mode)).repair(
            source.lower()
        )
        assert (kept.action, kept.text, kept.after) == ("accepted", source.lower(), None)
    # `after` is None when the repair is rejected before a span is verified.
    absent = Repairer(source, policy).repair("The last tram leaves the depot at midnight.")
    assert (absent.action, absent.text, absent.after) == ("rejected", None, None)
    # The warning comes once, when the Repairer is created.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        repairer = Repairer(source)
        created = [warning.category for warning in caught]
        first = repairer.repair("The ferry leaves north pier at dusk.")
        repairer.repair("The ferry leaves the pier at dusk.")
    assert created == [DefaultThresholdWarning] and len(caught) == 1
    assert (first.threshold, first.threshold_source) == (DEFAULT_REPAIR_THRESHOLD, "default")
    # Under a policy that only verifies, a result records no threshold.
    verified = Repairer(source, STRICT).repair(source.lower()).as_dict()
    assert "threshold" not in verified and "threshold_source" not in verified
    readme = " ".join(section(read(GUIDE), "Repair").split())
    for sentence in (
        "the action is `accepted` when they equal the quotation, and `normalized` when they "
        "differ, for example in case or spacing. In the other modes it is kept as given "
        "(`accepted`).",
        "`after` is the certificate of the stored text when that text differs from the "
        "quotation. It is `None` when the text is kept as given and when the repair is "
        "rejected before a span is verified.",
        "emits `DefaultThresholdWarning` once, when it is created.",
        'Under a policy that only verifies (`repair_mode="off"`) no threshold is in force, '
        "and a result records none.",
        "bounds the share of good repairs that score below the threshold. The guards can "
        "still refuse a repair above it.",
        "the repair is rejected at `post_verify`, and `after` holds the certificate of "
        "that span.",
    ):
        assert sentence in readme, sentence
    design = " ".join(read("docs/DECISIONS.md").split())
    assert "`Repairer` emits `DefaultThresholdWarning` once, when it is created" in design


def test_the_encoding_example_counts_only_what_grounds_after_decoding():
    space = run_example(GUIDE, "encoding-check")
    redecoded, verifier, quote = space["redecoded"], space["verifier"], space["quote"]
    assert space["damaged"] == 3
    for wrong in ("latin-1", "cp1252"):
        damaged = quote.encode("utf-8").decode(wrong)
        assert damaged != quote and not verifier.verify(damaged).grounded
        assert redecoded(damaged) == quote and verifier.verify(redecoded(damaged)).grounded
    # A closing curly quote holds a byte that Windows-1252 leaves undefined.
    # Python's codec refuses it; the form a browser gives is recovered.
    curly, as_browser = space["curly"], space["as_browser"]
    assert "\u201d" in curly and verifier.verify(curly).grounded
    with pytest.raises(UnicodeError):
        curly.encode("utf-8").decode("cp1252")
    assert "\x9d" in as_browser and not verifier.verify(as_browser).grounded
    assert redecoded(as_browser) == curly
    assert sorted(space["UNDEFINED"]) == [
        chr(byte) for byte in range(0x80, 0xA0)
        if bytes([byte]).decode("cp1252", errors="replace") == "\ufffd"
    ]
    # The text does not name the cause of the damage as a fact.
    section_text = " ".join(section(read(GUIDE), "Encoding check").split())
    assert "is usually UTF-8 text that a client decoded as Latin-1 or Windows-1252" in section_text
    assert "The stored strings do not show where the damage arose" in section_text
    # Ordinary accented text raises on that round trip.
    for text in (quote, "The caf\u00e9", "Zo\u00eb"):
        for wrong in ("latin-1", "cp1252"):
            with pytest.raises(UnicodeError):
                text.encode(wrong).decode("utf-8")
        assert redecoded(text) is None
    # Plain ASCII survives the round trip unchanged and is not counted.
    assert redecoded("cider at 3 crowns a glass") is None
    # A re-decoded text that does not ground is not counted either.
    stray = "Zo\u00eb\u2019s perry".encode("utf-8").decode("latin-1")
    assert redecoded(stray) == "Zo\u00eb\u2019s perry"
    assert not verifier.verify(redecoded(stray)).grounded


# --------------------------------------------------------------------------
# Tiers and policies
# --------------------------------------------------------------------------


def test_the_readme_tier_table_equals_the_builtin_ladders():
    header, rows = table(section(read(GUIDE), "Policies"), "Tier")
    assert header == [
        "Tier", "What it forgives", "Sound", "In the `default` ladder", "In the `strict` ladder",
    ]
    default, strict = LADDERS["default"](None), LADDERS["strict"](None)
    assert [unticked(row[0]) for row in rows] == list(default.names())
    assert [row[2] for row in rows] == ["yes" if tier.sound else "no" for tier in default.tiers]
    assert all(row[3] == "yes" for row in rows)
    assert [unticked(row[0]) for row in rows if row[4] == "yes"] == list(strict.names())
    assert {row[4] for row in rows} == {"yes", "no"}
    assert [tier.sound for tier in strict.tiers] == [True, True, True]
    # The table of the design notes names the same tiers in the same order.
    _, design = table(read("docs/DECISIONS.md"), "Tier")
    assert [unticked(row[0]) for row in design] == list(default.names())
    assert ["no" in row[2] for row in design] == [not tier.sound for tier in default.tiers]
    # What the `whitespace`, the `typography` and the `skeleton` row say, on
    # one case each.  The tier is the tightest one that forgives the case.
    forgiven = {
        "whitespace": {
            "line breaks": ("lit at dusk", "lit at\ndusk"),
            "indentation": ("lit at dusk", "lit at\n    dusk"),
            "repeated spaces": ("lit at dusk", "lit  at dusk"),
            "the non-breaking space": ("12 crowns", "12\u00a0crowns"),
        },
        "typography": {
            "HTML entities": ("caf\u00e9 & bar", "caf&eacute; &amp; bar"),
            "curly quotes": ("the board's seal", "the board\u2019s seal"),
            "dashes and minus signs": ("a loss of -5 crowns", "a loss of \u22125 crowns"),
            "hyphen variants": ("a well-kept quay", "a well\u2010kept quay"),
            "the ellipsis character": ("wait... here", "wait\u2026 here"),
            "soft hyphens": ("harbour", "har\u00adbour"),
            "zero-width characters": ("harbour", "har\u200bbour"),
            "Unicode compatibility forms": ("the first office", "the \ufb01rst o\ufb03ce"),
        },
    }
    for index, (tier, cases) in enumerate(forgiven.items(), 1):
        for row in (rows[index], design[index]):
            assert unticked(row[0]) == tier
            for name in cases:
                assert name in row[1], (tier, name)
        for name, (claim, source) in cases.items():
            assert verify(claim, source).tier == tier, name
    # The exceptions: a superscript, and a fraction that touches a digit.
    assert "not superscripts or subscripts, and not a fraction that touches a digit" in rows[2][1]
    assert verify("20231", "2023\u00b9").verdict == "unlocated"
    assert verify("11\u20442 cups", "1\u00bd cups").verdict == "unlocated"
    assert verify("1\u20442 cup", "\u00bd cup").tier == "typography"
    # The skeleton keeps alphanumeric characters and nothing else.
    for row in (rows[4], design[4]):
        assert "every character that is not alphanumeric" in row[1]
    lost = verify("7 + 2", "7 \u00b1 2", PERMISSIVE)
    assert (lost.verdict, lost.tier) == ("grounded", "skeleton")


def test_the_readme_policy_table_equals_the_builtin_policies():
    header, rows = table(section(read(GUIDE), "Policies"), "Policy")
    assert header == ["Policy", "Ladder", "Accepts through", "`ellipsis_policy`", "`repair_mode`"]
    builtin = {"STRICT": STRICT, "DEFAULT": DEFAULT, "PERMISSIVE": PERMISSIVE}
    assert [unticked(row[0]) for row in rows] == list(builtin)
    for row in rows:
        policy = builtin[unticked(row[0])]
        ladder = policy.resolved_ladder()
        assert [unticked(cell) for cell in row[1:]] == [
            policy.ladder_name,
            ladder.tiers[policy.acceptance_index()].name,
            policy.ellipsis_policy,
            policy.repair_mode,
        ]
    upgrading = section(read(GUIDE), "Upgrading")
    _, identifiers = table(upgrading, "Policy")
    assert {unticked(row[0]): unticked(row[1]) for row in identifiers} == {
        name: policy.fingerprint for name, policy in builtin.items()
    }
    assert "16-character digest" in read(GUIDE)
    assert all(len(policy.fingerprint) == 16 for policy in builtin.values())
    assert "verifier revision ({})".format(VERIFIER_REVISION) in upgrading
    assert "scorer revision ({})".format(SCORER_REVISION) in " ".join(upgrading.split())


def test_what_the_readme_says_each_builtin_policy_does():
    source = "The Lamp was lit at dusk. The kiln loss was (10.0 kilograms) at the count."
    exact = "The Lamp was lit at dusk."
    spaced = "The  Lamp was lit at dusk."
    lowered = "the lamp was lit at dusk."
    skeleton_only = "The kiln loss was 100 kilograms at the count."
    for policy in (STRICT, DEFAULT, PERMISSIVE):
        assert verify(exact, source, policy).tier == "exact"
    # STRICT: character identity only; no `case` and no `skeleton` tier.
    assert verify(spaced, source, STRICT).verdict == "grounded_loose"
    curled = verify("the board\u2019s seal", "It bore the board's seal.", STRICT)
    assert (curled.verdict, curled.tier) == ("grounded_loose", "typography")
    assert verify(lowered, source, STRICT).verdict == "unlocated"
    assert verify(skeleton_only, source, STRICT).verdict == "unlocated"
    # DEFAULT: the four sound tiers; a skeleton match is not grounded.
    assert verify(spaced, source, DEFAULT).tier == "whitespace"
    assert verify(lowered, source, DEFAULT).tier == "case"
    loose = verify(skeleton_only, source, DEFAULT)
    assert (loose.verdict, loose.tier, loose.grounded) == ("grounded_loose", "skeleton", False)
    # PERMISSIVE: accepts the skeleton, with both guards off, and only verifies.
    assert verify(skeleton_only, source, PERMISSIVE).grounded
    assert PERMISSIVE.allow_unsound and not PERMISSIVE.numeric_guard
    assert not PERMISSIVE.polarity_guard
    # The sentences that say so, next to the settings they describe.
    readme = " ".join(section(read(GUIDE), "Policies").split())
    assert "`STRICT` only verifies." in readme and STRICT.repair_mode == "off"
    assert "`STRICT` accepts only character-identical quotations." in readme
    assert "`DEFAULT` accepts the four sound tiers." in readme
    ladder = DEFAULT.resolved_ladder()
    assert [tier.sound for tier in ladder.tiers[:DEFAULT.acceptance_index() + 1]] == [True] * 4
    assert (
        "`PERMISSIVE` accepts the unsound `skeleton` tier (`allow_unsound=True`), treats an "
        "ellipsis as ordinary characters, sets `require_contiguous=False` and has the "
        "numeric and polarity guards off."
    ) in readme
    assert PERMISSIVE.require_contiguous is False and PERMISSIVE.ellipsis_policy == "ignore"
    assert "and it only verifies." in readme and PERMISSIVE.repair_mode == "off"
    # Counting an unsound tier needs the explicit switch.
    with pytest.raises(ValueError, match="allow_unsound"):
        Policy(accept_through="skeleton")


def test_what_the_readme_says_about_stitched_quotations():
    source = (
        "The harbour board met on the first Monday of every month in the old customs house. "
        "Minutes were kept by the clerk and read aloud at the following meeting of the board."
    )
    first = "The harbour board met on the first Monday of every month"
    second = "Minutes were kept by the clerk and read aloud at the following meeting"
    readme = " ".join(section(read(GUIDE), "Stitched quotations").split())
    assert "`min_fragment_tokens` ({})".format(DEFAULT.min_fragment_tokens) in readme
    for claim in (first + " ... " + second, second + " ... " + first):
        stitched = verify(claim, source, DEFAULT)
        assert stitched.verdict == "stitched" and not stitched.grounded
        assert stitched.fragment_statuses == ("found", "found")
        # Accepted without contiguity: any order, and no location.
        accepted = verify(claim, source, Policy(require_contiguous=False))
        assert accepted.verdict == "stitched" and accepted.grounded
        assert (accepted.start, accepted.end, accepted.span_text) == (None, None, None)
        # PERMISSIVE reads the ellipsis as ordinary characters, and STRICT rejects it.
        assert verify(claim, source, PERMISSIVE).verdict == "unlocated"
        assert verify(claim, source, STRICT).verdict == "unlocated"
    # A short fragment is not searched and prevents the verdict.
    short = verify(first + " ... by the clerk", source, DEFAULT)
    assert short.verdict == "unlocated" and short.fragment_statuses == ("found", "too_short")
    missing = verify(first + " ... " + second.replace("clerk", "harbour master"), source, DEFAULT)
    assert missing.fragment_statuses == ("found", "not_found")
    # A fragment is searched through the tiers the policy accepts: one that
    # matches only as a skeleton is not found.
    assert "through the tiers the policy accepts" in readme
    comma = source.replace("kept by the clerk and", "kept by the clerk, and")
    assert verify(second, comma, DEFAULT).verdict == "grounded_loose"
    loose = verify(first + " ... " + second, comma, DEFAULT)
    assert (loose.verdict, loose.fragment_statuses) == ("unlocated", ("found", "not_found"))
    # Two full stops and the ellipsis character split a quotation as well.
    for dots in ("..", "\u2026"):
        assert verify(first + " " + dots + " " + second, source, DEFAULT).verdict == "stitched"
    # An ellipsis at an end leaves no fragment on that side.
    assert "leaves no fragment on that side" in readme
    ended = verify(
        first + " in the old customs house...", source.replace("house. ", "house "),
        Policy(ladder_name="strict"),
    )
    assert (ended.verdict, ended.fragment_statuses) == ("stitched", ("found",))


# --------------------------------------------------------------------------
# Repair: guards, the reader sample, ellipses, the change record
# --------------------------------------------------------------------------

GUARDS = ["numeric_guard", "polarity_guard", "span_guard", "boundary_guard"]


def test_the_four_guards_are_named_in_the_order_the_code_checks_them():
    assigned = re.findall(r'blocked = "(\w+)"', inspect.getsource(Repairer._repair))
    assert assigned == GUARDS
    readme = section(read(GUIDE), "Repair")
    header, rows = table(readme, "Order")
    assert header[:2] == ["Order", "`stage`"]
    assert [row[0] for row in rows] == ["1", "2", "3", "4"]
    assert [unticked(row[1]) for row in rows] == assigned
    # The policy fields of each guard exist, with the defaults that are printed.
    fields = {field.name for field in dataclasses.fields(Policy)}
    printed = " ".join(row[3] for row in rows)
    for name in re.findall(r"`(\w+)`", printed):
        assert name in fields, name
    assert "`min_repair_coverage` ({})".format(DEFAULT.min_repair_coverage) in printed
    assert "`max_source_expansion` ({})".format(DEFAULT.max_source_expansion) in printed
    assert "post_verify" in readme
    # The design notes list them in the same order, one section each.
    design = read("docs/DECISIONS.md")
    _, rows = table(design, "Order")
    assert [unticked(row[1]) for row in rows] == assigned
    assert [row[2] for row in rows] == ["8a", "8b", "8c", "8d"]
    headings = re.findall(r"(?m)^### (8[a-d])\. The (\w+) guard$", design)
    assert headings == [("8a", "numeric"), ("8b", "polarity"), ("8c", "span"), ("8d", "boundary")]
    assert "## 8. The guards: four checks after the threshold" in design


def test_the_guard_examples_of_the_documents_are_refused_by_the_guard_they_name():
    # The four-guards example asserts the stages; here its claims are also
    # shown to be near misses that only a guard stops.
    code = example("docs/DECISIONS.md", "four-guards")
    for guard in GUARDS:
        assert code.count('== "{}"'.format(guard)) == 1
    source = "Page 7The tenant shall keep the quay in repair at all times."
    claim = "The tenant shall keep the quay in good repair at all times."
    refused = quiet_repair(claim, source)
    assert (refused.action, refused.stage) == ("rejected", "boundary_guard")
    # With the page marker declared the same repair goes through.
    declared = quiet_repair(claim, source, Policy(marker_pattern=r"Page [0-9]+"))
    assert declared.action == "substituted"
    assert declared.text == "The tenant shall keep the quay in repair at all times."
    # With the boundary rule off the guard passes every span.
    unbounded = quiet_repair(claim, source, Policy(match_boundaries=False))
    assert unbounded.stage != "boundary_guard"
    # The README's two examples, on full sentences.
    loss = quiet_repair(
        "Operating loss was $100 million for the year ended December 31, 2023",
        "Operating loss was ($10.0 million) for the year ended December 31, 2023, as stated.",
    )
    assert loss.stage == "numeric_guard"
    compete = quiet_repair(
        "We believe that we will be able to compete effectively against larger firms",
        "We believe that we will not be able to compete effectively against larger firms.",
    )
    assert compete.stage == "polarity_guard" and compete.alignment.score > 0.95


def test_the_reader_sample_is_stated_once_with_its_conditions():
    readme = " ".join(read(GUIDE).split())
    sentence = (
        "two readers labelled a random 100 of the 805 substitutions made "
        "at threshold 0.65 on one corpus"
    )
    assert readme.count(sentence) == 1
    result = re.search(
        r"(\d+) of the (\d+) were not judged meaning-changing \((\d+) preserved, (\d+) "
        r"unclear\) and (\d+) were judged changed", readme)
    assert result is not None
    kept, sample, preserved, unclear, changed = map(int, result.groups())
    assert (kept, sample, preserved, unclear, changed) == (93, 100, 90, 3, 7)
    assert preserved + unclear == kept and kept + changed == sample
    # Whose text lacks what, and what the span does about it.
    assert (
        "In all seven the model's quotation leaves out text that the source has at that "
        "place. In five of them the stored span restores that text, and in the other two "
        "the span leaves it out too."
    ) in readme
    # Stated once: no second count of the sample anywhere in the README.
    assert readme.count("of the 100") == 1 and readme.count("805") == 1


def test_what_the_readme_says_the_change_classes_are_not():
    readme = " ".join(read(GUIDE).split())
    assert (
        "The classes follow this word rule. Gun and Liang grouped "
        "the substitutions of one corpus (424, 201, 110 and 70)"
    ) in readme
    for claim, stored in (
        ("revenue of 1000 million", "revenue of 1,000 million"),
        ("e-mail notices", "email notices"),
        ("dont stop", "don't stop"),
    ):
        assert word_changes(claim, stored)["class"] == "mixed", claim
        # The paper's rule, the case-folded letters and digits alone, puts
        # each of these pairs in its first group.
        letters = [[c for c in text.casefold() if c.isalnum()] for text in (claim, stored)]
        assert letters[0] == letters[1], claim
    repeated = word_changes("a a a", "a b a a")
    assert repeated["class"] == "mixed" and repeated["interior_fill"] is False
    assert "`a a a` against `a b a a` is `mixed`, with `interior_fill` false" in readme
    assert word_changes("Entry 1,234 net", "Entry 1.234 gross")[
        "numeric_punctuation_changed"] is False
    assert word_changes("Entry 1,234 net", "Entry 1.234 net")[
        "numeric_punctuation_changed"] is True
    assert "`Entry 1,234 net` against `Entry 1.234 gross` is not flagged" in readme


def test_the_readme_has_no_in_page_link():
    # PyPI renders the README without heading anchors, so such a link leads nowhere.
    assert re.findall(r"\]\(#", read("README.md")) == []


def test_what_the_readme_says_about_an_inner_ellipsis():
    # The stored span holds the text the model left out ...
    source = (
        "The tenant shall keep the quay in repair at its own cost and shall pay the dues on "
        "the first day of each quarter."
    )
    claim = (
        "The tenant shall keep the quay in repair ... and shall pay the dues on the first "
        "day of each quarter."
    )
    filled = quiet_repair(claim, source)
    assert filled.action == "substituted" and filled.text == source
    assert filled.before.had_ellipsis and len(filled.before.fragment_statuses) >= 2
    changes = word_changes(filled.original, filled.text)
    assert changes["interior_fill"] is True and changes["added"] == ["at", "its", "own", "cost"]
    # ... or it covers only one part of the quotation.
    rules = (
        "The clerk shall read the minutes of the last meeting aloud before any new business "
        "is taken. Seven members make a quorum. The chair is taken by the oldest member "
        "present. No vote is taken after sunset. The seal is kept by the clerk."
    )
    spliced = (
        "The clerk shall read the minutes of the last meeting aloud before any new business "
        "is taken ... kept by the clerk."
    )
    partial = quiet_repair(spliced, rules)
    assert partial.action == "substituted" and partial.text == rules.split(" Seven")[0]
    assert partial.before.had_ellipsis and len(partial.before.fragment_statuses) >= 2
    dropped = word_changes(partial.original, partial.text)
    assert dropped["class"] == "drops_only" and dropped["interior_fill"] is False
    # An ellipsis that leaves nothing out has no fragment statuses.
    plain = quiet_repair("The seal is kept by the clerk...", rules)
    assert plain.before.had_ellipsis and plain.before.fragment_statuses == ()
    # The two narrower marks do not find every such repair.  The statuses are
    # empty under the other two ellipsis policies ...
    readme = " ".join(section(read(GUIDE), "Repair").split())
    assert "whose `claim_original` has an ellipsis with text on both sides" in readme
    assert "It is empty under `reject` and `ignore`, and for a quotation that matched as a" in (
        readme
    )
    for other in ("reject", "ignore"):
        same = quiet_repair(claim, source, Policy(ellipsis_policy=other))
        assert same.action == "substituted" and same.text == source
        assert same.before.had_ellipsis and same.before.fragment_statuses == ()
    # ... and for a quotation that matched as a skeleton, where the span
    # restores only punctuation and `interior_fill` stays false.
    gate = quiet_repair(
        "The crew will inspect the gate ... then return at dawn.",
        "The crew will inspect the gate, then return at dawn.",
    )
    assert gate.action == "substituted" and gate.before.verdict == "grounded_loose"
    assert gate.before.had_ellipsis and gate.before.fragment_statuses == ()
    assert word_changes(gate.original, gate.text)["interior_fill"] is False
    assert "It stays false when the span restores only punctuation" in readme
    # `interior_fill` also stays false when a word next to the ellipsis differs.
    fine = quiet_repair(
        claim.replace("in repair ...", "in fine ..."), source.replace("in repair", "in good repair")
    )
    record = word_changes(fine.original, fine.text)
    assert fine.action == "substituted" and record["interior_fill"] is False
    assert record["replaced"] == [[["fine"], ["good", "repair", "at", "its", "own", "cost"]]]
    # In `annotate` mode the record keeps the model's wording.
    annotated = quiet_repair(claim, source, Policy(repair_mode="annotate"))
    assert (annotated.action, annotated.text) == ("annotated", claim)
    assert annotated.accepted and not annotated.grounded
    assert annotated.alignment.text == source


def test_what_the_readme_says_about_the_change_record(capsys, folder):
    source = "Winter timetable. The ferry leaves the north pier at dusk. Tickets are sold on board."
    write_jsonl(folder / "claims.jsonl", [
        {"id": "rewritten", "claim": "The ferry leaves north pier at dusk.", "source": source},
        {"id": "verbatim", "claim": "Tickets are sold on board.", "source": source},
        {"id": "absent", "claim": "The last tram leaves the depot at midnight.", "source": source},
    ])
    status, _, _ = run_cli(capsys, [
        "repair", "claims.jsonl", "-o", "repaired.jsonl", "--threshold", "0.8", "--changes",
    ])
    assert status == 0
    records = {
        record["id"]: record
        for record in map(json.loads, (folder / "repaired.jsonl").read_text("utf-8").splitlines())
    }
    # Only a record whose stored text differs from the quotation gets one.
    assert "changes" in records["rewritten"]["gtrex"]
    assert "changes" not in records["verbatim"]["gtrex"]
    assert "changes" not in records["absent"]["gtrex"]
    changes = records["rewritten"]["gtrex"]["changes"]
    assert list(changes) == [
        "class", "added", "dropped", "replaced", "interior_fill", "numeric_punctuation_changed",
    ]
    assert changes == word_changes(
        records["rewritten"]["gtrex"]["claim_original"], records["rewritten"]["claim"]
    )
    # The keys and the four classes that the README names.
    readme = " ".join(section(read(GUIDE), "Repair").split())
    for key in changes:
        assert "`{}`".format(key) in readme
    classes = {
        word_changes("the lamp was lit", "The lamp\nwas lit")["class"],
        word_changes("the lamp was lit", "the old lamp was lit")["class"],
        word_changes("the old lamp was lit", "the lamp was lit")["class"],
        word_changes("the lamp was lit", "the lamp was dimmed")["class"],
    }
    assert classes == {"same_tokens", "adds_only", "drops_only", "mixed"}
    for name in classes:
        assert "`{}`".format(name) in readme
    # A curled apostrophe, a capital or a line break is not a change, and an
    # apostrophe between two letters belongs to its word.
    same = word_changes("the board's seal was kept", "The board\u2019s seal\nwas kept")
    assert same["class"] == "same_tokens"
    # A line break inside a word is a change: it makes two words of one.
    assert "a line break in place of a space is not a change" in readme
    assert word_changes("northgate", "north\ngate")["class"] == "mixed"
    assert word_changes("the boards seal", "the board's seal")["replaced"] == [
        [["boards"], ["board's"]]
    ]
    # A combining mark stays in the word of the letter it follows: the vowel
    # signs below are marks, and each word is reported whole.
    river = "\u0928\u0926\u0940 \u0915\u093f\u0928\u093e\u0930\u0947"
    bank = "\u0928\u0926\u0940 \u0915\u0947 \u0915\u093f\u0928\u093e\u0930\u0947"
    assert word_changes(river, bank)["added"] == ["\u0915\u0947"]
    accent = word_changes("the cafe\u0301 opens", "the caf\u00e9 opens at dawn")
    assert accent["class"] == "adds_only" and accent["added"] == ["at", "dawn"]
    # `same_tokens` is not a statement about meaning: punctuation changes a figure.
    figure = word_changes("the loss was (1,234) crowns", "the loss was 1,234 crowns")
    assert figure["class"] == "same_tokens" and figure["numeric_punctuation_changed"] is True


def test_what_the_readme_says_about_guards_and_english():
    readme = " ".join(section(read(GUIDE), "The guards read English").split())
    assert numeric_keys("1,200") == numeric_keys("1200")
    assert numeric_keys("88.50") == numeric_keys("88.5")
    assert numeric_keys("1.200,50") == {"1.200,50"}
    scale = quiet_repair(
        "The dredging cost 12 million crowns in the first year of the works.",
        "The dredging cost 12 thousand crowns in the first year of the works on the quay.",
    )
    assert scale.stage == "numeric_guard"
    for word in ("thousand", "million", "billion", "trillion"):
        assert "`{}`".format(word) in readme
    assert "watches {} English words".format(len(DEFAULT_POLARITY_TOKENS)) in readme
    for word in ("not", "never", "unless", "may", "will", "must", "increase", "decrease",
                 "higher", "lower"):
        assert word in DEFAULT_POLARITY_TOKENS and "`{}`".format(word) in readme
    # `n't` is read as `not`.
    contraction = quiet_repair(
        "The board will renew the licence for the upper slipway next spring.",
        "The board won't renew the licence for the upper slipway next spring.",
    )
    assert contraction.stage == "polarity_guard"
    # On text in another language the default list finds nothing to compare.
    source = "Der Mieter darf den Kai nicht ohne Erlaubnis der Hafenbehoerde sperren."
    claim = "Der Mieter darf den Kai ohne Erlaubnis der Hafenbehoerde sperren."
    assert quiet_repair(claim, source).action == "substituted"
    # It still acts on a word that the language shares with the list.
    assert "such as Spanish `no`" in readme and "no" in DEFAULT_POLARITY_TOKENS
    shared = quiet_repair(
        "La nave llega al puerto antes del amanecer.",
        "La nave no llega al puerto antes del amanecer.",
    )
    assert (shared.action, shared.stage) == ("rejected", "polarity_guard")
    own = Policy(polarity_tokens=("nicht", "kein", "nie"))
    assert own.watched_polarity() == {"nicht", "kein", "nie"}
    assert quiet_repair(claim, source, own).stage == "polarity_guard"
    # A phrase or a contraction is refused.
    for entry in ("no longer", "didn't"):
        with pytest.raises(ValueError, match="single words"):
            Policy(polarity_tokens=(entry,))
    # Negation by a prefix is not on the list.
    prefix = quiet_repair(
        "The licence is unlimited in time and extends to every berth of the north quay.",
        "The licence is limited in time and extends to every berth of the north quay.",
        Policy(repair_threshold=0.9),
    )
    assert prefix.action == "substituted" and "limited" in prefix.text


# --------------------------------------------------------------------------
# The command line
# --------------------------------------------------------------------------


def _subparsers():
    parser = build_parser()
    action = next(
        action for action in parser._actions if isinstance(action.choices, dict)
    )
    return parser, action.choices


#: An option as a document prints it: the whole token, digits included.
_OPTION = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")


def test_every_option_the_readme_names_exists_and_every_command_is_named():
    parser, commands = _subparsers()
    by_command = {
        name: {option for action in command._actions for option in action.option_strings}
        for name, command in commands.items()
    }
    known = {option for action in parser._actions for option in action.option_strings}
    known = known.union(*by_command.values())
    readme = read(GUIDE)
    named = set(_OPTION.findall(readme))
    assert named, "the README names no option"
    assert named <= known, sorted(named - known)
    # An option that is printed next to a command belongs to that command.
    pairs = re.findall(
        r"`(?:gtrex )?({}) (--[a-z][a-z0-9-]*)".format("|".join(map(re.escape, commands))),
        " ".join(readme.split()),
    )
    assert len(set(pairs)) >= 4, pairs
    for command, option in pairs:
        assert option in by_command[command], (command, option)
    # Each line of the command overview parses with the parser of its command.
    (overview,) = [
        body for _, language, body in fenced_blocks(section(readme, "Command line"))
        if language == "bash"
    ]
    printed = [line.split("#")[0].split() for line in overview.splitlines()]
    assert [words[1] for words in printed if words[0] == "gtrex"] == [
        "explain", "verify", "calibrate", "repair", "sensitivity", "audit-export",
    ]
    for words in printed:
        if words[0] == "gtrex":
            assert callable(parser.parse_args(words[1:]).func), words
    assert ["python", "-m", "gtrex", "--version"] in printed
    # `calibrate` writes the file that the `repair` line of the overview reads.
    lines = overview.splitlines()
    assert lines.index(next(line for line in lines if "-o calibration.json" in line)) < (
        lines.index(next(line for line in lines if "--calibration calibration.json" in line))
    )
    # The additions of this release are named.
    assert {"--changes", "--marker-pattern", "--allow-repeated-groups"} <= named
    for name in commands:
        assert re.search(r"gtrex {}\b".format(re.escape(name)), readme), name
    assert "python -m gtrex" in readme and (ROOT / "src" / "gtrex" / "__main__.py").is_file()
    # The options of the design notes exist as well.
    design = set(_OPTION.findall(read("docs/DECISIONS.md")))
    assert design <= known, sorted(design - known)
    # The built-in ladder has no flag; the notes say so where they name it.
    assert not any("ladder" in option for option in known)
    assert "the command line has no flag for it" in " ".join(read("docs/DECISIONS.md").split())
    strict_ladder = Policy(ladder_name="strict")
    assert strict_ladder.resolved_ladder().names()[-1] == "typography"
    assert strict_ladder.acceptance_index() == 2 and STRICT.acceptance_index() == 0


def test_exit_status_0_1_and_2_as_the_readme_says(capsys, folder):
    readme = " ".join(section(read(GUIDE), "Command line").split())
    assert "Exit status is 0 on success." in readme
    assert (
        "It is 1 when the input is invalid (the message names the file, and the line of a "
        "bad record), when a requested calibration fails, or when `audit-export` finds "
        "missing evidence."
    ) in readme
    assert "It is 2 for a usage error, such as an unknown option." in readme
    source = "The ferry leaves the north pier at dusk."
    write_jsonl(folder / "claims.jsonl", [{"claim": source, "source": source}])
    assert run_cli(capsys, ["verify", "claims.jsonl", "-o", "certified.jsonl"])[0] == 0
    # Invalid input: status 1, and the message names the file and the line.
    (folder / "broken.jsonl").write_text('{"claim": "x", "source": "y"}\n{"claim": 3}\n', "utf-8")
    with pytest.raises(SystemExit) as invalid:
        main(["verify", "broken.jsonl"])
    # A message as the exit code: printed to standard error, exit status 1.
    assert isinstance(invalid.value.code, str) and "broken.jsonl:2:" in invalid.value.code
    # A file that cannot be read is named without a line.
    with pytest.raises(SystemExit) as missing:
        main(["verify", "no-such-file.jsonl"])
    assert str(missing.value.code).startswith("no-such-file.jsonl: cannot read")
    # A usage error: status 2.
    for argv in (["verify", "claims.jsonl", "--no-such-option"], ["no-such-command"], []):
        with pytest.raises(SystemExit) as usage:
            main(argv)
        assert usage.value.code == 2
    capsys.readouterr()


def test_records_are_utf_8_and_messages_use_the_encoding_of_the_console(folder):
    readme = " ".join(section(read(GUIDE), "Command line").split())
    assert (
        "Output files are UTF-8, and so are records and reports written to standard output. "
        "Messages and tables for the reader use the encoding of the console."
    ) in readme
    source = "The caf\u00e9 on the pier opens at dawn."
    write_jsonl(folder / "claims.jsonl", [{"claim": source, "source": source}])

    def run(arguments):
        code = "import sys; sys.path.insert(0, {!r}); from gtrex.cli import main; " \
               "sys.exit(main({!r}))".format(str(ROOT / "src"), arguments)
        environment = dict(os.environ, PYTHONIOENCODING="cp1252")
        environment.pop("PYTHONUTF8", None)
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, env=environment, timeout=120,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout

    # Records on standard output: UTF-8, whatever the console uses.
    records = run(["verify", "claims.jsonl", "-o", "-"])
    assert json.loads(records.decode("utf-8"))["gtrex"]["span_text"] == source
    # The text of `explain` is for the reader and follows the console.
    explained = run(["explain", "--marker-pattern", "caf\u00e9"])
    assert "caf\u00e9".encode("cp1252") in explained
    assert "caf\u00e9".encode("utf-8") not in explained
    # A file is UTF-8.
    run(["verify", "claims.jsonl", "-o", "certified.jsonl"])
    assert read_jsonl(folder / "certified.jsonl")[0]["claim"] == source


def test_what_the_readme_says_about_the_records_of_verify_and_repair(capsys, folder):
    readme = " ".join(section(read(GUIDE), "Command line").split())
    source = "Winter timetable. The ferry leaves the north pier at dusk. Tickets are sold on board."
    rows = [
        {"id": "kept", "source": source, "claim": "Tickets are sold on board.", "page": 4},
        {"id": "lowered", "source": source, "claim": "tickets are sold on board.", "page": 4},
        {"id": "rewritten", "source": source, "claim": "The ferry leaves north pier at dusk.",
         "page": 5},
        {"id": "absent", "source": source, "claim": "The last tram leaves the depot at midnight.",
         "page": 6},
    ]
    given = {row["id"]: row["claim"] for row in rows}
    write_jsonl(folder / "claims.jsonl", rows)
    assert run_cli(capsys, ["verify", "claims.jsonl", "-o", "certified.jsonl"])[0] == 0
    # Other fields pass through in input order; an inline source is left out.
    assert "except an inline `source`, which is left out of the output" in readme
    certified = read_jsonl(folder / "certified.jsonl")
    assert [list(record) for record in certified] == [["id", "claim", "page", "gtrex"]] * 4
    assert [record["page"] for record in certified] == [4, 4, 5, 6]
    # A `source_path` is kept.
    (folder / "source.txt").write_text(source, encoding="utf-8")
    write_jsonl(folder / "by-path.jsonl", [
        {"source_path": "source.txt", "claim": given["kept"]},
    ])
    assert run_cli(capsys, ["verify", "by-path.jsonl", "-o", "by-path.out"])[0] == 0
    assert list(read_jsonl(folder / "by-path.out")[0]) == ["source_path", "claim", "gtrex"]
    # `verify` and `repair` refuse a record that has a `gtrex` field;
    # `sensitivity` writes no records and reads it.
    assert "Both commands refuse a record that already has a `gtrex` field" in readme
    write_jsonl(folder / "again.jsonl", [dict(row, gtrex={}) for row in rows])
    for arguments in (
        ["verify", "again.jsonl", "-o", "again.out"],
        ["repair", "again.jsonl", "-o", "again.out", "--threshold", "0.8"],
    ):
        with pytest.raises(SystemExit, match="--replace-existing"):
            main(arguments)
    assert run_cli(capsys, ["sensitivity", "again.jsonl"])[0] == 0
    assert run_cli(capsys, [
        "verify", "again.jsonl", "-o", "again.out", "--replace-existing",
    ])[0] == 0

    # `repair`: what `claim`, `claim_original`, `before` and `after` hold.
    status, _, _ = run_cli(capsys, [
        "repair", "claims.jsonl", "-o", "repaired.jsonl", "--threshold", "0.8",
    ])
    assert status == 0
    repaired = {record["id"]: record for record in read_jsonl(folder / "repaired.jsonl")}
    assert {name: record["gtrex"]["action"] for name, record in repaired.items()} == {
        "kept": "accepted", "lowered": "normalized", "rewritten": "substituted",
        "absent": "rejected",
    }
    assert all("source" not in record for record in repaired.values())
    for name, record in repaired.items():
        assert record["gtrex"]["claim_original"] == given[name]
        assert record["gtrex"]["before"]["verdict"] in VERDICTS
        assert record["gtrex"]["accepted"] is (name != "absent")
    # An accepted record holds the text that is kept.
    assert repaired["kept"]["claim"] == given["kept"]
    assert repaired["lowered"]["claim"] == "Tickets are sold on board."
    assert repaired["rewritten"]["claim"] == "The ferry leaves the north pier at dusk."
    # `after`: the certificate of the stored text when the text changed.
    assert repaired["kept"]["gtrex"]["after"] is None
    for name in ("lowered", "rewritten"):
        assert repaired[name]["gtrex"]["after"]["span_text"] == repaired[name]["claim"]
    # A rejected record keeps its claim as given.
    assert "A rejected record keeps its `claim` as given, with `gtrex.accepted` false" in readme
    assert repaired["absent"]["claim"] == given["absent"]
    assert repaired["absent"]["gtrex"]["after"] is None
    status, _, _ = run_cli(capsys, [
        "repair", "claims.jsonl", "-o", "kept.jsonl", "--threshold", "0.8", "--drop-rejected",
    ])
    assert status == 0
    assert [record["id"] for record in read_jsonl(folder / "kept.jsonl")] == [
        "kept", "lowered", "rewritten",
    ]
    # Under a policy that only verifies, the manifest holds no threshold.
    assert "Both are `null` under a policy that only verifies." in readme
    status, _, err = run_cli(capsys, [
        "repair", "claims.jsonl", "-o", "strict.jsonl", "--policy", "strict",
        "--manifest", "strict.json",
    ])
    assert status == 0 and "never calibrated" not in err
    inputs = json.loads((folder / "strict.json").read_text("utf-8"))["inputs"]
    assert (inputs["repair_threshold"], inputs["repair_threshold_source"]) == (None, None)
    assert all(
        "threshold" not in record["gtrex"] for record in read_jsonl(folder / "strict.jsonl")
    )
    # The contiguous share of `sensitivity` counts accepted tiers only.
    assert "the share contained as one contiguous run at a tier it accepts" in readme
    write_jsonl(folder / "bar.jsonl", [{"claim": "a b", "source": "a | b"}])
    certificate = verify("a b", "a | b")
    assert certificate.contiguous and certificate.verdict == "grounded_loose"
    status, _, _ = run_cli(capsys, ["sensitivity", "bar.jsonl", "-o", "sensitivity.json"])
    report = json.loads((folder / "sensitivity.json").read_text("utf-8"))
    assert status == 0
    assert {name: row["contiguous_rate"] for name, row in report.items()} == {
        "strict": 0.0, "default": 0.0, "permissive": 1.0,
    }


def test_the_audit_export_example(capsys, folder):
    text = example(GUIDE, "audit-export")
    lines = text.splitlines(keepends=True)
    assert lines[0].strip().split(",") == [
        "filing", "Q1_value", "Q1_value_evidence", "Q2_value", "Q2_value_evidence",
    ]
    readme = " ".join(section(read(GUIDE), "Command line").split())
    counts = re.search(
        r"This export has (\d+) populated answer cells\. (\d+) have evidence and (\d+) do not",
        readme,
    )
    populated, with_evidence, without = (int(number) for number in counts.groups())

    def audit(name, content):
        (folder / name).write_text(content, encoding="utf-8", newline="")
        status, _, _ = run_cli(capsys, ["audit-export", name, "-o", name + ".json"])
        return status, json.loads((folder / (name + ".json")).read_text("utf-8"))

    # As printed: `[]` and `N/A` as evidence are missing evidence.
    status, report = audit("answers.csv", text)
    assert status == 1 and report["complete"] is False
    assert 'The report says `"complete": false`, and the exit status is {}.'.format(
        status) in readme
    _, commands = _subparsers()
    defaults = {action.dest: action.default for action in commands["audit-export"]._actions}
    assert (
        "By default an answer column starts with `{}` and a digit, and its evidence column "
        "has the same name with `{}` added.".format(
            defaults["answer_prefix"], defaults["evidence_suffix"])
    ) in readme
    assert "checks that a CSV export kept an evidence value" in readme
    assert report["rows"] == 3 and report["answer_columns"] == ["Q1_value", "Q2_value"]
    assert report["populated_answer_cells"] == populated == 5
    assert report["answer_cells_with_evidence"] == with_evidence == 3
    assert report["answer_cells_missing_evidence"] == without == 2
    assert report["missing_evidence_columns"] == []
    assert '"complete": false' in readme
    # Each placeholder alone fails; a populated `N/A` answer with evidence passes.
    for placeholder in ("[]", "N/A"):
        row = "A-9,40 metres,{},,\n".format(placeholder)
        status, report = audit("placeholder.csv", lines[0] + row)
        assert (status, report["answer_cells_missing_evidence"]) == (1, 1)
    status, report = audit("first-row.csv", lines[0] + lines[1])
    assert status == 0 and report["complete"] is True
    assert (report["populated_answer_cells"], report["answer_cells_with_evidence"]) == (2, 2)
    # Without row A-2 the export is complete.
    assert lines[2].startswith("A-2,")
    status, report = audit("complete.csv", lines[0] + lines[1] + lines[3])
    assert status == 0 and report["complete"] is True
    assert report["answer_cells_missing_evidence"] == 0
    assert "Without row `A-2` the export is complete and the exit status is {}.".format(
        status) in readme
    # Without the column Q2_value_evidence the report names it.
    status, report = audit(
        "no-column.csv",
        "".join(line.rstrip("\n").rsplit(",", 1)[0] + "\n" for line in lines),
    )
    assert status == 1 and report["complete"] is False
    assert report["missing_evidence_columns"] == ["Q2_value_evidence"]
    assert (
        "Without the column `Q2_value_evidence` the report names it in "
        "`missing_evidence_columns`, and the exit status is {}.".format(status)
    ) in readme


def test_the_calibrate_example(capsys, folder):
    printed = example(GUIDE, "calibrate-stderr").splitlines()
    assert len(printed) == 5
    readme = " ".join(section(read(GUIDE), "Command line").split())
    # The numbers of the text are read outside the block that quotes standard
    # error, which holds the same words.
    text = prose(section(read(GUIDE), "Command line"))
    needed = _required_examples(0.05, 0.05)
    assert "at least {} independent examples".format(needed) in printed[2]
    assert "the risk test needs at least {} independent examples.".format(needed) in text
    assert "With {0} examples from {0} groups and no unfaithful one".format(needed) in text
    assert "For twelve faithful examples that share the group `minutes-of-1840`:" in text
    _, commands = _subparsers()
    defaults = {action.dest: action.default for action in commands["calibrate"]._actions}
    assert (defaults["alpha"], defaults["delta"], defaults["method"]) == (0.05, 0.05, "both")
    assert "(0.05 each)" in readme

    # Twelve examples from one document: the risk part is refused, a coverage
    # threshold is written, and the exit status is 1.
    twelve = [
        {"score": 0.70 + step / 100, "faithful": True, "group": "minutes-of-1840"}
        for step in range(12)
    ]
    write_jsonl(folder / "labelled.jsonl", twelve)
    status, out, err = run_cli(capsys, ["calibrate", "labelled.jsonl", "-o", "calibration.json"])
    assert status == 1
    assert "The run still writes a coverage threshold and ends with exit status {}.".format(
        status) in text
    # Standard error as printed, from its first line on.
    assert err.splitlines() == printed
    assert printed[0].startswith(
        "Risk calibration failed: 1 groups contribute more than one example"
    )
    assert "Coverage threshold (split conformal)" in out
    report = json.loads((folder / "calibration.json").read_text("utf-8"))
    assert report["status"] == {"risk": "failed", "coverage": "ok"}
    assert "risk" not in report and 0.0 <= report["coverage"]["threshold"] <= 1.0
    # `repair --calibration` refuses a report that holds only a coverage threshold.
    source = "Winter timetable. The ferry leaves the north pier at dusk. Tickets are sold on board."
    write_jsonl(folder / "claims.jsonl", [
        {"claim": "The ferry leaves north pier at dusk.", "source": source},
    ])
    with pytest.raises(SystemExit, match="no risk calibration"):
        main(["repair", "claims.jsonl", "--calibration", "calibration.json"])
    (folder / "coverage.json").write_text(json.dumps(report["coverage"]), encoding="utf-8")
    with pytest.raises(SystemExit, match="bounds recall, not false acceptance"):
        main(["repair", "claims.jsonl", "--calibration", "coverage.json"])
    capsys.readouterr()

    # Allowing repeated groups does not lower the number of examples the test
    # needs: the same twelve examples still fail.
    assert "the twelve examples above still fail with it" in text
    status, _, err = run_cli(capsys, [
        "calibrate", "labelled.jsonl", "-o", "calibration.json", "--allow-repeated-groups",
    ])
    assert status == 1 and "n=12" in err
    still = json.loads((folder / "calibration.json").read_text("utf-8"))
    assert still["status"] == {"risk": "failed", "coverage": "ok"} and "risk" not in still

    # With repeated groups allowed, the result is recorded as uncertified.
    sixty = [
        {"score": 0.60 + step / 200, "faithful": True,
         "group": "minutes-of-1840" if step < 2 else "letter-{}".format(step)}
        for step in range(60)
    ]
    write_jsonl(folder / "labelled.jsonl", sixty)
    status, _, err = run_cli(capsys, ["calibrate", "labelled.jsonl", "-o", "calibration.json"])
    assert status == 1 and "the risk test did not run" in err
    status, _, _ = run_cli(capsys, [
        "calibrate", "labelled.jsonl", "-o", "calibration.json", "--allow-repeated-groups",
    ])
    report = json.loads((folder / "calibration.json").read_text("utf-8"))
    assert status == 0 and report["risk"]["guarantee_status"] == "uncertified"
    assert "records the result as `{}`.".format(report["risk"]["guarantee_status"]) in text

    # 59 independent examples give a calibration that binds; 58 do not.
    independent = [
        {"score": 0.60 + step / 200, "faithful": True, "group": "letter-{}".format(step)}
        for step in range(59)
    ]
    write_jsonl(folder / "labelled.jsonl", independent[:58])
    status, _, err = run_cli(capsys, ["calibrate", "labelled.jsonl", "-o", "calibration.json"])
    assert status == 1 and "at least 59 independent examples" in err and "n=58" in err
    write_jsonl(folder / "labelled.jsonl", independent)
    status, _, err = run_cli(capsys, ["calibrate", "labelled.jsonl", "-o", "calibration.json"])
    assert (status, err) == (0, "")
    report = json.loads((folder / "calibration.json").read_text("utf-8"))
    assert report["status"] == {"risk": "ok", "coverage": "ok"}
    calibration = Calibration.from_dict(report["risk"])
    assert calibration.guarantee_status == "conditional" and calibration.bound
    calibration.check_binding(DEFAULT)
    status, _, err = run_cli(capsys, [
        "repair", "claims.jsonl", "-o", "repaired.jsonl", "--calibration", "calibration.json",
        "--manifest", "run.json",
    ])
    assert status == 0 and "never calibrated" not in err
    manifest = json.loads((folder / "run.json").read_text("utf-8"))
    assert manifest["inputs"]["repair_threshold_source"] == "calibration"
    assert manifest["inputs"]["repair_threshold"] == calibration.threshold
    # The sources that the README lists for the manifest.
    for flags, origin in ((["--threshold", "0.8"], "threshold_flag"), ([], "default")):
        status, _, err = run_cli(capsys, [
            "repair", "claims.jsonl", "-o", "repaired.jsonl", "--manifest", "run.json", *flags,
        ])
        manifest = json.loads((folder / "run.json").read_text("utf-8"))
        assert status == 0 and manifest["inputs"]["repair_threshold_source"] == origin
        assert ("never calibrated" in err) == (origin == "default")
    for origin in ("calibration", "threshold_flag", "policy", "default"):
        assert "`{}`".format(origin) in readme

    # Without a faithful example only the risk method runs.
    assert (
        "By default it runs the risk method, and the coverage method too when at least one "
        "example is faithful."
    ) in text
    write_jsonl(folder / "labelled.jsonl", [
        {"score": 0.8, "faithful": False, "group": "letter-{}".format(step)}
        for step in range(needed)
    ])
    status, _, _ = run_cli(capsys, ["calibrate", "labelled.jsonl", "-o", "calibration.json"])
    report = json.loads((folder / "calibration.json").read_text("utf-8"))
    assert status == 0 and report["requested"] == ["risk"] and "coverage" not in report


def test_a_calibration_binds_only_with_a_policy_and_rounds_one_way():
    examples = [LabelledRepair(0.9, True, group="letter-{}".format(step)) for step in range(59)]
    # In Python a calibration is bound only when the policy is passed.
    unbound = calibrate_risk(examples)
    assert not unbound.bound
    with pytest.raises(ValueError, match="not bound to a policy"):
        check_calibration(unbound, DEFAULT.with_threshold(unbound.threshold))
    risk = calibrate_risk(examples, policy=DEFAULT)
    assert risk.bound and risk.threshold == 0.9
    coverage = calibrate_coverage([0.801] * 59, alpha=0.05, policy=DEFAULT)
    assert coverage.bound and coverage.threshold == 0.801
    assert not calibrate_coverage([0.801] * 59, alpha=0.05).bound
    readme = " ".join(section(read(GUIDE), "Calibration, precisely").split())
    assert (
        "In Python, pass `policy=` to `calibrate_risk` or `calibrate_coverage`; without it "
        "the calibration is unbound."
    ) in readme
    # A risk threshold may be rounded up, a coverage threshold down, and
    # neither the other way.
    check_calibration(risk, DEFAULT.with_threshold(0.95))
    with pytest.raises(ValueError, match="below the calibrated"):
        check_calibration(risk, DEFAULT.with_threshold(0.85))
    check_calibration(coverage, DEFAULT.with_threshold(0.80))
    with pytest.raises(ValueError, match="above the coverage-calibrated"):
        check_calibration(coverage, DEFAULT.with_threshold(0.81))
    assert (
        "A risk threshold that is rounded down admits scores the certificate excluded, and "
        "a coverage threshold that is rounded up rejects scores the guarantee counted."
    ) in readme
    design = " ".join(read("docs/DECISIONS.md").split())
    assert "round a risk threshold up and a coverage threshold down" in design
    assert "if you must round, round up" not in design
    # The threshold test is one step; the guards come after it.
    assert "A span passes the threshold when `score >= threshold`" in readme
    assert "A span passes the threshold when `score >= threshold`" in design
    refused = quiet_repair(
        "We believe that we will be able to compete effectively",
        "We believe that we will not be able to compete effectively",
    )
    assert refused.alignment.score >= refused.threshold and refused.action == "rejected"


def test_sensitivity_with_a_marker_pattern_prints_the_fingerprints_with_it(capsys, folder):
    source = "berth|length|dues\nnorth quay|40 metres|12 crowns\n"
    write_jsonl(folder / "claims.jsonl", [
        {"claim": "north quay 40 metres 12 crowns", "source": source},
        {"claim": "NORTH QUAY", "source": source},
    ])
    status, plain, _ = run_cli(capsys, ["sensitivity", "claims.jsonl"])
    assert status == 0
    status, marked, _ = run_cli(capsys, ["sensitivity", "claims.jsonl", "--marker-pattern", r"\|"])
    assert status == 0
    for name, policy in (("strict", STRICT), ("default", DEFAULT), ("permissive", PERMISSIVE)):
        with_pattern = dataclasses.replace(policy, marker_pattern=r"\|")
        assert re.search(r"(?m)^{} +{} ".format(name, policy.fingerprint), plain)
        assert re.search(r"(?m)^{} +{} ".format(name, with_pattern.fingerprint), marked)
        assert with_pattern.fingerprint != policy.fingerprint


# --------------------------------------------------------------------------
# docs/DECISIONS.md: threshold and migration; docs/README.md: the headline
# --------------------------------------------------------------------------


def test_the_design_notes_describe_the_default_threshold():
    design = " ".join(read("docs/DECISIONS.md").split())
    assert "**Parameter:** `repair_threshold` (default: unset, `None`)." in design
    assert "a repair uses `DEFAULT_REPAIR_THRESHOLD` ({})".format(DEFAULT_REPAIR_THRESHOLD) in design
    assert gtrex.LEGACY_REPAIR_THRESHOLD == DEFAULT_REPAIR_THRESHOLD
    assert "from {} independent examples on".format(_required_examples(0.05, 0.05)) in design
    assert "Each declared marker is replaced by one space" in design
    source = "The lamp|was lit"
    declared = verify("The lamp was lit", source, Policy(marker_pattern=r"\|"))
    assert declared.tier == "exact" and declared.span_text == source


def test_the_design_notes_list_the_words_of_the_two_english_rules():
    design = " ".join(read("docs/DECISIONS.md").split())
    listed = re.search(
        r"(\w+) of the default words are direction words: (.*?)\. They follow a looser rule",
        design,
    )
    assert listed.group(1) == "Fourteen" and len(_DIRECTION_TOKENS) == 14
    assert set(re.findall(r"`(\w+)`", listed.group(2))) == set(_DIRECTION_TOKENS)
    negative = re.search(
        r"the check before the span to (\w+) negative words: (.*?)\. Both act on", design
    )
    assert negative.group(1) == "eighteen" and len(_PREFIX_NEGATIONS) == 18
    assert set(re.findall(r"`(\w+)`", negative.group(2))) == set(_PREFIX_NEGATIONS)
    # Both lists are part of the default vocabulary.
    assert _DIRECTION_TOKENS <= DEFAULT_POLARITY_TOKENS
    assert _PREFIX_NEGATIONS <= DEFAULT_POLARITY_TOKENS
    # The looser rule: the span may hold more direction words than the claim.
    wider = quiet_repair(
        "Dues were higher in the north harbour during the first quarter of the year.",
        "Dues were higher in the north harbour and lower in the south harbour during the "
        "first quarter of the year.",
        Policy(max_source_expansion=2.0),
    )
    assert wider.stage != "polarity_guard"
    # The stricter rule: a `not` on one side only is refused in both directions.
    with_not = "The board will not renew the licence for the upper slipway next spring."
    without = with_not.replace("will not renew", "will renew")
    for claim, source in ((with_not, without), (without, with_not)):
        assert quiet_repair(claim, source).stage == "polarity_guard"


def test_the_scores_the_design_notes_print_for_the_guard_examples():
    raw = read("docs/DECISIONS.md")
    printed = re.findall(r"(?m)^score:\s+([0-9.]+)\s+->\s+(.*)$", raw)
    assert [after for _, after in printed] == [
        "above the default threshold of {}".format(DEFAULT_REPAIR_THRESHOLD),
        "above a threshold of 0.90",
        "span_guard: 33 source tokens for 19 claim tokens",
    ]
    pairs = [
        ("Operating loss was $100 million", "Operating loss was ($10.0 million)"),
        ("We believe that we will be able to compete effectively",
         "We believe that we will not be able to compete effectively"),
        ("The quay shall be swept each morning ... before the first ferry of the day arrives.",
         "The quay shall be swept each morning, the lamps trimmed, the ropes coiled, the bell "
         "rung twice and the gate opened before the first ferry of the day arrives."),
    ]
    code = example("docs/DECISIONS.md", "four-guards")
    results = []
    for claim, source in pairs:
        assert json.dumps(claim) in code
        results.append(Repairer(source, Policy(repair_threshold=0.65)).repair(claim))
    assert [result.stage for result in results] == GUARDS[:3]
    assert ["{:.2f}".format(result.alignment.score) for result in results] == [
        score for score, _ in printed
    ]
    numeric, polarity, span = results
    assert numeric.alignment.score >= DEFAULT_REPAIR_THRESHOLD
    assert polarity.alignment.score >= 0.90
    # "Five of six tokens agree."
    assert len(tokenize(pairs[0][0])) == 6 and numeric.alignment.coverage == 5 / 6
    assert "Five of six tokens agree" in raw
    # The span example: its token counts, and the ratio they exceed.
    claim_tokens = len(tokenize(pairs[2][0]))
    source_tokens = len(tokenize(span.alignment.text))
    assert (source_tokens, claim_tokens) == (33, 19)
    assert source_tokens > claim_tokens * DEFAULT.max_source_expansion


def test_the_migration_table_matches_the_loader():
    design = read("docs/DECISIONS.md")
    header, rows = table(design, "Written by")
    assert header == [
        "Written by", "Schema", "Verifier revision", "Loads as revision", "Warning",
        "What changes",
    ]
    assert all(row[3] == str(VERIFIER_REVISION) for row in rows)
    by_revision = {int(row[2]): row for row in rows if row[2].isdigit()}
    # Revisions 2 to 6 load into 7 with a warning; 7 loads as it is.
    assert sorted(by_revision) == [2, 3, 4, 5, 6, 7]
    assert {revision: row[4] for revision, row in by_revision.items()} == {
        2: "yes", 3: "yes", 4: "yes", 5: "yes", 6: "yes", 7: "no",
    }
    assert all(unticked(row[1]) == gtrex.SCHEMA_VERSION for row in by_revision.values())
    legacy = [row for row in rows if not row[2].isdigit()]
    assert {unticked(row[1]) for row in legacy} == set(LEGACY_SCHEMAS)
    assert all(row[4] == "yes" for row in legacy)
    assert "1.1.0 and {}".format(gtrex.__version__) == by_revision[7][0]
    # What changes, row by row; the loads below check each cell.
    changes = {revision: row[5] for revision, row in by_revision.items()}
    assert changes[2] == "stored fingerprint checked; later defaults taken; new fingerprint"
    assert all(changes[revision] == "as for revision 2" for revision in (3, 4, 5))
    assert changes[6] == (
        "stored fingerprint checked; every setting kept as written; new fingerprint"
    )
    assert changes[7] == "nothing: the stored fingerprint must match"
    assert {row[2] for row in legacy} == {"recorded, not used"}
    for row in legacy:
        assert row[5].startswith("new fingerprint; later defaults taken; fragment salvage off")
        assert ("claims no longer clipped" in row[5]) == ("groundcheck" in row[1])
    flat = " ".join(design.split())
    assert (
        "A file written before 0.1.0a5 also takes `min_repair_coverage={}` and "
        "`max_source_expansion={}`".format(
            DEFAULT.min_repair_coverage, DEFAULT.max_source_expansion)
    ) in flat

    def settings(document):
        """A serialized policy without its identity, its lineage and its tier texts."""
        kept = {
            key: value for key, value in document.items()
            if key not in ("schema", "fingerprint", "verifier_revision", "migrated_from")
        }
        kept["ladder"] = [
            {key: value for key, value in tier.items() if key != "rationale"}
            for tier in kept["ladder"]
        ]
        return kept

    # Each historical fixture loads into revision 7 with a warning.
    fixtures = sorted(FIXTURES.glob("gtrex-*-policy.json"))
    assert len(fixtures) >= 6
    seen = set()
    for path in fixtures:
        version = path.name[len("gtrex-"):-len("-policy.json")]
        document = json.loads(path.read_text(encoding="utf-8"))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            policy = Policy.from_dict(document)
        assert len(caught) == 1 and issubclass(caught[0].category, UserWarning), path.name
        assert policy.as_dict()["verifier_revision"] == VERIFIER_REVISION
        assert policy.fingerprint != document["fingerprint"]
        assert policy.migrated_from["fingerprint"] == document["fingerprint"]
        assert policy.migrated_from["schema"] == document["schema"]
        loaded = json.loads(policy.to_json())
        gained = set(loaded) - set(document) - {"migrated_from"}
        if document["schema"] == gtrex.SCHEMA_VERSION:
            revision = document["verifier_revision"]
            row = by_revision[revision]
            assert policy.migrated_from["verifier_revision"] == revision
            seen.add(revision)
            # "stored fingerprint checked": a file whose fingerprint does not
            # match its fields is refused.
            with pytest.raises(ValueError, match="stored fingerprint does not match"):
                Policy.from_dict(dict(document, fingerprint="0" * 16))
        else:
            row = next(row for row in legacy if unticked(row[1]) == document["schema"])
            revision = None
            # "recorded, not used": any revision in the file is kept as lineage.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                other = Policy.from_dict(dict(document, verifier_revision=92))
            assert other.migrated_from["verifier_revision"] == 92
            assert other.fingerprint == policy.fingerprint
            # "fragment salvage off".
            assert policy.salvage_policy == "off"
        if revision == 6:
            # "every setting kept as written".
            assert gained == set() and settings(loaded) == settings(document)
        else:
            # "later defaults taken": the fields the file lacks, at their defaults.
            assert "match_boundaries" in gained and policy.match_boundaries is True
            span_limits = {"min_repair_coverage", "max_source_expansion"}
            assert (span_limits <= gained) == (version < "0.1.0a5"), path.name
            assert policy.min_repair_coverage == DEFAULT.min_repair_coverage
            assert policy.max_source_expansion == DEFAULT.max_source_expansion
            # The current steps of the built-in ladder, with the file's markers.
            assert loaded["ladder"] == LADDERS[policy.ladder_name](policy.marker_pattern).spec()
        # The row names the release that wrote the file, alone or as a range
        # that holds it.
        first, _, last = row[0].partition(" to ")
        assert version == first or (last and first <= version <= last), (path.name, row[0])
    assert seen == {2, 3, 4, 5, 6}

    # The earlier package name: its clipping field is read and dropped.  The
    # same field in a gtrex schema-1 file is an unknown field.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        renamed = Policy.from_dict({"schema": "groundcheck/policy/1", "max_claim_tokens": 60})
    assert len(caught) == 1 and "no longer clipped" in str(caught[0].message)
    assert renamed.migrated_from["schema"] == "groundcheck/policy/1"
    assert "max_claim_tokens" not in renamed.as_dict()
    with pytest.raises(ValueError, match="unknown policy fields"):
        Policy.from_dict({"schema": "gtrex/policy/1", "max_claim_tokens": 60})
    # A revision 6 file keeps its settings; the texts that describe the tiers
    # of a built-in ladder are the current ones.
    assert "The texts that describe the tiers of a built-in ladder (`rationale`)" in flat
    reworded = json.loads((FIXTURES / "gtrex-0.1.0b4-policy.json").read_text(encoding="utf-8"))
    reworded["ladder"][0]["rationale"] = "a note of our own"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        current = Policy.from_dict(reworded)
    assert json.loads(current.to_json())["ladder"][0]["rationale"] == (
        json.loads(DEFAULT.to_json())["ladder"][0]["rationale"]
    )

    # A policy of this release loads without a warning and keeps its fingerprint.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        again = Policy.from_dict(json.loads(DEFAULT.to_json()))
    assert again.fingerprint == DEFAULT.fingerprint and again.migrated_from is None
    # Any other revision is refused.
    for revision in (1, 8):
        document = json.loads(DEFAULT.to_json())
        document["verifier_revision"] = revision
        with pytest.raises(ValueError, match="verifier revision"):
            Policy.from_dict(document)
    # The fingerprints that the README prints for the 0.1.0b4 fixture.
    stored = json.loads((FIXTURES / "gtrex-0.1.0b4-policy.json").read_text(encoding="utf-8"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        migrated = Policy.from_dict(stored)
    upgrading = " ".join(section(read(GUIDE), "Upgrading").split())
    assert "Its stored fingerprint is `{}` (`{}` once migrated to revision 7)".format(
        stored["fingerprint"], migrated.fingerprint
    ) in upgrading
    assert stored["verifier_revision"] == 6
    # The README names every kind of file that migrates, and both ranges.
    assert (
        "Policy files of schema 1 (written by 0.1.0a1, or by the package under its earlier "
        "name `groundcheck`) and of verifier revisions 2 to 6 (0.1.0a2 to 1.0.0) load into "
        "revision 7 with a warning and get a new fingerprint."
    ) in upgrading
    assert by_revision[2][0] == "0.1.0a2" and by_revision[6][0] == "0.1.0b1 to 1.0.0"
    assert "Revision 6 files (0.1.0b1 to 1.0.0) keep every setting as written." in upgrading
    # The design notes carry the note on the unpublished candidate; the guide,
    # which is for users of published releases, does not.
    assert "1.4.0" not in upgrading
    for text in (" ".join(design.split()),):
        assert "An unpublished 1.4.0 candidate also used the revision number 7" in text
        assert "is not a 1.4.9 policy" in text


def test_the_headline_in_the_docs_is_what_the_quickstart_prints(capsys):
    space = runpy.run_path(str(ROOT / "examples" / "quickstart.py"), run_name="quickstart")
    capsys.readouterr()
    assert space["main"]() == 0
    printed = [
        line for line in capsys.readouterr().out.splitlines() if "claims accepted" in line
    ]
    assert len(printed) == 1
    blocks = [body for _, _, body in fenced_blocks(read("docs/README.md"))]
    assert len(blocks) == 1
    assert " ".join(blocks[0].split()) == printed[0]
    assert "37.50%" in printed[0] and "12.50%" in printed[0]
    docs = " ".join(read("docs/README.md").split())
    assert "gtrex {} prints this headline".format(gtrex.__version__) in docs
    policy = DEFAULT.with_threshold(DEFAULT_REPAIR_THRESHOLD)
    assert "under policy {} ".format(policy.fingerprint) in printed[0]


def test_what_the_docs_index_says_about_a_rate_and_about_the_distributions():
    raw = read("docs/README.md")
    docs = " ".join(raw.split())
    # Six things to state, and the manifest records all six.
    assert "State six things" in docs
    assert re.findall(r"(?m)^(\d)\. ", raw) == ["1", "2", "3", "4", "5", "6"]
    profile = profile_certificates([verify("the lamp", "The lamp was lit.")], DEFAULT)
    manifest = Manifest(DEFAULT, profile)
    document = json.loads(manifest.to_json())
    assert document["rates"]["policy_accepted_rate"] == 1.0
    assert document["policy_fingerprint"] == DEFAULT.fingerprint
    assert document["rates"]["accept_through"] == "case"
    assert document["rates"]["exact_floor"] == 0.0
    assert document["tool"]["version"] == gtrex.__version__
    assert document["tool"]["unicode_version"]
    # The headline is returned, not printed, and holds the first four.
    assert "`Manifest.headline()` returns the first four as one line" in docs
    headline = manifest.headline()
    assert isinstance(headline, str) and "\n" not in headline
    for part in ("100.00% of 1 claims", DEFAULT.fingerprint, "tier 'case'", "floor: 0.00%"):
        assert part in headline
    # An empty run reads like a rate of zero.
    assert "the headline reads `0.00% of 0 claims`" in docs
    empty = Manifest(DEFAULT, profile_certificates([], DEFAULT)).headline()
    assert empty.startswith("0.00% of 0 claims")
    # What each distribution carries, as pyproject.toml builds them.
    pyproject = read("pyproject.toml")
    assert 'packages = ["src/gtrex"]' in pyproject and 'readme = "README.md"' in pyproject
    for member in ('"/CHANGELOG.md"', '"/examples/quickstart.py"'):
        assert member in pyproject.split("[tool.hatch.build.targets.sdist]")[1]
    assert (
        "The wheel on PyPI carries the package, with the README and the license in its "
        "metadata. The source archive on PyPI also carries the changelog and "
        "`examples/quickstart.py`."
    ) in docs


def test_the_fingerprints_of_the_artifact_notes_are_what_the_code_gives():
    notes = " ".join(read("paper/NOTES.md").split())
    builtin = (STRICT, DEFAULT, PERMISSIVE)

    def printed(policies):
        return " / ".join("`{}`".format(policy.fingerprint) for policy in policies)

    assert "Corpus A, built-in policies: {}.".format(printed(builtin)) in notes
    pattern = re.search(r"Corpus B, with the marker pattern `([^`]+)`: ", notes).group(1)
    marked = [dataclasses.replace(policy, marker_pattern=pattern) for policy in builtin]
    assert "with the marker pattern `{}`: {}.".format(pattern, printed(marked)) in notes
    assert "Repairs at threshold 0.65 on Corpus B: `{}`.".format(
        marked[1].with_threshold(0.65).fingerprint) in notes
    # The pattern is the marker and the cell separator.
    for text in ("[[HEADING_CANDIDATE]]", "[[/HEADING_CANDIDATE]]", "|"):
        assert re.fullmatch(pattern, text), text
    assert "Verifier revision {}, scorer revision {}.".format(
        VERIFIER_REVISION, SCORER_REVISION) in notes


def test_contributing_names_the_commands_that_are_run():
    text = read("CONTRIBUTING.md")
    bash = [body for _, language, body in fenced_blocks(text) if language == "bash"]
    commands = [line for body in bash for line in body.splitlines()]
    assert "python -m pytest" in commands
    assert "ruff check src tests examples tools paper/prov_export.py skills/gtrex/scripts" in commands
    assert 'python -c "import gtrex; print(gtrex.__version__, gtrex.__file__)"' in commands
    flat = " ".join(text.split())
    assert "`gtrex.cli.main` in-process" in flat
    # The two extras, and what they hold.
    assert '`pip install -e ".[dev,test]"` installs `pytest`, `ruff` and `prov` together' in flat
    pyproject = read("pyproject.toml")
    assert re.search(r'(?m)^dev = \[.*"pytest.*"ruff', pyproject)
    assert re.search(r'(?m)^test = \[.*"pytest.*"prov', pyproject)
    # What a failure of the replay lock means, and how examples are found.
    assert "A change that makes this test fail changes default behaviour" in flat
    assert "The test finds these blocks itself and runs each one exactly as printed" in flat
    assert "a field that is not a plain JSON value also needs its conversion" in flat
    assert callable(Policy._kwargs) and callable(Policy._from_legacy)
    for name in ("tools", "paper/prov_export.py", "tests/test_replay_1_1_0.py",
                 "tests/fixtures/replay_1_1_0.json", "tests/test_docs.py"):
        assert (ROOT / name).exists(), name
